"""Tests for the ``exporter`` workload module.

The module talks to snapd and systemd through ``charmlibs``, to the
filesystem through stdlib, and to the exporter's HTTP endpoint.
Every seam is injected, so the tests fake the workload rather than
patching ``subprocess`` or ``urllib`` at module level.
"""

import os as _os
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast
from unittest.mock import MagicMock

import charmlibs.systemd
import pytest
import tenacity
from charmlibs import snap

from pihole_exporter import (
    EXPORTER_SNAP_NAME,
    PiholeExporter,
    PiholeExporterError,
    _urlopen_read,  # pyright: ignore[reportPrivateUsage]
)
from pihole_state import (
    EXPORTER_SNAP_REVISIONS,
    expected_exporter_drop_in,
)


@dataclass
class FakeMetricsReader:
    """A fake metrics endpoint, controllable from tests."""

    text: str = ""
    should_fail: bool = False

    def __call__(self, url: str, timeout: float) -> str:
        """Fetch the URL, or fail as a connection error would."""
        if self.should_fail:
            raise urllib.error.URLError("Connection refused")
        return self.text


class FakeClock:
    """A monotonic clock that only moves when something sleeps."""

    def __init__(self, now: float = 0.0) -> None:
        self.now = now
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        """Return the current fake time."""
        return self.now

    def sleep(self, seconds: float) -> None:
        """Record a sleep and advance."""
        self.sleeps.append(seconds)
        self.now += seconds


class FakeSnap:
    """A snap that records what it was told."""

    ensure_calls: list[tuple[snap.SnapState, str | None, str | None]]
    hold_calls: int
    held: bool
    start_calls: list[tuple[list[str] | None, bool]]
    restart_calls: list[tuple[list[str] | None, bool]]

    def __init__(
        self,
        *,
        present: bool = True,
        revision: str = "7",
        version: str | None = "1.4.0",
        enabled: bool = True,
        active: bool = True,
        refusal: Exception | None = None,
        has_daemon: bool = True,
    ) -> None:
        self.present = present
        self.revision = revision
        self.version = version
        self.active = active
        self.refusal = refusal
        self.has_daemon = has_daemon
        self.ensure_calls = []
        self.hold_calls = 0
        self.held = False
        self.start_calls = []
        self.restart_calls = []

    @property
    def services(self) -> dict[str, dict[str, object]]:
        """What snapd would report."""
        if not self.present:
            return {}
        if not self.has_daemon:
            return {}
        # Keyed by the bare app name — snapd's own keying
        # (`services[app['name']]`), not the `<snap>.<app>` form.
        return {
            "daemon": {
                "daemon": "simple",
                "daemon_scope": "system",
                "enabled": True,
                "active": self.active,
                "activators": [],
            }
        }

    def ensure(
        self,
        state: snap.SnapState,
        *,
        channel: str | None = None,
        revision: str | None = None,
    ) -> None:
        """Install or remove the snap."""
        self.ensure_calls.append((state, channel, revision))
        if self.refusal is not None:
            raise self.refusal
        if state == snap.SnapState.Absent:
            self.present = False
        elif state == snap.SnapState.Present:
            self.present = True
            if revision is not None:
                self.revision = str(revision)

    def hold(self) -> None:
        """Hold the snap."""
        self.hold_calls += 1
        if self.refusal is not None:
            raise self.refusal
        self.held = True

    def start(
        self,
        services: list[str] | None = None,
        enable: bool = False,
    ) -> None:
        """Start services."""
        self.start_calls.append((services, enable))
        if self.refusal is not None:
            raise self.refusal
        self.active = True

    def restart(
        self,
        services: list[str] | None = None,
        reload: bool = False,
    ) -> None:
        """Restart services."""
        self.restart_calls.append((services, reload))
        if self.refusal is not None:
            raise self.refusal
        self.active = True


class FakeCache:
    """A snap cache that hands out one snap."""

    def __init__(self, fake_snap: FakeSnap | None = None) -> None:
        self.fake_snap = fake_snap

    def __call__(self) -> Mapping[str, snap.Snap]:
        """Return the cache."""
        if self.fake_snap is None:
            return {}
        return cast(
            "Mapping[str, snap.Snap]",
            {EXPORTER_SNAP_NAME: self.fake_snap},
        )


# -- Fixtures. --------------------------------------------------------


