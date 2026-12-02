"""Tests for the snap_bump script's pure functions.

These test the decide/act split: pure functions that take plain values
and return plain values, with no mocks needed.
"""

from __future__ import annotations

import datetime
import pathlib
import textwrap

import pytest
from snap_bump import (
    Candidate,
    NeedsReview,
    UpToDate,
    Wait,
    check_bin_identical,
    check_logs_slot,
    check_version_parity,
    decide_outcome,
    parse_channel_map,
    parse_snap_revisions_from_source,
    rewrite_snap_revisions,
)

# -- parse_channel_map -------------------------------------------------


def make_channel_map_entry(
    arch: str,
    revision: int,
    version: str,
    released_at: str,
    track: str = "latest",
    risk: str = "stable",
) -> dict[str, object]:
    """Build one channel-map entry dict as the store returns it."""
    return {
        "channel": {
            "architecture": arch,
            "name": risk,
            "track": track,
            "risk": risk,
            "released-at": released_at,
        },
        "revision": revision,
        "version": version,
        "download": {"url": f"https://example.com/snap_{revision}.snap"},
    }


STORE_RESPONSE: dict[str, object] = {
    "channel-map": [
        make_channel_map_entry("amd64", 1495, "v6.6+git.f7c0220", "2026-11-29T20:20:48Z"),
        make_channel_map_entry("arm64", 1489, "v6.6+git.f7c0220", "2026-11-29T20:15:39Z"),
        make_channel_map_entry("armhf", 1499, "v6.6+git.f7c0220", "2026-11-29T20:38:08Z"),
        make_channel_map_entry("ppc64el", 1481, "v6.6+git.f7c0220", "2026-11-26T22:40:52Z"),
        make_channel_map_entry("riscv64", 1447, "v6.4.3+git.f47b8ed", "2026-10-12T08:17:07Z"),
        make_channel_map_entry("s390x", 1479, "v6.6+git.f7c0220", "2026-11-26T22:38:52Z"),
    ]
}


def test_parse_channel_map_returns_only_target_architectures():
    """Only amd64 and arm64 from latest/stable are returned."""
    # GIVEN a store response with six architectures
    # WHEN the channel map is parsed
    result = parse_channel_map(STORE_RESPONSE)

    # THEN only the two target architectures are present
    assert set(result.keys()) == {"amd64", "arm64"}
    assert result["amd64"] == (
        "1495",
        "v6.6+git.f7c0220",
        "2026-11-29T20:20:48Z",
    )
    assert result["arm64"] == (
        "1489",
        "v6.6+git.f7c0220",
        "2026-11-29T20:15:39Z",
    )


def test_parse_channel_map_filters_by_track_and_risk():
    """Entries on other tracks or risks are excluded."""
    # GIVEN a response with an edge entry for amd64
    data: dict[str, object] = {
        "channel-map": [
            make_channel_map_entry("amd64", 1500, "v6.7", "2026-12-01T00:00:00Z", risk="edge"),
            make_channel_map_entry("amd64", 1495, "v6.6", "2026-11-29T00:00:00Z"),
        ]
    }

    # WHEN parsed
    result = parse_channel_map(data)

    # THEN only the stable entry is returned
    assert result == {"amd64": ("1495", "v6.6", "2026-11-29T00:00:00Z")}


def test_parse_channel_map_raises_on_invalid_shape():
    """A response without channel-map raises ValueError."""
    # GIVEN a response that is not a dict
    # WHEN / THEN
    with pytest.raises(ValueError, match="Expected a JSON object"):
        parse_channel_map([])

    # GIVEN a response without channel-map
    # WHEN / THEN
    with pytest.raises(ValueError, match="Missing or invalid 'channel-map'"):
        parse_channel_map({})


# -- parse_snap_revisions_from_source ----------------------------------


SAMPLE_SOURCE = textwrap.dedent("""\
    \"\"\"The functional core.\"\"\"

    from collections.abc import Mapping

    SNAP_REVISIONS: Mapping[str, str] = {"amd64": "1464", "arm64": "1460"}
    \"\"\"The revisions this charm's release is built against.\"\"\"

    SNAP_NAME = "pihole-by-rajannpatel"
""")


