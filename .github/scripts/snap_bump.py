#!/usr/bin/env python3
"""Detect, ritual-check, and apply snap revision bumps.

Pure functions (decide/act split, AGENTS.md rule 7) plus a thin CLI
shell that does the I/O. See ADR-0012 §4.

Usage:
    python3 .github/scripts/snap_bump.py detect
    python3 .github/scripts/snap_bump.py ritual
    python3 .github/scripts/snap_bump.py apply
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from typing import assert_never, final

import yaml

STORE_URL = "https://api.snapcraft.io/v2/snaps/info/pihole-by-rajannpatel"
STORE_FIELDS = "revision,version,download,channel-map"
STORE_HEADERS: Mapping[str, str] = {"Snap-Device-Series": "16"}
SNAP_NAME = "pihole-by-rajannpatel"
ARCHITECTURES = ("amd64", "arm64")
WAIT_HOURS = 72
SNAP_REVISIONS_LINE_RE = re.compile(r"^SNAP_REVISIONS: Mapping\[str, str\] = \{(.*)\}$")
SNAP_REVISIONS_PAIR_RE = re.compile(r'"(\w+)": "(\d+)"')

# The source file that holds the pins.
PINS_FILE = pathlib.Path("src/pihole_state.py")


# -- Outcome ADT -------------------------------------------------------


@final
@dataclass(frozen=True)
class UpToDate:
    """The store's latest/stable matches the current pins."""


@final
@dataclass(frozen=True)
class Wait:
    """One arch moved or versions differ; newer release < 72h old."""

    reason: str


@final
@dataclass(frozen=True)
class Candidate:
    """Both arches moved, versions match, ritual checks passed."""

    revisions: Mapping[str, str]
    """Architecture to revision string."""
    versions: Mapping[str, str]
    """Architecture to version string."""


@final
@dataclass(frozen=True)
class NeedsReview:
    """Versions differ and > 72h, or ritual checks failed."""

    reason: str


type Outcome = UpToDate | Wait | Candidate | NeedsReview


# -- Pure functions ----------------------------------------------------


def parse_channel_map(data: object) -> dict[str, tuple[str, str, str]]:
    """Parse the store channel-map into per-arch tuples.

    Returns ``{arch: (revision, version, released_at)}`` for
    ``latest/stable`` entries in ``ARCHITECTURES`` only.
    ``released_at`` is read from ``channel['released-at']``.

    Args:
        data: The parsed JSON body from the store info endpoint.

    Returns:
        A dict keyed by architecture, each value a tuple of
        ``(revision, version, released_at)``.

    Raises:
        ValueError: The JSON shape is unrecognisable.
    """
    if not isinstance(data, dict):
        raise ValueError(f"Expected a JSON object, got {type(data).__name__}")
    channel_map = data.get("channel-map")
    if not isinstance(channel_map, list):
        raise ValueError("Missing or invalid 'channel-map' in store response")
    result: dict[str, tuple[str, str, str]] = {}
    for entry in channel_map:
        if not isinstance(entry, dict):
            continue
        channel = entry.get("channel")
        if not isinstance(channel, dict):
            continue
        track = channel.get("track")
        risk = channel.get("risk")
        arch = channel.get("architecture")
        if (track, risk) != ("latest", "stable"):
            continue
        if arch not in ARCHITECTURES:
            continue
        revision = entry.get("revision")
        version = entry.get("version")
        released_at = channel.get("released-at")
        if not isinstance(revision, (int, str)) or not isinstance(version, str):
            continue
        if not isinstance(released_at, str):
            continue
        result[str(arch)] = (str(revision), version, released_at)
    return result


