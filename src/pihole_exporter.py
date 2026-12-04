"""Manage the ``pihole-exporter`` snap — install, configure, verify.

See ADR-0008 §2.2. Owns every effect on the exporter and every
read-back; never imports ``ops``.
"""

import contextlib
import logging
import os
import platform
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Generator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import final

import tenacity
from charmlibs import snap, systemd

from pihole_state import (
    EXPORTER_DAEMON,
    EXPORTER_DROP_IN,
    EXPORTER_METRICS_ORIGIN,
    EXPORTER_SNAP_NAME,
    EXPOSITION_MARKERS,
    expected_exporter_drop_in,
    exporter_revision_for,
)

logger = logging.getLogger(__name__)

INSTALL_ATTEMPTS = 3
INSTALL_WAIT = tenacity.wait_fixed(2) + tenacity.wait_random(0, 5)
"""Bounded, in-hook retry for a snap store that is genuinely flaky."""

METRICS_POLL_INTERVAL = 2.0
"""Seconds between ``GET /metrics`` polls while waiting for the
exporter to start serving."""

SNAPD_REMEDY = "check `snap changes` and `journalctl -u snapd` on the machine"
"""Where to look when snapd failed."""

# -- Error type. -------------------------------------------------------


# Not frozen: ops assigns ``exc.__traceback__`` on handler exit,
# which raises ``FrozenInstanceError`` on a frozen instance.
@final
@dataclass
class PiholeExporterError(Exception):
    """A workload operation did not produce the state it claimed to."""

    operation: str
    expected: str
    actual: str
    remedy: str = ""

    def __str__(self) -> str:
        """Render the failure as a single line for ``juju status``."""
        detail = f"{self.operation}: expected {self.expected}, but {self.actual}"
        return f"{detail}; {self.remedy}" if self.remedy else detail


@contextlib.contextmanager
def _converting_snapd_failure(operation: str, remedy: str) -> Generator[None]:
    """Turn a ``charmlibs.snap`` failure into one this charm owns."""
    try:
        yield
    except snap.Error as err:
        raise PiholeExporterError(
            operation=operation,
            expected="snapd to carry the request out",
            actual=f"it raised {type(err).__name__}: {err}",
            remedy=remedy,
        ) from err


def _urlopen_read(url: str, timeout: float) -> str:
    """Fetch a URL and return its decoded body text.

    Extracted so the exporter readiness check can be faked without
    patching ``urllib`` at module level.
    """
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


type _URLReader = Callable[[str, float], str]
"""The ``/metrics`` probe function shape, injected for testability."""


# -- The workload owner. -----------------------------------------------