def test_parse_snap_revisions_from_source():
    """Current pins are extracted from source text."""
    # GIVEN source text with SNAP_REVISIONS
    # WHEN parsed
    result = parse_snap_revisions_from_source(SAMPLE_SOURCE)

    # THEN the pins are extracted
    assert result == {"amd64": "1464", "arm64": "1460"}


def test_parse_snap_revisions_raises_when_not_found():
    """ValueError when the line is absent."""
    # GIVEN source without the line
    # WHEN / THEN
    with pytest.raises(ValueError, match="not found"):
        parse_snap_revisions_from_source("x = 1\n")


def test_parse_snap_revisions_raises_when_found_twice():
    """ValueError when the line appears more than once."""
    # GIVEN source with the line duplicated
    source = (
        'SNAP_REVISIONS: Mapping[str, str] = {"amd64": "1", "arm64": "2"}\n'
        'SNAP_REVISIONS: Mapping[str, str] = {"amd64": "3", "arm64": "4"}\n'
    )

    # WHEN / THEN
    with pytest.raises(ValueError, match="2 times"):
        parse_snap_revisions_from_source(source)


# -- decide_outcome ----------------------------------------------------


def test_decide_up_to_date():
    """No change when store matches current pins."""
    # GIVEN store entries matching the current pins
    store = {
        "amd64": ("1495", "v6.6", "2026-11-29T20:20:48Z"),
        "arm64": ("1489", "v6.6", "2026-11-29T20:15:39Z"),
    }
    pins = {"amd64": "1495", "arm64": "1489"}
    now = datetime.datetime(2026, 12, 2, tzinfo=datetime.UTC)

    # WHEN the outcome is decided
    outcome = decide_outcome(pins, store, now)

    # THEN it is up-to-date
    assert isinstance(outcome, UpToDate)


def test_decide_candidate_both_moved_same_version():
    """Both arches moved with matching versions → Candidate."""
    # GIVEN store entries with newer revisions, same version
    store = {
        "amd64": ("1495", "v6.6", "2026-11-29T20:20:48Z"),
        "arm64": ("1489", "v6.6", "2026-11-29T20:15:39Z"),
    }
    pins = {"amd64": "1464", "arm64": "1460"}
    now = datetime.datetime(2026, 12, 2, tzinfo=datetime.UTC)

    # WHEN the outcome is decided
    outcome = decide_outcome(pins, store, now)

    # THEN it is a candidate
    assert isinstance(outcome, Candidate)
    assert outcome.revisions == {"amd64": "1495", "arm64": "1489"}
    assert outcome.versions == {"amd64": "v6.6", "arm64": "v6.6"}


def test_decide_wait_one_arch_moved_recent():
    """Only one arch moved recently → Wait."""
    # GIVEN only amd64 moved, released 1 hour ago
    now = datetime.datetime(2026, 12, 2, 12, 0, tzinfo=datetime.UTC)
    store = {
        "amd64": ("1495", "v6.6", "2026-12-02T11:00:00Z"),
        "arm64": ("1460", "v6.4.3", "2026-11-01T00:00:00Z"),
    }
    pins = {"amd64": "1464", "arm64": "1460"}

    # WHEN the outcome is decided
    outcome = decide_outcome(pins, store, now)

    # THEN it is a wait
    assert isinstance(outcome, Wait)
    assert "Only amd64 moved" in outcome.reason


def test_decide_needs_review_one_arch_moved_old():
    """Only one arch moved, released > 72h ago → NeedsReview."""
    # GIVEN only amd64 moved, released 80 hours ago
    now = datetime.datetime(2026, 12, 5, 12, 0, tzinfo=datetime.UTC)
    store = {
        "amd64": ("1495", "v6.6", "2026-12-02T04:00:00Z"),
        "arm64": ("1460", "v6.4.3", "2026-11-01T00:00:00Z"),
    }
    pins = {"amd64": "1464", "arm64": "1460"}

    # WHEN the outcome is decided
    outcome = decide_outcome(pins, store, now)

    # THEN it needs review
    assert isinstance(outcome, NeedsReview)
    assert "Only amd64 moved" in outcome.reason