def decide_outcome(
    current_pins: Mapping[str, str],
    store_entries: Mapping[str, tuple[str, str, str]],
    now: datetime.datetime,
) -> Outcome:
    """Decide whether a bump is needed, and whether it can proceed.

    Comparison is by **revision**, never by version string
    (ADR-0012 §4.1).

    Args:
        current_pins: The current ``SNAP_REVISIONS`` map.
        store_entries: Parsed store entries from
            ``parse_channel_map``.
        now: The current UTC time for the 72-hour window check.

    Returns:
        An ``Outcome`` variant.
    """
    # Check if any pinned arch moved.
    changed: dict[str, tuple[str, str, str]] = {}
    for arch in ARCHITECTURES:
        entry = store_entries.get(arch)
        if entry is None:
            return NeedsReview(f"Architecture {arch} not found in latest/stable channel-map")
        store_rev = entry[0]
        current_rev = current_pins.get(arch)
        if current_rev is None:
            return NeedsReview(f"Architecture {arch} has no current pin")
        if store_rev != current_rev:
            changed[arch] = entry

    if not changed:
        return UpToDate()

    # At least one arch moved. Check version parity.
    versions: set[str] = {entry[1] for entry in changed.values()}
    if len(versions) > 1:
        newest_released_at = max(
            datetime.datetime.fromisoformat(entry[2]) for entry in changed.values()
        )
        age = now - newest_released_at
        if age > datetime.timedelta(hours=WAIT_HOURS):
            return NeedsReview(
                f"Versions differ across architectures "
                f"({', '.join(sorted(versions))}) "
                f"and the newest release is "
                f"{age.total_seconds() / 3600:.1f}h old "
                f"(> {WAIT_HOURS}h threshold)"
            )
        return Wait(
            f"Versions differ across architectures "
            f"({', '.join(sorted(versions))}); "
            f"waiting for the publisher to catch up"
        )

    # Check if only one arch moved.
    if len(changed) == 1:
        arch = next(iter(changed))
        entry = changed[arch]
        released_at = datetime.datetime.fromisoformat(entry[2])
        age = now - released_at
        if age > datetime.timedelta(hours=WAIT_HOURS):
            return NeedsReview(
                f"Only {arch} moved (revision {entry[0]}, "
                f"version {entry[1]}), "
                f"released {age.total_seconds() / 3600:.1f}h ago "
                f"(> {WAIT_HOURS}h threshold)"
            )
        return Wait(
            f"Only {arch} moved (revision {entry[0]}, "
            f"version {entry[1]}); "
            f"waiting for the other architecture"
        )

    # Both arches moved, versions match. This is a candidate.
    new_pins: dict[str, str] = {}
    new_versions: dict[str, str] = {}
    for arch in ARCHITECTURES:
        entry = store_entries[arch]
        new_pins[arch] = entry[0]
        new_versions[arch] = entry[1]

    return Candidate(revisions=new_pins, versions=new_versions)


def rewrite_snap_revisions(source: str, new_pins: Mapping[str, str]) -> str:
    """Rewrite the ``SNAP_REVISIONS`` line in *source* text.

    Args:
        source: The full source text of ``pihole_state.py``.
        new_pins: The new architecture-to-revision mapping.

    Returns:
        The source text with the ``SNAP_REVISIONS`` line replaced.

    Raises:
        ValueError: The line is not found, or found more than once.
    """
    lines = source.splitlines(keepends=True)
    matches: list[int] = []
    for i, line in enumerate(lines):
        if SNAP_REVISIONS_LINE_RE.match(line.rstrip("\n")):
            matches.append(i)

    if len(matches) == 0:
        raise ValueError("SNAP_REVISIONS line not found in source")
    if len(matches) > 1:
        raise ValueError(f"SNAP_REVISIONS line found {len(matches)} times in source")

    idx = matches[0]
    inner = ", ".join(f'"{arch}": "{rev}"' for arch, rev in sorted(new_pins.items()))
    new_line = f"SNAP_REVISIONS: Mapping[str, str] = {{{inner}}}\n"
    lines[idx] = new_line
    return "".join(lines)


def parse_snap_revisions_from_source(source: str) -> dict[str, str]:
    """Parse the current ``SNAP_REVISIONS`` from source text.

    Args:
        source: The full source text of ``pihole_state.py``.

    Returns:
        A dict of architecture to revision string.

    Raises:
        ValueError: The line is not found, or found more than once.
    """
    lines = source.splitlines()
    matches: list[str] = []
    for line in lines:
        m = SNAP_REVISIONS_LINE_RE.match(line.strip())
        if m:
            matches.append(m.group(1))

    if len(matches) == 0:
        raise ValueError("SNAP_REVISIONS line not found in source")
    if len(matches) > 1:
        raise ValueError(f"SNAP_REVISIONS line found {len(matches)} times in source")

    pairs = SNAP_REVISIONS_PAIR_RE.findall(matches[0])
    return dict(pairs)