@pytest.fixture
def fake_snap() -> FakeSnap:
    """An installed, running snap."""
    return FakeSnap()


@pytest.fixture
def fake_cache(fake_snap: FakeSnap) -> FakeCache:
    """A cache holding an installed snap."""
    return FakeCache(fake_snap)


@pytest.fixture
def clock() -> FakeClock:
    """A clock that never waits."""
    return FakeClock()


@pytest.fixture
def metrics() -> FakeMetricsReader:
    """A metrics endpoint that returns exposition text."""
    return FakeMetricsReader(text="# HELP up Up\nup 1\n")


@pytest.fixture
def drop_in(tmp_path: Path) -> Path:
    """A temporary path for the drop-in."""
    return tmp_path / "override.conf"


@pytest.fixture(autouse=True)
def _mock_systemd(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prevent systemd calls from reaching the real systemctl."""
    monkeypatch.setattr(charmlibs.systemd, "daemon_reload", lambda: None)


@pytest.fixture
def exporter(
    fake_snap: FakeSnap,
    drop_in: Path,
    clock: FakeClock,
    metrics: FakeMetricsReader,
) -> PiholeExporter:
    """An PiholeExporter wired to fakes."""
    return PiholeExporter(
        cache_factory=FakeCache(fake_snap),
        drop_in=drop_in,
        retry_wait=tenacity.wait_none(),
        machine=lambda: "x86_64",
        read_url=metrics,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )


# -- Fact reads. ------------------------------------------------------


def test_revision_when_installed(exporter: PiholeExporter, fake_snap: FakeSnap):
    # GIVEN an installed snap
    # WHEN the revision is read
    # THEN it returns the installed revision
    assert exporter.revision() == fake_snap.revision


def test_revision_when_absent(exporter: PiholeExporter):
    # GIVEN an absent snap
    exporter._cache_factory = FakeCache(None)  # pyright: ignore[reportPrivateUsage]
    # WHEN the revision is read
    # THEN it returns None
    assert exporter.revision() is None


def test_active_when_running(exporter: PiholeExporter, fake_snap: FakeSnap):
    # GIVEN an active daemon
    # WHEN active is read
    # THEN it returns True
    assert exporter.active() is True


def test_active_when_stopped(exporter: PiholeExporter, fake_snap: FakeSnap):
    # GIVEN a stopped daemon
    fake_snap.active = False
    # WHEN active is read
    # THEN it returns False
    assert exporter.active() is False


@pytest.mark.parametrize(
    "body",
    ["# HELP up Up\nup 1\n", "# TYPE up gauge\nup 1\n"],
    ids=["help", "type"],
)
def test_metrics_ready_returns_true_on_exposition_text(
    exporter: PiholeExporter,
    metrics: FakeMetricsReader,
    body: str,
):
    """Each marker in ``EXPOSITION_MARKERS`` counts as ready."""
    # GIVEN /metrics returning exposition text with that marker
    metrics.text = body
    # WHEN metrics_ready is called
    # THEN it returns True
    assert exporter.metrics_ready() is True


def test_metrics_ready_returns_false_on_connection_error(
    exporter: PiholeExporter,
    metrics: FakeMetricsReader,
):
    # GIVEN /metrics that cannot be reached
    metrics.should_fail = True
    # WHEN metrics_ready is called
    # THEN it returns False
    assert exporter.metrics_ready() is False


@pytest.mark.parametrize(
    "body",
    [
        "<html><body>500 Internal Server Error</body></html>",
        "something went wrong",
        "",
    ],
    ids=["html-200", "plain-text", "empty"],
)
def test_metrics_ready_returns_false_on_non_exposition_text(
    exporter: PiholeExporter,
    metrics: FakeMetricsReader,
    body: str,
):
    """A 200 that is not exposition text is not ready (S5)."""
    # GIVEN /metrics returning a body with no line-start marker
    metrics.text = body
    # WHEN metrics_ready is called
    # THEN it returns False — no HELP/TYPE line
    assert exporter.metrics_ready() is False


def test_metrics_ready_returns_false_on_html_with_midline_help(
    exporter: PiholeExporter,
    metrics: FakeMetricsReader,
):
    """An HTTP 200 HTML page with # HELP mid-line is not ready (S5).

    The old substring-``in`` check would have returned True for this
    body, because ``# HELP`` appears as a substring.  The line-anchored
    check correctly returns False — the marker must start the line.
    """
    # GIVEN /metrics returning HTML that mentions # HELP inside a line
    metrics.text = "<html><body><p>Error: check # HELP output</p></body></html>"
    # WHEN metrics_ready is called
    # THEN it returns False — the marker is not at line start
    assert exporter.metrics_ready() is False


# -- Drop-in matching (B1). -----------------------------------------


def test_drop_in_matches_returns_true_on_match(exporter: PiholeExporter, drop_in: Path):
    """drop_in_matches returns True when the file matches expected."""
    # GIVEN a drop-in with known content
    content = expected_exporter_drop_in("secret123")
    drop_in.parent.mkdir(parents=True, exist_ok=True)
    drop_in.write_text(content, encoding="utf-8")

    # WHEN the match is checked
    # THEN it returns True
    assert exporter.drop_in_matches(content) is True


def test_drop_in_matches_returns_false_on_mismatch(exporter: PiholeExporter, drop_in: Path):
    """drop_in_matches returns False when the content differs."""
    # GIVEN a drop-in with different content
    drop_in.parent.mkdir(parents=True, exist_ok=True)
    drop_in.write_text("different content", encoding="utf-8")

    # WHEN the match is checked
    # THEN it returns False
    assert exporter.drop_in_matches(expected_exporter_drop_in("secret123")) is False


def test_drop_in_matches_returns_false_when_absent(exporter: PiholeExporter):
    """drop_in_matches returns False when the file doesn't exist."""
    # GIVEN no drop-in
    # WHEN the match is checked
    # THEN it returns False
    assert exporter.drop_in_matches("anything") is False


# -- Refresh held (S2). ------------------------------------------------


def test_refresh_held_when_held(exporter: PiholeExporter, fake_snap: FakeSnap):
    """refresh_held returns True after hold."""
    # GIVEN a held snap
    fake_snap.held = True
    # WHEN refresh_held is called
    # THEN it returns True
    assert exporter.refresh_held() is True


def test_refresh_held_when_not_held(exporter: PiholeExporter, fake_snap: FakeSnap):
    """refresh_held returns False when not held."""
    # GIVEN a snap not held
    fake_snap.held = False
    # WHEN refresh_held is called
    # THEN it returns False
    assert exporter.refresh_held() is False


# -- Install. ---------------------------------------------------------


def test_install_at_pinned_revision(
    exporter: PiholeExporter,
    fake_snap: FakeSnap,
):
    """Install calls ensure with the pinned revision."""
    # GIVEN a machine with no exporter
    fake_snap.present = False

    # WHEN install is called
    exporter.install()

    # THEN snap ensure was called with the pinned revision
    pinned = EXPORTER_SNAP_REVISIONS["amd64"]
    assert len(fake_snap.ensure_calls) >= 1
    _state, _channel, revision = fake_snap.ensure_calls[0]
    assert revision == pinned


def test_install_holds_the_snap(
    exporter: PiholeExporter,
    fake_snap: FakeSnap,
):
    """Install also holds the snap against auto-refresh."""
    # GIVEN a machine with no exporter
    fake_snap.present = False

    # WHEN install is called
    exporter.install()

    # THEN the snap is held
    assert fake_snap.hold_calls >= 1


def test_install_hold_readback_fails_when_not_held(
    exporter: PiholeExporter,
    fake_snap: FakeSnap,
):
    """The hold read-back catches a dishonest snapd (S2)."""
    # GIVEN a snap that accepts hold() but doesn't report held.
    # Replace hold() so it runs but never sets `held`.
    original_hold = fake_snap.hold

    def _liar_hold() -> None:
        original_hold()
        fake_snap.held = False  # undo the truth

    fake_snap.hold = _liar_hold
    fake_snap.present = False

    # WHEN install is called
    # THEN the read-back catches the missing hold
    with pytest.raises(PiholeExporterError, match="not held"):
        exporter.install()


def test_install_unpinned_architecture_raises():
    """An unpinned architecture raises PiholeExporterError."""
    # GIVEN an PiholeExporter on an unsupported architecture
    exp = PiholeExporter(
        cache_factory=FakeCache(FakeSnap(present=False)),
        machine=lambda: "armv7l",
        retry_wait=tenacity.wait_none(),
    )
    # WHEN install is called
    # THEN it raises, naming the architecture
    with pytest.raises(PiholeExporterError, match="armv7l"):
        exp.install()


def test_install_snapd_refusal_raises_exporter_error():
    """A snapd refusal surfaces as PiholeExporterError (S9b)."""
    # GIVEN a snap that refuses ensure
    refusal = snap.SnapError("the snap store is having a moment")
    fake_snap = FakeSnap(present=False, refusal=refusal)

    exp = PiholeExporter(
        cache_factory=FakeCache(fake_snap),
        retry_wait=tenacity.wait_none(),
    )
    # WHEN install is called
    # THEN the refusal is caught and wrapped
    with pytest.raises(PiholeExporterError, match="snapd"):
        exp.install()


# -- Write drop-in. ---------------------------------------------------


def test_write_drop_in_creates_with_mode_0600(
    exporter: PiholeExporter,
    drop_in: Path,
):
    """The drop-in is created with mode 0600 (S6)."""
    # GIVEN no existing drop-in
    # WHEN the drop-in is written
    exporter.write_drop_in(password="secret123")

    # THEN the file exists with restricted permissions
    assert drop_in.exists()
    mode = drop_in.stat().st_mode & 0o777
    assert mode == 0o600


def test_write_drop_in_is_idempotent_and_skips_effects(
    exporter: PiholeExporter,
    drop_in: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """Writing the same content twice rewrites nothing (S9e)."""
    # GIVEN the drop-in already written
    exporter.write_drop_in(password="secret123")
    first_content = drop_in.read_text(encoding="utf-8")

    # Record daemon-reload calls
    reload_count = [0]
    monkeypatch.setattr(
        charmlibs.systemd,
        "daemon_reload",
        lambda: reload_count.__setitem__(0, reload_count[0] + 1),
    )

    # WHEN the same content is written again
    exporter.write_drop_in(password="secret123")

    # THEN the file content is unchanged
    assert drop_in.read_text(encoding="utf-8") == first_content
    # AND no daemon-reload was triggered (the write was skipped)
    assert reload_count[0] == 0


def test_write_drop_in_rewrites_on_password_change(
    exporter: PiholeExporter,
    drop_in: Path,
):
    """A different password triggers a rewrite."""
    # GIVEN the drop-in already written with one password
    exporter.write_drop_in(password="oldpassword")
    first_content = drop_in.read_text(encoding="utf-8")
    assert "PIHOLE_PASSWORD=oldpassword" in first_content

    # WHEN a new password is written
    exporter.write_drop_in(password="newpassword")

    # THEN the file content changed
    new_content = drop_in.read_text(encoding="utf-8")
    assert new_content != first_content
    assert "PIHOLE_PASSWORD=newpassword" in new_content


def test_write_drop_in_readback_fails_if_content_mismatch(
    exporter: PiholeExporter,
    drop_in: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """If the read-back doesn't match, PiholeExporterError is raised."""
    # GIVEN a drop-in write that succeeds but the file is replaced
    # before the read-back. The new atomic write uses os.replace,
    # so we intercept that to write garbage into the final path.
    real_replace = _os.replace

    def _replace_then_corrupt(src: str, dst: str) -> None:
        real_replace(src, dst)
        # The real content landed; overwrite with garbage
        Path(dst).write_text("corrupted", encoding="utf-8")

    monkeypatch.setattr(_os, "replace", _replace_then_corrupt)

    # WHEN the drop-in is written
    # THEN the read-back catches the mismatch
    with pytest.raises(PiholeExporterError, match="does not match"):
        exporter.write_drop_in(password="secret123")


# -- Remove drop-in. --------------------------------------------------


def test_remove_drop_in_deletes_the_file(
    exporter: PiholeExporter,
    drop_in: Path,
):
    """Removing the drop-in deletes the file."""
    # GIVEN an existing drop-in
    exporter.write_drop_in(password="secret123")
    assert drop_in.exists()

    # WHEN it is removed
    exporter.remove_drop_in()

    # THEN the file is gone
    assert not drop_in.exists()


def test_remove_drop_in_is_idempotent(exporter: PiholeExporter):
    """Removing a non-existent drop-in is a no-op."""
    # GIVEN no drop-in
    # WHEN remove_drop_in is called
    # THEN it does not raise
    exporter.remove_drop_in()


# -- Start. -----------------------------------------------------------


def test_start_calls_snap_start(
    exporter: PiholeExporter,
    fake_snap: FakeSnap,
):
    """Start calls snap start with enable=True."""
    # GIVEN an installed snap
    # WHEN start is called
    exporter.start()

    # THEN snap.start was called with the daemon's bare app name
    # (charmlibs adds the snap prefix) and enable
    assert len(fake_snap.start_calls) == 1
    services, enable = fake_snap.start_calls[0]
    assert services is not None and "daemon" in services
    assert enable is True


@pytest.mark.parametrize("method", ["start", "restart"])
def test_readback_fails_when_not_active(
    exporter: PiholeExporter,
    fake_snap: FakeSnap,
    method: str,
):
    """The post-call read-back catches a dishonest snapd (S1)."""
    # GIVEN a snap that accepts the call but undoes the activation
    original = getattr(fake_snap, method)

    def _liar(*args: object, **kwargs: object) -> None:
        original(*args, **kwargs)
        fake_snap.active = False  # undo the truth

    setattr(fake_snap, method, _liar)

    # WHEN the method is called
    # THEN the read-back catches the missing activation
    with pytest.raises(PiholeExporterError, match="not active"):
        getattr(exporter, method)()


# -- Restart. ----------------------------------------------------------


def test_restart_calls_snap_restart(
    exporter: PiholeExporter,
    fake_snap: FakeSnap,
):
    """Restart calls snap restart with the daemon name."""
    # GIVEN an active daemon
    # WHEN restart is called
    exporter.restart()

    # THEN snap.restart was called with the bare app name
    assert len(fake_snap.restart_calls) == 1
    services, _reload = fake_snap.restart_calls[0]
    assert services is not None and "daemon" in services


# -- Await metrics. ---------------------------------------------------


def test_await_metrics_succeeds_when_ready(
    exporter: PiholeExporter,
    metrics: FakeMetricsReader,
    clock: FakeClock,
):
    """Await metrics returns when /metrics answers."""
    # GIVEN a ready metrics endpoint
    # WHEN the timeout is short enough
    try:
        exporter.await_metrics(timeout=1.0)
    except PiholeExporterError:
        # Should not raise when metrics are ready immediately
        pytest.fail("await_metrics raised when metrics were ready")


def test_await_metrics_raises_after_timeout(
    exporter: PiholeExporter,
    metrics: FakeMetricsReader,
    clock: FakeClock,
):
    """Await metrics raises PiholeExporterError when timed out."""
    # GIVEN a metrics endpoint that never answers
    metrics.should_fail = True

    # WHEN the timeout elapses
    with pytest.raises(PiholeExporterError, match="/metrics"):
        exporter.await_metrics(timeout=0.1)


def test_await_metrics_polls_until_ready(
    exporter: PiholeExporter,
    metrics: FakeMetricsReader,
):
    """After some failures, metrics eventually answer."""
    # GIVEN a metrics endpoint that fails twice then succeeds
    call_count = [0]

    def _flaky(url: str, timeout: float) -> str:
        call_count[0] += 1
        if call_count[0] < 3:
            raise urllib.error.URLError("Connection refused")
        return "# HELP up Up\nup 1\n"

    exporter._read_url = _flaky  # pyright: ignore[reportPrivateUsage]

    # WHEN the wait is called
    exporter.await_metrics(timeout=10.0)

    # THEN it eventually succeeded
    assert call_count[0] >= 3


# -- Remove. ----------------------------------------------------------


def test_remove_calls_snap_absent(
    exporter: PiholeExporter,
    fake_snap: FakeSnap,
):
    """Remove calls snap ensure Absent."""
    # GIVEN an installed snap
    # WHEN remove is called
    exporter.remove()

    # THEN snap ensure was called with Absent
    assert len(fake_snap.ensure_calls) == 1
    assert fake_snap.ensure_calls[0][0] == snap.SnapState.Absent


def test_remove_is_idempotent(exporter: PiholeExporter):
    """Removing an absent snap is a no-op."""
    # GIVEN no snap installed
    exporter._cache_factory = FakeCache(None)  # pyright: ignore[reportPrivateUsage]
    # WHEN remove is called
    # THEN it does not raise
    exporter.remove()


def test_remove_fails_when_still_present(
    exporter: PiholeExporter, monkeypatch: pytest.MonkeyPatch
):
    """The read-back catches a snap that survived removal (S9c)."""
    # GIVEN a snap that ignores ensure(Absent)

    # -- setup: installed snap that refuses to go absent
    fake = FakeSnap(present=True)

    # Patch ensure to not update present
    original_ensure = fake.ensure

    def _fake_ensure(
        state: snap.SnapState,
        *,
        channel: str | None = None,
        revision: str | None = None,
    ) -> None:
        original_ensure(state, channel=channel, revision=revision)
        # Force present back to True — simulate snapd lying
        fake.present = True

    fake.ensure = _fake_ensure

    exp = PiholeExporter(
        cache_factory=FakeCache(fake),
        retry_wait=tenacity.wait_none(),
    )

    # WHEN remove is called
    # THEN it catches the survival
    with pytest.raises(PiholeExporterError, match="still present"):
        exp.remove()


# -- PiholeExporterError is not frozen. -------------------------------


def test_exporter_error_survives_being_raised():
    """A PiholeExporterError can be raised and caught."""
    try:
        raise PiholeExporterError(
            operation="testing",
            expected="it to work",
            actual="it did not",
        )
    except PiholeExporterError as exc:
        assert "testing" in str(exc)
        # The traceback assignment must not raise FrozenInstanceError
        exc.__traceback__ = None


# -- PiholeExporterError → BlockedStatus (S9a). -----------------------
#
# The pure core converts PiholeExporterError into Blocked via the
# push-status channel. The workload module itself doesn't touch ops
# statuses — this test proves the error carries context for a human.


def test_exporter_error_message_includes_operation_and_remedy():
    """The error carries operation, expected, actual, and remedy."""
    err = PiholeExporterError(
        operation="testing the exporter",
        expected="it to work",
        actual="it did not",
        remedy="check logs",
    )
    msg = str(err)
    assert "testing the exporter" in msg
    assert "it to work" in msg
    assert "it did not" in msg
    assert "check logs" in msg


# -- Pinned revision (S4). ---------------------------------------------


def test_pinned_revision_uses_arch_map():
    """pinned_revision looks up EXPORTER_SNAP_REVISIONS by arch."""
    exp = PiholeExporter(
        cache_factory=FakeCache(FakeSnap(present=False)),
        machine=lambda: "aarch64",
        retry_wait=tenacity.wait_none(),
    )
    assert exp.pinned_revision() == EXPORTER_SNAP_REVISIONS["arm64"]


def test_pinned_revision_none_on_unknown_arch():
    """pinned_revision returns None for an architecture not covered."""
    # GIVEN an exporter on an unsupported architecture
    exp = PiholeExporter(
        cache_factory=FakeCache(FakeSnap(present=False)),
        machine=lambda: "riscv64",
        retry_wait=tenacity.wait_none(),
    )
    # WHEN the pinned revision is read
    # THEN it returns None
    assert exp.pinned_revision() is None


# -- refresh_held cache-miss (line 135). -------------------------


def test_refresh_held_when_snap_absent(exporter: PiholeExporter):
    """refresh_held returns False when the snap is not in the cache."""
    # GIVEN an absent snap
    exporter._cache_factory = FakeCache(None)  # pyright: ignore[reportPrivateUsage]
    # WHEN refresh_held is called
    # THEN it returns False
    assert exporter.refresh_held() is False


# -- active() edge cases. ----------------------------------------


def test_active_when_snap_absent(exporter: PiholeExporter):
    """Active returns False when the snap is not in the cache."""
    # GIVEN an absent snap
    exporter._cache_factory = FakeCache(None)  # pyright: ignore[reportPrivateUsage]
    # WHEN active is called
    # THEN it returns False
    assert exporter.active() is False


def test_active_when_daemon_missing_from_services():
    """Active returns False when services lacks the daemon key."""
    # GIVEN a snap whose services dict has no daemon entry
    fake = FakeSnap(present=True, has_daemon=False)
    exp = PiholeExporter(
        cache_factory=FakeCache(fake),
        retry_wait=tenacity.wait_none(),
    )
    # WHEN active is called
    # THEN it returns False
    assert exp.active() is False


# -- drop_in_matches OSError. ------------------------------------------


def test_drop_in_matches_oserror_returns_false(exporter: PiholeExporter, tmp_path: Path):
    """drop_in_matches returns False on OSError when reading."""
    # GIVEN a drop-in path that is a directory (read_text errors)
    dir_path = tmp_path / "not-a-file"
    dir_path.mkdir()
    exporter._drop_in = dir_path  # pyright: ignore[reportPrivateUsage]
    # WHEN drop_in_matches is called
    # THEN OSError is caught and False is returned
    assert exporter.drop_in_matches("anything") is False


# -- Install cache-miss branches. --------------------------------------


def test_install_cache_miss_in_ensure():
    """Cache-miss inside _ensure raises PiholeExporterError (214)."""
    # GIVEN an exporter whose cache never resolves the snap
    exp = PiholeExporter(
        cache_factory=FakeCache(None),
        retry_wait=tenacity.wait_none(),
        machine=lambda: "x86_64",
    )
    # WHEN install is called
    # THEN the cache-miss is caught and the remedy names the snap
    with pytest.raises(PiholeExporterError, match="to be resolvable"):
        exp.install()


def test_install_cache_miss_after_ensure():
    """Cache-miss after install, before hold, raises (line 231).

    Simulates a cache that "loses" the snap after ensure() succeeds.
    """
    # GIVEN a cache that returns the snap once then vanishes
    fake = FakeSnap(present=False)

    class VanishingCache:
        def __init__(self, snap: FakeSnap) -> None:
            self.snap = snap
            self.calls = 0

        def __call__(self) -> Mapping[str, snap.Snap]:
            self.calls += 1
            if self.calls <= 1:
                return cast(
                    "Mapping[str, snap.Snap]",
                    {EXPORTER_SNAP_NAME: cast(snap.Snap, self.snap)},
                )
            return {}

    exp = PiholeExporter(
        cache_factory=VanishingCache(fake),
        retry_wait=tenacity.wait_none(),
        machine=lambda: "x86_64",
    )
    # WHEN install is called
    # THEN the missing snap after ensure is caught
    with pytest.raises(PiholeExporterError, match="not found"):
        exp.install()


def test_install_revision_mismatch_after_ensure():
    """Revision mismatch after ensure raises PiholeExporterError."""
    # GIVEN a snap that installs but reports the wrong revision
    fake = FakeSnap(present=False)

    original_ensure = fake.ensure

    def _wrong_revision(
        state: snap.SnapState,
        *,
        channel: str | None = None,
        revision: str | None = None,
    ) -> None:
        original_ensure(state, channel=channel, revision=revision)
        fake.revision = "0"

    fake.ensure = _wrong_revision  # type: ignore[assignment]

    exp = PiholeExporter(
        cache_factory=FakeCache(fake),
        retry_wait=tenacity.wait_none(),
        machine=lambda: "x86_64",
    )
    # WHEN install is called
    # THEN the read-back catches the revision drift
    with pytest.raises(PiholeExporterError, match="revision"):
        exp.install()


# -- write_drop_in OSError / SystemdError branches. --------------------


def test_write_drop_in_read_first_oserror(exporter: PiholeExporter, tmp_path: Path):
    """Read-first OSError raises PiholeExporterError (lines 311-312)."""
    # GIVEN a drop-in path that is a directory
    dir_path = tmp_path / "drop-in-dir"
    dir_path.mkdir()
    exporter._drop_in = dir_path  # pyright: ignore[reportPrivateUsage]
    # WHEN the drop-in is written
    # THEN the read failure is caught and the remedy is included
    with pytest.raises(PiholeExporterError, match="readable"):
        exporter.write_drop_in(password="secret123")


def test_write_drop_in_atomic_write_oserror(
    exporter: PiholeExporter, monkeypatch: pytest.MonkeyPatch
):
    """Atomic-write OSError raises PiholeExporterError (332-333)."""

    # GIVEN os.open raising OSError during the atomic write
    def _failing_open(*args: object, **kwargs: object) -> object:
        raise OSError("disk full")

    monkeypatch.setattr(_os, "open", _failing_open)
    # WHEN the drop-in is written
    # THEN the write failure is caught
    with pytest.raises(PiholeExporterError, match="write failed"):
        exporter.write_drop_in(password="secret123")


def _write_drop_in_secret(e: PiholeExporter) -> None:
    """The write operation under test."""
    e.write_drop_in(password="secret123")


def _remove_drop_in(e: PiholeExporter) -> None:
    """The remove operation under test."""
    e.remove_drop_in()


@pytest.mark.parametrize(
    ("op", "call"),
    [("write", _write_drop_in_secret), ("remove", _remove_drop_in)],
)
def test_daemon_reload_failure_is_wrapped(
    exporter: PiholeExporter,
    drop_in: Path,
    monkeypatch: pytest.MonkeyPatch,
    op: str,
    call: Callable[[PiholeExporter], None],
):
    """SystemdError from daemon_reload is wrapped, either side."""
    # GIVEN a drop-in on disk for the removal to act on. The write
    # case must start from no drop-in: a matching one would
    # short-circuit before the reload.
    if op == "remove":
        exporter.write_drop_in(password="secret123")

    # AND a systemd daemon-reload that raises
    def _failing_reload() -> None:
        raise charmlibs.systemd.SystemdError("reload failed")

    monkeypatch.setattr(charmlibs.systemd, "daemon_reload", _failing_reload)
    # WHEN the operation runs
    # THEN the systemd failure is caught
    with pytest.raises(PiholeExporterError, match="daemon-reload"):
        call(exporter)


def test_write_drop_in_readback_oserror(
    exporter: PiholeExporter,
    drop_in: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """Read-back OSError after write raises PiholeExporterError."""
    # GIVEN a drop-in that is unwritable after the atomic write lands
    real_read_text = Path.read_text

    def _failing_read_text(
        self: Path,
        encoding: str | None = None,
        errors: str | None = None,
    ) -> str:
        if self == drop_in:
            raise OSError("permission denied")
        return real_read_text(self, encoding=encoding, errors=errors)

    monkeypatch.setattr(Path, "read_text", _failing_read_text)
    # WHEN the drop-in is written
    # THEN the read-back failure is caught
    with pytest.raises(PiholeExporterError, match="read-back failed"):
        exporter.write_drop_in(password="secret123")


# -- remove_drop_in OSError branches. ----------------------------------


def test_remove_drop_in_unlink_oserror(
    exporter: PiholeExporter,
    drop_in: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """Unlink OSError raises PiholeExporterError (lines 382-383)."""
    # GIVEN an existing drop-in
    exporter.write_drop_in(password="secret123")

    # AND unlink that raises
    def _failing_unlink(self: Path) -> None:
        raise OSError("permission denied")

    monkeypatch.setattr(Path, "unlink", _failing_unlink)
    # WHEN remove_drop_in is called
    # THEN the deletion failure is caught
    with pytest.raises(PiholeExporterError, match="deletion failed"):
        exporter.remove_drop_in()


def test_remove_drop_in_still_exists_after_unlink(
    exporter: PiholeExporter,
    drop_in: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """File-surviving-unlink raises PiholeExporterError (line 390)."""
    # GIVEN an existing drop-in
    exporter.write_drop_in(password="secret123")

    # AND unlink that succeeds but doesn't remove the file
    def _noop_unlink(self: Path) -> None:
        pass

    monkeypatch.setattr(Path, "unlink", _noop_unlink)
    # WHEN remove_drop_in is called
    # THEN the survival is caught
    with pytest.raises(PiholeExporterError, match="still on disk"):
        exporter.remove_drop_in()


# -- Start / restart cache-miss branches. ------------------------------


@pytest.mark.parametrize("method", ["start", "restart"])
def test_cache_miss_raises_our_error(exporter: PiholeExporter, method: str):
    """An absent snap is our Blocked, not an AttributeError."""
    # GIVEN an absent snap
    exporter._cache_factory = FakeCache(None)  # pyright: ignore[reportPrivateUsage]
    # WHEN the method is called
    # THEN the missing snap is caught
    with pytest.raises(PiholeExporterError, match="not found"):
        getattr(exporter, method)()


# -- _urlopen_read (the real default read_url, never faked). -----------


def test_urlopen_read_decodes_body_and_passes_timeout(
    monkeypatch: pytest.MonkeyPatch,
):
    """_urlopen_read fetches a URL and passes timeout, decoding."""
    # GIVEN a mocked urlopen
    mock_urlopen = MagicMock()
    mock_resp = MagicMock()
    mock_resp.read.return_value = b"hello world"
    mock_urlopen.return_value.__enter__.return_value = mock_resp
    monkeypatch.setattr(urllib.request, "urlopen", mock_urlopen)

    # WHEN _urlopen_read is called
    result = _urlopen_read("http://localhost:9979/metrics", 5.0)

    # THEN the body is decoded and the timeout is forwarded
    assert result == "hello world"
    mock_urlopen.assert_called_once_with("http://localhost:9979/metrics", timeout=5.0)