def test_decide_wait_versions_differ_recent():
    """Versions differ across arches, released < 72h ago → Wait."""
    # GIVEN both moved but versions differ, newest released 1h ago
    now = datetime.datetime(2026, 12, 2, 12, 0, tzinfo=datetime.UTC)
    store = {
        "amd64": ("1495", "v6.7", "2026-12-02T11:00:00Z"),
        "arm64": ("1489", "v6.6", "2026-12-02T10:00:00Z"),
    }
    pins = {"amd64": "1464", "arm64": "1460"}

    # WHEN the outcome is decided
    outcome = decide_outcome(pins, store, now)

    # THEN it is a wait
    assert isinstance(outcome, Wait)
    assert "Versions differ" in outcome.reason


def test_decide_needs_review_versions_differ_old():
    """Versions differ across arches, newest > 72h old → NeedsReview."""
    # GIVEN both moved but versions differ, newest released 80h ago
    now = datetime.datetime(2026, 12, 5, 12, 0, tzinfo=datetime.UTC)
    store = {
        "amd64": ("1495", "v6.7", "2026-12-02T04:00:00Z"),
        "arm64": ("1489", "v6.6", "2026-12-02T03:00:00Z"),
    }
    pins = {"amd64": "1464", "arm64": "1460"}

    # WHEN the outcome is decided
    outcome = decide_outcome(pins, store, now)

    # THEN it needs review
    assert isinstance(outcome, NeedsReview)
    assert "Versions differ" in outcome.reason


def test_decide_needs_review_missing_architecture():
    """An architecture missing from the store → NeedsReview."""
    # GIVEN arm64 is missing from the store
    store = {
        "amd64": ("1495", "v6.6", "2026-11-29T20:20:48Z"),
    }
    pins = {"amd64": "1464", "arm64": "1460"}
    now = datetime.datetime(2026, 12, 2, tzinfo=datetime.UTC)

    # WHEN the outcome is decided
    outcome = decide_outcome(pins, store, now)

    # THEN it needs review
    assert isinstance(outcome, NeedsReview)
    assert "arm64" in outcome.reason


def test_decide_needs_review_missing_pin():
    """An architecture with no current pin → NeedsReview."""
    # GIVEN arm64 has no current pin
    store = {
        "amd64": ("1495", "v6.6", "2026-11-29T20:20:48Z"),
        "arm64": ("1489", "v6.6", "2026-11-29T20:15:39Z"),
    }
    pins = {"amd64": "1464"}
    now = datetime.datetime(2026, 12, 2, tzinfo=datetime.UTC)

    # WHEN the outcome is decided
    outcome = decide_outcome(pins, store, now)

    # THEN it needs review
    assert isinstance(outcome, NeedsReview)
    assert "arm64" in outcome.reason


# -- rewrite_snap_revisions --------------------------------------------


def test_rewrite_snap_revisions_updates_line():
    """The SNAP_REVISIONS line is replaced with new values."""
    # GIVEN source text with current pins
    new_pins = {"amd64": "1495", "arm64": "1489"}

    # WHEN the line is rewritten
    result = rewrite_snap_revisions(SAMPLE_SOURCE, new_pins)

    # THEN the line contains the new revisions
    expected = 'SNAP_REVISIONS: Mapping[str, str] = {"amd64": "1495", "arm64": "1489"}'
    assert expected in result
    # AND the rest of the file is unchanged
    assert '"""The functional core."""' in result
    assert 'SNAP_NAME = "pihole-by-rajannpatel"' in result
    # AND the old line is gone
    assert '"amd64": "1464"' not in result


def test_rewrite_snap_revisions_raises_when_line_not_found():
    """ValueError when the SNAP_REVISIONS line is absent."""
    # GIVEN source without the line
    source = "x = 1\n"

    # WHEN / THEN
    with pytest.raises(ValueError, match="not found"):
        rewrite_snap_revisions(source, {"amd64": "1495", "arm64": "1489"})


def test_rewrite_snap_revisions_raises_when_line_found_twice():
    """ValueError when the line appears more than once."""
    # GIVEN source with the line duplicated
    source = (
        "SNAP_REVISIONS: Mapping[str, str] = "
        '{"amd64": "1", "arm64": "2"}\n'
        "SNAP_REVISIONS: Mapping[str, str] = "
        '{"amd64": "3", "arm64": "4"}\n'
    )

    # WHEN / THEN
    with pytest.raises(ValueError, match="2 times"):
        rewrite_snap_revisions(source, {"amd64": "1495", "arm64": "1489"})