def check_version_parity(
    entries: Mapping[str, tuple[str, str, str]],
) -> str | None:
    """Check that all architectures report the same version string.

    Args:
        entries: Parsed store entries for the architectures of
            interest.

    Returns:
        ``None`` if versions match, or an error message.
    """
    versions: dict[str, str] = {}
    for arch, (_, version, _) in entries.items():
        versions[arch] = version
    unique = set(versions.values())
    if len(unique) > 1:
        detail = "; ".join(f"{a}: {v}" for a, v in sorted(versions.items()))
        return f"Version mismatch across architectures: {detail}"
    return None


def check_bin_identical(
    extraction_dirs: Mapping[str, pathlib.Path],
) -> str | None:
    """Check that ``bin/`` is byte-identical across architectures.

    Args:
        extraction_dirs: Architecture to extraction directory mapping.

    Returns:
        ``None`` if identical, or an error message.
    """
    archs = sorted(extraction_dirs)
    if len(archs) < 2:
        return None
    reference = archs[0]
    ref_bin = extraction_dirs[reference] / "bin"
    for arch in archs[1:]:
        other_bin = extraction_dirs[arch] / "bin"
        if not ref_bin.is_dir() or not other_bin.is_dir():
            return f"bin/ directory missing in {reference} or {arch} extraction"
        ref_files = sorted(f.name for f in ref_bin.iterdir() if f.is_file())
        other_files = sorted(f.name for f in other_bin.iterdir() if f.is_file())
        if ref_files != other_files:
            return (
                f"bin/ file lists differ between {reference} and {arch}: "
                f"{set(ref_files) ^ set(other_files)}"
            )
        for fname in ref_files:
            ref_hash = _sha256_file(ref_bin / fname)
            other_hash = _sha256_file(other_bin / fname)
            if ref_hash != other_hash:
                return (
                    f"bin/{fname} differs between {reference} "
                    f"({ref_hash[:12]}...) and {arch} ({other_hash[:12]}...)"
                )
    return None


def check_logs_slot(
    snap_yamls: Mapping[str, Mapping[str, object]],
) -> str | None:
    """Check each parsed snap.yaml for a read-only logs content slot.

    Its absence is silent at runtime (ADR-0010 §4 step 2).

    Checks precisely: ``slots.logs`` exists,
    ``slots.logs.interface == "content"``,
    ``slots.logs.source.read`` is a non-empty list, and there is no
    ``source.write`` on the slot.

    Args:
        snap_yamls: Architecture to parsed ``meta/snap.yaml`` mapping.

    Returns:
        ``None`` if the slot is present and read-only on every
        architecture, or an error message.
    """
    for arch in sorted(snap_yamls):
        doc = snap_yamls[arch]
        slots = doc.get("slots")
        if not isinstance(slots, dict):
            return f"meta/snap.yaml in {arch} extraction has no 'slots' mapping"
        logs = slots.get("logs")
        if not isinstance(logs, dict):
            return f"meta/snap.yaml in {arch} extraction has no 'logs' slot"
        if logs.get("interface") != "content":
            return (
                f"meta/snap.yaml in {arch} extraction: "
                f"'logs' slot interface is {logs.get('interface')!r}, "
                f"expected 'content'"
            )
        source = logs.get("source")
        if not isinstance(source, dict):
            return f"meta/snap.yaml in {arch} extraction: 'logs' slot has no 'source' mapping"
        read_source = source.get("read")
        if not isinstance(read_source, list) or len(read_source) == 0:
            return f"meta/snap.yaml in {arch} extraction: 'logs' slot has no 'source.read'"
        if "write" in source:
            return (
                f"meta/snap.yaml in {arch} extraction: "
                f"'logs' slot has a 'source.write'; expected read-only"
            )
    return None