@final
class PiholeExporter:
    """Own every effect on the exporter snap.

    Knows nothing about ops.
    """

    def __init__(
        self,
        cache_factory: Callable[[], Mapping[str, snap.Snap]] = snap.SnapCache,
        drop_in: Path = EXPORTER_DROP_IN,
        retry_wait: tenacity.wait.WaitBaseT = INSTALL_WAIT,
        machine: Callable[[], str] = platform.machine,
        read_url: _URLReader = _urlopen_read,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._cache_factory = cache_factory
        self._drop_in = drop_in
        self._retry_wait = retry_wait
        self._machine = machine
        self._read_url = read_url
        self._monotonic = monotonic
        self._sleep = sleep

    # -- Fact reads. ---------------------------------------------------

    def revision(self) -> str | None:
        """Return the installed revision, or None if not installed."""
        exporter = self._snap()
        if exporter is None or not exporter.present:
            return None
        return exporter.revision

    def refresh_held(self) -> bool:
        """Whether snapd will not auto-refresh the exporter snap."""
        exporter = self._snap()
        if exporter is None:
            return False
        return exporter.held

    def pinned_revision(self) -> str | None:
        """Report the revision this charm pins for this machine.

        None on an architecture ``EXPORTER_SNAP_REVISIONS`` does not
        cover.
        """
        return exporter_revision_for(self._machine())

    def active(self) -> bool:
        """Whether the exporter daemon is running."""
        exporter = self._snap()
        if exporter is None:
            return False
        svc = exporter.services.get(EXPORTER_DAEMON)
        if svc is None:
            return False
        return svc.get("active", False) is True

    def metrics_ready(self) -> bool:
        """Whether ``GET /metrics`` on the loopback answers.

        Returns True only when the body contains Prometheus
        exposition-format markers (``# HELP`` or ``# TYPE``). An
        HTTP 200 HTML error page or JSON response is not exposition
        text and returns False (S5).
        """
        try:
            body = self._read_url(EXPORTER_METRICS_ORIGIN + "/metrics", 5.0)
        except (urllib.error.URLError, OSError) as err:
            _ = err
            return False
        return any(
            line.startswith(marker) for line in body.splitlines() for marker in EXPOSITION_MARKERS
        )

    def drop_in_matches(self, expected: str) -> bool:
        """Whether the on-disk drop-in matches the expected content.

        Read-only — safe to call from ``fetch``. See B1.
        """
        try:
            return self._drop_in.exists() and self._drop_in.read_text(encoding="utf-8") == expected
        except OSError:
            return False

    # -- Effects. ------------------------------------------------------

    def install(self) -> None:
        """Install the exporter snap at the pinned revision and hold it.

        The revision is charm policy (ADR-0010). The hold prevents
        snapd's auto-refresh timer from replacing the pinned revision.

        Raises:
            PiholeExporterError: The snap could not be installed, the
                architecture is not covered, or the installed revision
                does not match the pin.
        """
        pinned = exporter_revision_for(self._machine())
        if pinned is None:
            raise PiholeExporterError(
                operation=f"installing the {EXPORTER_SNAP_NAME} snap",
                expected="a pinned revision for this architecture",
                actual=f"no revision in EXPORTER_SNAP_REVISIONS for {self._machine()!r}",
                remedy="add a revision for this architecture to EXPORTER_SNAP_REVISIONS",
            )

        @tenacity.retry(
            retry=tenacity.retry_if_exception_type(snap.Error),
            wait=self._retry_wait,
            stop=tenacity.stop_after_attempt(INSTALL_ATTEMPTS),
            reraise=True,
        )
        def _ensure() -> None:
            exporter = self._snap()
            if exporter is None:
                raise PiholeExporterError(
                    operation=f"looking up {EXPORTER_SNAP_NAME!r} in the snap cache",
                    expected="the snap to be resolvable",
                    actual="the snap cache did not return it",
                    remedy="check `snap list pihole-exporter` on the machine",
                )
            with _converting_snapd_failure(
                f"installing the {EXPORTER_SNAP_NAME} snap",
                SNAPD_REMEDY,
            ):
                exporter.ensure(snap.SnapState.Present, revision=pinned)

        _ensure()

        # Hold against auto-refresh so the pinned revision stays.
        exporter = self._snap()
        if exporter is None:
            raise PiholeExporterError(
                operation="holding the exporter snap after install",
                expected="the snap to be in the cache",
                actual="it was not found",
                remedy=SNAPD_REMEDY,
            )
        with _converting_snapd_failure(
            f"holding the {EXPORTER_SNAP_NAME} snap",
            SNAPD_REMEDY,
        ):
            exporter.hold()

        # Read-back: hold() returning without error is not evidence
        # the hold landed (rule 6). Mirror pihole.hold_refresh().
        if not self.refresh_held():
            raise PiholeExporterError(
                operation=f"holding the {EXPORTER_SNAP_NAME} snap",
                expected="snapd to report it held",
                actual="the snap is not held after hold()",
                remedy=SNAPD_REMEDY,
            )

        installed = self.revision()
        if installed != pinned:
            raise PiholeExporterError(
                operation=f"installing the {EXPORTER_SNAP_NAME} snap",
                expected=f"revision {pinned}",
                actual=f"revision {installed}",
                remedy=SNAPD_REMEDY,
            )

    def remove(self) -> None:
        """Remove the exporter snap. Idempotent.

        Raises:
            PiholeExporterError: The snap could not be removed.
        """
        exporter = self._snap()
        if exporter is None or not exporter.present:
            logger.debug("Exporter snap not installed; nothing to remove.")
            return

        with _converting_snapd_failure(
            f"removing the {EXPORTER_SNAP_NAME} snap",
            SNAPD_REMEDY,
        ):
            exporter.ensure(snap.SnapState.Absent)

        if self.revision() is not None:
            raise PiholeExporterError(
                operation=f"removing the {EXPORTER_SNAP_NAME} snap",
                expected="the snap to be absent",
                actual="it is still present",
                remedy=SNAPD_REMEDY,
            )

    def write_drop_in(self, password: str) -> None:
        """Write the systemd drop-in for the exporter daemon, mode 0600.

        Idempotent: reads first and only writes when the content
        differs. Written atomically: a temporary file at mode 0600 is
        renamed into place, so the plaintext password is never briefly
        world-readable (S6).

        The hostname, port, and protocol are constants; only the
        password varies (S7).

        Raises:
            PiholeExporterError: The drop-in could not be written
                or read back.
        """
        content = expected_exporter_drop_in(password)
        drop_in = self._drop_in
        operation = f"writing the exporter drop-in at {drop_in}"

        # Read first: skip the write when already converged.
        try:
            if drop_in.exists() and drop_in.read_text(encoding="utf-8") == content:
                logger.debug("Exporter drop-in already matches; skipping write.")
                return
        except OSError as err:
            raise PiholeExporterError(
                operation=operation,
                expected="the drop-in to be readable",
                actual=f"the read failed: {err}",
                remedy=f"check permissions on {drop_in.parent}",
            ) from err

        # Write atomically at mode 0600 from creation: open a temp
        # file with the correct mode, write, then rename into place.
        # The rename is atomic on the same filesystem, so there is
        # no window where the final file is world-readable.
        drop_in.parent.mkdir(parents=True, exist_ok=True)
        tmp = drop_in.with_suffix(drop_in.suffix + ".tmp")
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                os.write(fd, content.encode("utf-8"))
            finally:
                os.close(fd)
            os.replace(tmp, drop_in)
        except OSError as err:
            raise PiholeExporterError(
                operation=operation,
                expected="the drop-in to be on disk",
                actual=f"the write failed: {err}",
                remedy=f"check permissions and free space on {drop_in.parent}",
            ) from err

        try:
            systemd.daemon_reload()
        except systemd.SystemdError as err:
            raise PiholeExporterError(
                operation="reloading systemd after writing the exporter drop-in",
                expected="daemon-reload to succeed",
                actual=f"it failed: {err}",
                remedy="check `systemctl status` on the machine",
            ) from err

        # Read-back: the write claim is not evidence (rule 6).
        try:
            on_disk = drop_in.read_text(encoding="utf-8")
        except OSError as err:
            raise PiholeExporterError(
                operation=operation,
                expected="the drop-in to be readable after the write",
                actual=f"the read-back failed: {err}",
                remedy=f"check permissions on {drop_in}",
            ) from err
        if on_disk != content:
            raise PiholeExporterError(
                operation=operation,
                expected="the drop-in to contain the desired config",
                actual="the file does not match after the write",
                remedy=f"check permissions on {drop_in}",
            )

    def remove_drop_in(self) -> None:
        """Remove the exporter's systemd drop-in. Idempotent.

        Raises:
            PiholeExporterError: The drop-in could not be removed or
                survived the deletion.
        """
        drop_in = self._drop_in
        operation = f"removing the exporter drop-in at {drop_in}"
        if not drop_in.exists():
            logger.debug("No exporter drop-in to remove; nothing to do.")
            return
        try:
            drop_in.unlink()
        except OSError as err:
            raise PiholeExporterError(
                operation=operation,
                expected="the drop-in to be gone",
                actual=f"the deletion failed: {err}",
                remedy=f"run `rm -f {drop_in}` on the machine",
            ) from err
        if drop_in.exists():
            raise PiholeExporterError(
                operation=operation,
                expected="the drop-in to be gone",
                actual="it is still on disk",
                remedy=f"run `rm -f {drop_in}` on the machine",
            )
        try:
            systemd.daemon_reload()
        except systemd.SystemdError as err:
            raise PiholeExporterError(
                operation="reloading systemd after removing the exporter drop-in",
                expected="daemon-reload to succeed",
                actual=f"it failed: {err}",
                remedy="check `systemctl status` on the machine",
            ) from err
        logger.info("Removed the exporter drop-in at %s.", drop_in)

    def start(self) -> None:
        """Start the exporter daemon (``enable=True``).

        Read-back after the call verifies the service is active (S1).
        Mirror ``pihole.start()``'s ``ftl_status().active`` check.

        Raises:
            PiholeExporterError: The daemon could not be started.
        """
        exporter = self._snap()
        if exporter is None:
            raise PiholeExporterError(
                operation="starting the exporter daemon",
                expected="the snap to be in the cache",
                actual="it was not found",
                remedy=SNAPD_REMEDY,
            )
        with _converting_snapd_failure(
            "starting the exporter daemon",
            SNAPD_REMEDY,
        ):
            exporter.start([EXPORTER_DAEMON], enable=True)

        # Read-back: an exit code is not evidence (rule 6).
        if not self.active():
            raise PiholeExporterError(
                operation="starting the exporter daemon",
                expected="the daemon to be active after start",
                actual="it is not active",
                remedy=f"check `snap services {EXPORTER_SNAP_NAME}` on the machine",
            )

    def restart(self) -> None:
        """Restart the exporter daemon.

        The ``Environment=`` drop-in is read at process start, so a
        rotated password needs a restart to take effect (B1).

        Raises:
            PiholeExporterError: The daemon could not be restarted.
        """
        exporter = self._snap()
        if exporter is None:
            raise PiholeExporterError(
                operation="restarting the exporter daemon",
                expected="the snap to be in the cache",
                actual="it was not found",
                remedy=SNAPD_REMEDY,
            )
        with _converting_snapd_failure(
            "restarting the exporter daemon",
            SNAPD_REMEDY,
        ):
            exporter.restart([EXPORTER_DAEMON])

        # Read-back: verify the daemon came back.
        if not self.active():
            raise PiholeExporterError(
                operation="restarting the exporter daemon",
                expected="the daemon to be active after restart",
                actual="it is not active",
                remedy=f"check `snap services {EXPORTER_SNAP_NAME}` on the machine",
            )

    def await_metrics(self, timeout: float) -> None:
        """Poll ``GET /metrics`` until it returns exposition text.

        An exit code is not evidence (rule 6); only the response body
        proves the daemon is serving.

        Raises:
            PiholeExporterError: The timeout elapsed before ``/metrics``
                answered.
        """
        deadline = self._monotonic() + timeout
        while self._monotonic() < deadline:
            if self.metrics_ready():
                return
            self._sleep(METRICS_POLL_INTERVAL)
        raise PiholeExporterError(
            operation="waiting for the exporter to serve /metrics",
            expected="/metrics to return exposition text",
            actual="it did not answer within the timeout",
            remedy=f"check `snap logs {EXPORTER_SNAP_NAME}` on the machine",
        )

    # -- Internal. -----------------------------------------------------

    def _snap(self) -> snap.Snap | None:
        """Return the exporter snap from the cache, or None."""
        return self._cache_factory().get(EXPORTER_SNAP_NAME)