# -- check_version_parity ----------------------------------------------


def test_check_version_parity_match():
    """None when all versions are identical."""
    # GIVEN entries with matching versions
    entries = {
        "amd64": ("1495", "v6.6", "2026-11-29T20:20:48Z"),
        "arm64": ("1489", "v6.6", "2026-11-29T20:15:39Z"),
    }

    # WHEN checked
    result = check_version_parity(entries)

    # THEN no error
    assert result is None


def test_check_version_parity_mismatch():
    """Error message when versions differ."""
    # GIVEN entries with different versions
    entries = {
        "amd64": ("1495", "v6.7", "2026-11-29T20:20:48Z"),
        "arm64": ("1489", "v6.6", "2026-11-29T20:15:39Z"),
    }

    # WHEN checked
    result = check_version_parity(entries)

    # THEN an error is returned
    assert result is not None
    assert "Version mismatch" in result
    assert "v6.7" in result
    assert "v6.6" in result


# -- check_bin_identical -----------------------------------------------


def test_check_bin_identical_same(tmp_path: pathlib.Path):
    """None when bin/ contents are identical."""
    # GIVEN two extraction dirs with identical bin/ contents
    dir_a = tmp_path / "a"
    dir_b = tmp_path / "b"
    (dir_a / "bin").mkdir(parents=True)
    (dir_b / "bin").mkdir(parents=True)
    (dir_a / "bin" / "launcher-ftl").write_text("#!/bin/sh\necho ftl\n")
    (dir_b / "bin" / "launcher-ftl").write_text("#!/bin/sh\necho ftl\n")

    # WHEN checked
    result = check_bin_identical({"amd64": dir_a, "arm64": dir_b})

    # THEN no error
    assert result is None


def test_check_bin_identical_differs(tmp_path: pathlib.Path):
    """Error when bin/ contents differ."""
    # GIVEN two extraction dirs with different bin/ contents
    dir_a = tmp_path / "a"
    dir_b = tmp_path / "b"
    (dir_a / "bin").mkdir(parents=True)
    (dir_b / "bin").mkdir(parents=True)
    (dir_a / "bin" / "launcher-ftl").write_text("#!/bin/sh\necho ftl\n")
    (dir_b / "bin" / "launcher-ftl").write_text("#!/bin/sh\necho different\n")

    # WHEN checked
    result = check_bin_identical({"amd64": dir_a, "arm64": dir_b})

    # THEN an error is returned
    assert result is not None
    assert "launcher-ftl" in result


def test_check_bin_identical_missing_dir(tmp_path: pathlib.Path):
    """Error when bin/ is missing in one extraction."""
    # GIVEN one extraction without bin/
    dir_a = tmp_path / "a"
    dir_b = tmp_path / "b"
    (dir_a / "bin").mkdir(parents=True)
    (dir_a / "bin" / "launcher-ftl").write_text("x")
    dir_b.mkdir()

    # WHEN checked
    result = check_bin_identical({"amd64": dir_a, "arm64": dir_b})

    # THEN an error is returned
    assert result is not None
    assert "missing" in result


def test_check_bin_identical_single_arch(tmp_path: pathlib.Path):
    """None when only one architecture is provided."""
    # GIVEN a single extraction dir
    dir_a = tmp_path / "a"
    dir_a.mkdir()

    # WHEN checked
    result = check_bin_identical({"amd64": dir_a})

    # THEN no error (nothing to compare)
    assert result is None


# -- check_logs_slot ---------------------------------------------------


def test_check_logs_slot_present():
    """None when the logs slot is present and read-only."""
    # GIVEN a parsed snap.yaml with a valid logs content slot
    doc: dict[str, object] = {
        "name": "pihole",
        "slots": {
            "logs": {
                "interface": "content",
                "source": {"read": ["$SNAP_COMMON/var/log/pihole"]},
            }
        },
    }

    # WHEN checked
    result = check_logs_slot({"amd64": doc})

    # THEN no error
    assert result is None


def test_check_logs_slot_no_slots_mapping():
    """Error when the document has no 'slots' key."""
    # GIVEN a parsed snap.yaml without slots
    doc: dict[str, object] = {"name": "pihole"}

    # WHEN checked
    result = check_logs_slot({"amd64": doc})

    # THEN an error is returned
    assert result is not None
    assert "no 'slots'" in result