def _sha256_file(path: pathlib.Path) -> str:
    """Return the SHA-256 hex digest of a file."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


# -- CLI shell (I/O) ---------------------------------------------------


def _fetch_store() -> object:
    """Fetch the store info and return parsed JSON."""
    url = f"{STORE_URL}?fields={STORE_FIELDS}"
    req = urllib.request.Request(url, headers=dict(STORE_HEADERS))
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _read_current_pins() -> dict[str, str]:
    """Read the current ``SNAP_REVISIONS`` from source text."""
    source = PINS_FILE.read_text(encoding="utf-8")
    return parse_snap_revisions_from_source(source)


def _download_and_extract(
    store_data: object,
    revisions: Mapping[str, str],
    work_dir: pathlib.Path,
) -> dict[str, pathlib.Path]:
    """Download and unsquashfs each revision into *work_dir*.

    Args:
        store_data: The parsed store JSON (must include
            ``channel-map`` with ``download`` URLs).
        revisions: Architecture to revision mapping.
        work_dir: Directory to extract into.

    Returns:
        Architecture to extraction directory mapping.
    """
    if not isinstance(store_data, dict):
        raise ValueError("Invalid store data")
    channel_map = store_data.get("channel-map")
    if not isinstance(channel_map, list):
        raise ValueError("Missing channel-map in store data")

    # Build a lookup: (arch, revision) -> download URL.
    download_urls: dict[tuple[str, str], str] = {}
    for entry in channel_map:
        if not isinstance(entry, dict):
            continue
        channel = entry.get("channel")
        if not isinstance(channel, dict):
            continue
        arch = channel.get("architecture")
        rev = entry.get("revision")
        download = entry.get("download")
        if isinstance(arch, str) and isinstance(rev, (int, str)) and isinstance(download, dict):
            url = download.get("url")
            if isinstance(url, str):
                download_urls[(arch, str(rev))] = url

    result: dict[str, pathlib.Path] = {}
    for arch, rev in sorted(revisions.items()):
        url = download_urls.get((arch, rev))
        if url is None:
            raise ValueError(f"No download URL for {arch} revision {rev}")
        snap_path = work_dir / f"{SNAP_NAME}_{rev}_{arch}.snap"
        extract_dir = work_dir / f"r{rev}_{arch}"
        print(f"Downloading {arch} revision {rev}...", file=sys.stderr)
        _download_file(url, snap_path)
        print(f"Extracting {arch} revision {rev}...", file=sys.stderr)
        subprocess.run(
            ["unsquashfs", "-d", str(extract_dir), str(snap_path)],
            check=True,
            capture_output=True,
        )
        result[arch] = extract_dir
    return result


def _download_file(url: str, dest: pathlib.Path) -> None:
    """Download a file from *url* to *dest*."""
    req = urllib.request.Request(url, headers=dict(STORE_HEADERS))
    with urllib.request.urlopen(req, timeout=120) as resp:
        dest.write_bytes(resp.read())


def _write_github_output(name: str, value: str) -> None:
    """Write a key=value pair to ``$GITHUB_OUTPUT`` if set."""
    gh_output = os.environ.get("GITHUB_OUTPUT")
    if gh_output:
        with open(gh_output, "a") as f:
            f.write(f"{name}={value}\n")
    else:
        print(f"[GITHUB_OUTPUT] {name}={value}")


def _set_github_outputs(outcome: Outcome) -> None:
    """Write the outcome to ``$GITHUB_OUTPUT``."""
    match outcome:
        case UpToDate():
            _write_github_output("outcome", "up-to-date")
        case Wait(reason=reason):
            _write_github_output("outcome", "wait")
            _write_github_output("reason", reason)
        case Candidate(revisions=revisions, versions=versions):
            _write_github_output("outcome", "candidate")
            _write_github_output("amd64_revision", revisions["amd64"])
            _write_github_output("arm64_revision", revisions["arm64"])
            _write_github_output("amd64_version", versions["amd64"])
            _write_github_output("arm64_version", versions["arm64"])
        case NeedsReview(reason=reason):
            _write_github_output("outcome", "needs-review")
            _write_github_output("reason", reason)
        case _ as unreachable:
            assert_never(unreachable)


def cmd_detect() -> None:
    """Query the store, compare against current pins, write outcome."""
    store_data = _fetch_store()
    store_entries = parse_channel_map(store_data)
    current_pins = _read_current_pins()
    now = datetime.datetime.now(datetime.UTC)
    outcome = decide_outcome(current_pins, store_entries, now)
    _set_github_outputs(outcome)

    # Print a human-readable summary.
    match outcome:
        case UpToDate():
            print("Outcome: up-to-date — store matches current pins")
        case Wait(reason=reason):
            print(f"Outcome: wait — {reason}")
        case Candidate(revisions=revisions, versions=versions):
            print(
                f"Outcome: candidate — "
                f"amd64={revisions['amd64']} ({versions['amd64']}), "
                f"arm64={revisions['arm64']} ({versions['arm64']})"
            )
        case NeedsReview(reason=reason):
            print(f"Outcome: needs-review — {reason}")
        case _ as unreachable:
            assert_never(unreachable)


def cmd_ritual() -> None:
    """Download both revisions and run the ritual checks.

    Reads the candidate revisions from env vars set by a prior
    ``detect`` step in the same job.
    """
    amd64_rev = os.environ.get("CANDIDATE_AMD64_REVISION", "")
    arm64_rev = os.environ.get("CANDIDATE_ARM64_REVISION", "")
    if not amd64_rev or not arm64_rev:
        print(
            "error: CANDIDATE_AMD64_REVISION and CANDIDATE_ARM64_REVISION must be set",
            file=sys.stderr,
        )
        sys.exit(1)

    revisions: dict[str, str] = {"amd64": amd64_rev, "arm64": arm64_rev}

    store_data = _fetch_store()
    store_entries = parse_channel_map(store_data)

    # Version parity check.
    candidate_entries = {arch: store_entries[arch] for arch in ARCHITECTURES}
    version_error = check_version_parity(candidate_entries)
    if version_error is not None:
        _write_github_output("ritual", "failed")
        _write_github_output("ritual_error", version_error)
        print(f"Ritual failed: {version_error}", file=sys.stderr)
        sys.exit(1)

    # Download and extract.
    with tempfile.TemporaryDirectory() as tmp:
        work_dir = pathlib.Path(tmp)
        extraction_dirs = _download_and_extract(store_data, revisions, work_dir)

        # bin/ identical check.
        bin_error = check_bin_identical(extraction_dirs)
        if bin_error is not None:
            _write_github_output("ritual", "failed")
            _write_github_output("ritual_error", bin_error)
            print(f"Ritual failed: {bin_error}", file=sys.stderr)
            sys.exit(1)

        # logs slot check — parse YAML so the pure function checks
        # the structure precisely, not by substring match.
        snap_yamls: dict[str, Mapping[str, object]] = {}
        for arch, d in sorted(extraction_dirs.items()):
            yaml_path = d / "meta" / "snap.yaml"
            if not yaml_path.is_file():
                slot_error = f"meta/snap.yaml not found in {arch} extraction"
                _write_github_output("ritual", "failed")
                _write_github_output("ritual_error", slot_error)
                print(f"Ritual failed: {slot_error}", file=sys.stderr)
                sys.exit(1)
            with open(yaml_path, encoding="utf-8") as fh:
                doc = yaml.safe_load(fh)
            if not isinstance(doc, dict):
                slot_error = f"meta/snap.yaml in {arch} extraction is not a mapping"
                _write_github_output("ritual", "failed")
                _write_github_output("ritual_error", slot_error)
                print(f"Ritual failed: {slot_error}", file=sys.stderr)
                sys.exit(1)
            snap_yamls[arch] = doc

        slot_error = check_logs_slot(snap_yamls)
        if slot_error is not None:
            _write_github_output("ritual", "failed")
            _write_github_output("ritual_error", slot_error)
            print(f"Ritual failed: {slot_error}", file=sys.stderr)
            sys.exit(1)

    _write_github_output("ritual", "passed")
    print("Ritual passed: version parity, bin/ identical, logs slot present")


def cmd_apply() -> None:
    """Rewrite ``SNAP_REVISIONS`` in ``src/pihole_state.py``."""
    amd64_rev = os.environ.get("CANDIDATE_AMD64_REVISION", "")
    arm64_rev = os.environ.get("CANDIDATE_ARM64_REVISION", "")
    if not amd64_rev or not arm64_rev:
        print(
            "error: CANDIDATE_AMD64_REVISION and CANDIDATE_ARM64_REVISION must be set",
            file=sys.stderr,
        )
        sys.exit(1)

    new_pins: dict[str, str] = {"amd64": amd64_rev, "arm64": arm64_rev}
    source = PINS_FILE.read_text(encoding="utf-8")
    new_source = rewrite_snap_revisions(source, new_pins)
    PINS_FILE.write_text(new_source, encoding="utf-8")
    print(f"Updated SNAP_REVISIONS to amd64={amd64_rev}, arm64={arm64_rev}")


def main() -> None:
    """Dispatch to the named subcommand."""
    parser = argparse.ArgumentParser(description="Snap revision bump automation")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("detect", help="Query the store and decide the outcome")
    sub.add_parser("ritual", help="Download and run the ritual checks")
    sub.add_parser("apply", help="Rewrite SNAP_REVISIONS in pihole_state.py")
    args = parser.parse_args()

    if args.command == "detect":
        cmd_detect()
    elif args.command == "ritual":
        cmd_ritual()
    elif args.command == "apply":
        cmd_apply()


if __name__ == "__main__":
    main()