def test_check_logs_slot_no_logs_slot():
    """Error when the logs slot is absent."""
    # GIVEN a parsed snap.yaml with slots but no logs
    doc: dict[str, object] = {
        "name": "pihole",
        "slots": {
            "other": {
                "interface": "content",
                "source": {"read": ["/x"]},
            }
        },
    }

    # WHEN checked
    result = check_logs_slot({"amd64": doc})

    # THEN an error is returned
    assert result is not None
    assert "no 'logs' slot" in result


def test_check_logs_slot_wrong_interface():
    """Error when the logs slot has the wrong interface."""
    # GIVEN a logs slot with interface: dbus
    doc: dict[str, object] = {
        "name": "pihole",
        "slots": {
            "logs": {
                "interface": "dbus",
                "source": {"read": ["$SNAP_COMMON/var/log/pihole"]},
            }
        },
    }

    # WHEN checked
    result = check_logs_slot({"amd64": doc})

    # THEN an error is returned
    assert result is not None
    assert "interface" in result


def test_check_logs_slot_no_source_mapping():
    """Error when the logs slot has no source mapping."""
    # GIVEN a logs slot without a source
    doc: dict[str, object] = {
        "name": "pihole",
        "slots": {"logs": {"interface": "content"}},
    }

    # WHEN checked
    result = check_logs_slot({"amd64": doc})

    # THEN an error is returned
    assert result is not None
    assert "no 'source'" in result


def test_check_logs_slot_no_read_source():
    """Error when the logs slot has no source.read."""
    # GIVEN a logs slot with source but no read
    doc: dict[str, object] = {
        "name": "pihole",
        "slots": {"logs": {"interface": "content", "source": {}}},
    }

    # WHEN checked
    result = check_logs_slot({"amd64": doc})

    # THEN an error is returned
    assert result is not None
    assert "no 'source.read'" in result


def test_check_logs_slot_empty_read():
    """Error when the logs slot has an empty read list."""
    # GIVEN a logs slot with an empty read list
    doc: dict[str, object] = {
        "name": "pihole",
        "slots": {
            "logs": {
                "interface": "content",
                "source": {"read": []},
            }
        },
    }

    # WHEN checked
    result = check_logs_slot({"amd64": doc})

    # THEN an error is returned
    assert result is not None
    assert "no 'source.read'" in result


def test_check_logs_slot_has_write_source():
    """Error when the logs slot has a write source (not read-only)."""
    # GIVEN a logs slot with a write source
    doc: dict[str, object] = {
        "name": "pihole",
        "slots": {
            "logs": {
                "interface": "content",
                "source": {
                    "read": ["$SNAP_COMMON/var/log/pihole"],
                    "write": ["$SNAP_DATA/writable"],
                },
            }
        },
    }

    # WHEN checked
    result = check_logs_slot({"amd64": doc})

    # THEN an error is returned
    assert result is not None
    assert "'source.write'" in result


def test_check_logs_slot_decoy_content_interface_elsewhere():
    """A content interface on a different slot is not a false pass."""
    # GIVEN a snap.yaml where 'interface: content' and 'read:' exist
    # but on a slot named 'other', not 'logs'
    doc: dict[str, object] = {
        "name": "pihole",
        "slots": {
            "other": {
                "interface": "content",
                "source": {"read": ["$SNAP_COMMON/var/log/pihole"]},
            }
        },
    }

    # WHEN checked
    result = check_logs_slot({"amd64": doc})

    # THEN the check fails because there is no 'logs' slot
    assert result is not None
    assert "no 'logs' slot" in result


def test_check_logs_slot_decoy_app_named_logs():
    """An app named 'logs' is not mistaken for a slot."""
    # GIVEN a snap.yaml with an app named 'logs' but no logs slot
    doc: dict[str, object] = {
        "name": "pihole",
        "apps": {"logs": {"command": "bin/logs"}},
        "slots": {
            "other": {
                "interface": "content",
                "source": {"read": ["/x"]},
            }
        },
    }

    # WHEN checked
    result = check_logs_slot({"amd64": doc})

    # THEN the check fails because there is no 'logs' slot
    assert result is not None
    assert "no 'logs' slot" in result
