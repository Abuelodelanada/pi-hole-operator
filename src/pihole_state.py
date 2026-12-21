"""The functional core: facts in, an ordered plan out.

See ADR-0003 §2.5, ADR-0006 §2.9, ADR-0011 §4.4,
and snap-constraints §4.4.
"""

import hashlib
import ipaddress
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Protocol, assert_never, cast, final

API_READY_TIMEOUT = 120.0
"""Seconds to wait for the HTTP API after starting the daemon."""

DHCP_BIND_TIMEOUT = 30.0
"""Seconds to wait for FTL to bind 67/udp after the DHCP enable."""

# Shared by pihole.py and ftl_api.py. See ADR-0009 §4.
SNAP_NAME = "pihole-by-rajannpatel"

SNAP_REVISIONS: Mapping[str, str] = {"amd64": "1495", "arm64": "1489"}
"""The revisions this charm's release is built against. See ADR-0010."""

_SNAP_ARCH: Mapping[str, str] = {"x86_64": "amd64", "aarch64": "arm64"}
"""`platform.machine()` spellings, mapped to the store's."""


def revision_for(machine: str) -> str | None:
    """The pinned revision for a `platform.machine()` value.

    None on an architecture this charm's release does not pin, which
    the workload answers by refusing to install rather than by taking
    whatever the store offers.
    """
    return SNAP_REVISIONS.get(_SNAP_ARCH.get(machine, ""))


def exporter_revision_for(machine: str) -> str | None:
    """The pinned exporter revision for a `platform.machine()` value."""
    return EXPORTER_SNAP_REVISIONS.get(_SNAP_ARCH.get(machine, ""))


SNAP_DATA = Path(f"/var/snap/{SNAP_NAME}/current")
"""Resolved through `current`; the real path is revision-versioned."""

PIHOLE_TOML = Path("etc/pihole/pihole.toml")
CLI_PW = Path("etc/pihole/cli_pw")
PWHASH_KEY = "webserver.api.pwhash"

type PortProtocol = Literal["tcp", "udp"]
"""What `ops.Port` accepts."""

DNS_PORTS: tuple[tuple[PortProtocol, int], ...] = (("tcp", 53), ("udp", 53))
"""DNS on both protocols — a bare int would mean TCP only."""

WEB_PORTS: tuple[tuple[PortProtocol, int], ...] = (("tcp", 80), ("tcp", 443))
"""The admin UI and HTTP API on the snap's stock `webserver.port`. 443
serves the self-signed certificate the snap's launcher generates on
first boot."""

NTP_PORTS: tuple[tuple[PortProtocol, int], ...] = (("udp", 123),)
"""The NTP server, only advertised when the operator enabled it."""

NTP_CLIENT_ACTIVE = False
"""The FTL NTP client is always disabled: the host's own time sync owns
the clock. In containers the adjustment can never succeed; on VMs it
would compete with the host daemon. See ADR-0006 §2.3 (amended
2026-11-19).
"""

MISC_NICE = -999
"""FTL's "disable niceness" value, held fixed. See ADR-0006 §2.3."""

GRAVITY_TIMER_UNIT = "snap.pihole-by-rajannpatel.gravity-sync.timer"
"""The systemd timer unit that drives the weekly gravity update."""

GRAVITY_TIMER_DROP_IN_DIR = Path(f"/etc/systemd/system/{GRAVITY_TIMER_UNIT}.d")
"""The host directory for the charm's override drop-in."""

GRAVITY_TIMER_DROP_IN = GRAVITY_TIMER_DROP_IN_DIR / "override.conf"
"""The host file the charm writes to set the gravity schedule."""

UNCONDITIONAL_PLUGS: tuple[str, ...] = (
    "system-observe",
    "hardware-observe",
    "mount-observe",
)
"""Plugs this charm always connects. See snap-constraints §3."""

DHCP_PLUGS: tuple[str, ...] = ("network-control", "firewall-control")
"""Plugs the DHCP server needs. See ADR-0006 §2.9."""

DHCP_PORTS: tuple[tuple[PortProtocol, int], ...] = (("udp", 67),)
"""The DHCP server port, advertised when DHCP is enabled.

See ADR-0006 §2.8.
"""

# -- TLS constants. See ADR-0011 §4.4 and snap-constraints §5.3. -----

TLS_CHARM_PEM = Path("etc/pihole/tls-charm.pem")
"""The charm-owned PEM file, relative to ``$SNAP_DATA``.

Used for host-side filesystem joins in ``pihole.py``
(``self._snap_data / TLS_CHARM_PEM``). Not the launcher's ``tls.pem``:
the launcher owns that file and FTL's self-regeneration logic recognises
its own certificates by issuer.
"""

TLS_CHARM_PEM_SANDBOX = "/etc/pihole/tls-charm.pem"
"""The in-sandbox absolute path FTL sees for the charm PEM.

Used as the ``webserver.tls.cert`` config value and for drift
comparison against ``pihole.toml``. FTL requires an absolute path
(snap-constraints §5.3, verified live 2026-11-27: a relative path
is rejected with HTTP 400).
"""

FTL_DEFAULT_TLS_CERT = "/etc/pihole/tls.pem"
"""The FTL default for ``webserver.tls.cert``.

The launcher's self-signed PEM. The charm reverts to this when the
TLS relation is removed.
"""

TLS_CERT_KEY = "webserver.tls.cert"
"""The FTL config key that points at the combined PEM file."""

TLS_VERIFY_TIMEOUT = 30.0
"""Seconds to wait for FTL to serve the new certificate on 443 after a
restart.
"""

# -- Local DNS domain. See ADR-0006 §2.12. ----------------------------

LOCAL_DOMAIN_KEY = "dns.domain.name"
"""The FTL config key that names the local DNS domain."""

# FTL's default for `dns.domain.name` (snap-constraints §7.2.3).
FTL_DEFAULT_LOCAL_DOMAIN = "lan"

# -- Local DNS records. See ADR-0006 §2.13. ---------------------------

DNS_HOSTS_KEY = "dns.hosts"
"""The FTL config key that holds the local DNS host records."""

REV_SERVERS_KEY = "dns.revServers"
"""The FTL config key that holds conditional forwarding entries."""

DHCP_HOSTS_KEY = "dhcp.hosts"
"""The FTL config key that holds static DHCP host reservations."""

CNAME_RECORDS_KEY = "dns.cnameRecords"
"""The FTL config key that holds local CNAME records."""

# -- Exporter constants. See ADR-0008 §2.2. ---------------------------

EXPORTER_SNAP_NAME = "pihole-exporter"
"""The community Prometheus exporter for Pi-hole, packaged as a snap."""

EXPORTER_SNAP_REVISIONS: Mapping[str, str] = {"amd64": "7", "arm64": "8"}
"""The exporter snap revisions this charm's release is built against.
See ADR-0010 — the same revision-is-policy argument applies."""

EXPORTER_SCRAPE_PORT = 9617
"""The port the exporter serves ``/metrics`` on (upstream default)."""

EXPORTER_DAEMON = "daemon"
"""The exporter daemon's **app name inside the snap** — bare, never
``<snap>.<app>``: charmlibs' ``Snap.start``/``restart`` prefix the snap
name themselves (``_snap_daemons`` builds ``<snap>.<service>``), and
``Snap.services`` keys by this same bare name. Same convention as
``pihole.py``'s ``FTL_SERVICE``. Found live 2026-12-04: the full name
made snapd reject ``snap start pihole-exporter.pihole-exporter.daemon``
while the unit fakes — which echo what they are given — stayed green.
The documented command confirms the shape:
``snap start pihole-exporter.daemon``."""

EXPORTER_SERVICE = f"snap.{EXPORTER_SNAP_NAME}.{EXPORTER_DAEMON}.service"
"""The full systemd unit name for the exporter daemon. Unlike
``EXPORTER_DAEMON`` this one is a unit name, so it carries both the
snap and the app: ``snap.<snap>.<app>.service``."""

EXPORTER_DROP_IN_DIR = Path(f"/etc/systemd/system/{EXPORTER_SERVICE}.d")
"""The host directory for the charm's environment drop-in."""

EXPORTER_DROP_IN = EXPORTER_DROP_IN_DIR / "override.conf"
"""The host file the charm writes to configure the exporter daemon."""

EXPORTER_METRICS_ORIGIN = f"http://127.0.0.1:{EXPORTER_SCRAPE_PORT}"
"""Loopback URL to probe ``/metrics`` after enabling the daemon."""

EXPORTER_METRICS_TIMEOUT = 30.0
"""Seconds to wait for the exporter to serve ``/metrics``."""

# The exporter connects to the Pi-hole API at the same origin the
# charm's own FTL API client uses. See ADR-0008 §2.2.
EXPORTER_PIHOLE_HOSTNAME = "127.0.0.1"
EXPORTER_PIHOLE_PORT = 80
EXPORTER_PIHOLE_PROTOCOL = "http"

# Prometheus exposition-format markers, line-start anchored to exclude
# body text that merely contains them as substrings (S5 — an HTTP 200
# HTML error page with "# HELP" mid-line must not pass as ready).
EXPOSITION_MARKERS: tuple[str, ...] = ("# HELP", "# TYPE")


def expected_exporter_drop_in(password: str) -> str:
    """Build the expected drop-in content for a given password.

    Pure — the pure core can compute what the file *should* contain
    without importing the workload module. Used by ``fetch()`` to
    detect drop-in drift (B1) without reading the file directly.
    """
    return (
        "[Service]\n"
        f"Environment=PIHOLE_HOSTNAME={EXPORTER_PIHOLE_HOSTNAME}\n"
        f"Environment=PIHOLE_PORT={EXPORTER_PIHOLE_PORT}\n"
        f"Environment=PIHOLE_PROTOCOL={EXPORTER_PIHOLE_PROTOCOL}\n"
        f"Environment=PIHOLE_PASSWORD={password}\n"
    )


def config_value(toml: Mapping[str, object], key: str) -> object | None:
    """Walk one dotted key through a parsed TOML document.

    Returns None when the document's shape does not reach the key.
    """
    node: object = toml
    for segment in key.split("."):
        if not isinstance(node, dict):
            return None
        # A parsed TOML table really is a str-keyed mapping of
        # anything; the cast tells pyright what isinstance cannot.
        node = cast("Mapping[str, object]", node).get(segment)
    return node


@final
@dataclass(frozen=True)
class DhcpPool:
    """The complete DHCP lease pool, applied atomically.

    See snap-constraints §4.4.
    """

    start: str
    end: str
    router: str
    netmask: str


# -- TLS intent ADT. See ADR-0011 §4.4. -------------------------------


@final
@dataclass(frozen=True)
class TLSOff:
    """No TLS relation: serve the snap's self-signed baseline."""


@final
@dataclass(frozen=True)
class TLSPending:
    """A TLS relation exists but no certificate has been assigned.

    ``provider_error`` carries the provider's error message verbatim
    when a request was denied; None while the request is still
    outstanding. See ADR-0011 §4.4.
    """

    provider_error: str | None = None


@final
@dataclass(frozen=True)
class TLSReady:
    """A certificate has been assigned and must be served."""

    pem: str = field(repr=False)


type TLSIntent = TLSOff | TLSPending | TLSReady
"""What the charm intends for the admin UI's TLS certificate."""


@final
@dataclass(frozen=True)
class ServiceStatus:
    """What snapd reports about a snap service."""

    enabled: bool
    active: bool


@final
@dataclass(frozen=True)
class PasswordUnset:
    """`pwhash` is empty: the config API accepts writes from anyone."""


@final
@dataclass(frozen=True)
class PasswordAccepted:
    """`POST /api/auth` returned 200 for the charm's password."""


@final
@dataclass(frozen=True)
class PasswordRejected:
    """`POST /api/auth` returned 401 for the charm's password."""


@final
@dataclass(frozen=True)
class PasswordUnverified:
    """A hash is set, but the API could not be consulted."""


type AdminPasswordState = PasswordUnset | PasswordAccepted | PasswordRejected | PasswordUnverified


@final
@dataclass(frozen=True)
class SnapCheckOk:
    """snap-check exit 0: the snap is healthy."""


@final
@dataclass(frozen=True)
class SnapCheckConfigError:
    """snap-check exit 1: a config error (plug disconnected, etc.)."""

    output: str


@final
@dataclass(frozen=True)
class SnapCheckRuntimeError:
    """snap-check exit 2: a runtime error (port conflict, etc.)."""

    output: str


type SnapCheckResult = SnapCheckOk | SnapCheckConfigError | SnapCheckRuntimeError
"""The three semantic exit codes of ``pihole snap-check``.

See snap-constraints §7.3.
"""


# -- Exporter state. See ADR-0008 §2.2. -------------------------------


@final
@dataclass(frozen=True)
class ExporterAbsent:
    """The ``pihole-exporter`` snap is not installed on this machine."""


@final
@dataclass(frozen=True)
class ExporterPresent:
    """Facts about the ``pihole-exporter`` snap read off the machine."""

    revision: str
    pinned_revision: str | None
    active: bool
    metrics_ready: bool
    drop_in_matches: bool = True


type ExporterState = ExporterAbsent | ExporterPresent


@final
@dataclass(frozen=True)
class APIFacts:
    """The two facts one authenticated API session can establish.

    See snap-constraints §7.2.4.
    """

    admin_password: AdminPasswordState
    api_ready: bool


@final
@dataclass(frozen=True)
class SnapAbsent:
    """The snap is not installed on this machine."""


@final
@dataclass(frozen=True)
class SnapPresent:
    """Facts read off the machine. Every field is observed."""

    revision: str
    pinned_revision: str | None
    refresh_held: bool
    version: str | None
    ftl_enabled: bool
    ftl_active: bool
    admin_password: AdminPasswordState
    api_ready: bool
    port53_released: bool
    port67_free: bool
    ntp_server_active: bool | None
    ntp_client_active: bool | None
    misc_nice: int | None
    upstream_dns: tuple[str, ...] | None
    listening_mode: str | None
    blocking_enabled: bool | None
    dnssec_enabled: bool | None
    connected_plugs: frozenset[str]
    gravity_schedule: str | None
    dhcp_active: bool | None
    dhcp_pool: DhcpPool | None
    machine_ipv4_addresses: frozenset[str] | None
    tls_cert_path: str | None
    tls_charm_pem_digest: str | None
    local_domain: str | None
    dns_hosts: tuple[str, ...] | None
    rev_servers: tuple[str, ...] | None
    dhcp_hosts: tuple[str, ...] | None
    cname_records: tuple[str, ...] | None
    exporter: ExporterState = ExporterAbsent()


type PiholeState = SnapAbsent | SnapPresent


@final
@dataclass(frozen=True)
class PiholeIntent:
    """What the deployment is supposed to look like.

    The password is `repr=False`. See ADR-0006 §2.1 and ADR-0011 §4.4.
    """

    admin_password: str = field(repr=False)
    upstream_dns: tuple[str, ...] | None = None
    listening_mode: str | None = None
    blocking_enabled: bool = True
    dnssec_enabled: bool = False
    ntp_server_enabled: bool = False
    gravity_schedule: str | None = None
    dhcp_enabled: bool = False
    dhcp_pool: DhcpPool | None = None
    local_domain: str | None = None
    local_dns_records: tuple[str, ...] | None = None
    conditional_forwarding: tuple[str, ...] | None = None
    dhcp_reservations: tuple[str, ...] | None = None
    local_cnames: tuple[str, ...] | None = None
    tls: TLSIntent = TLSOff()
    exporter_needed: bool = False


@final
@dataclass(frozen=True)
class NoIntentYet:
    """Nothing can be declared yet, so there is nothing to converge to.

    See ADR-0007 §4.1.
    """


type DeclaredIntent = NoIntentYet | PiholeIntent


@final
@dataclass(frozen=True)
class Active:
    """The workload is doing its job right now."""

    message: str = ""


@final
@dataclass(frozen=True)
class Maintenance:
    """This unit is busy, and the condition clears on its own."""

    message: str


@final
@dataclass(frozen=True)
class Blocked:
    """A human can act, and the message names the remedy."""

    message: str


type UnitStatus = Active | Maintenance | Blocked
"""The statuses this charm reports, without importing `ops`."""


@final
@dataclass(frozen=True)
class Report:
    """Report these statuses, and run no further diagnostic."""

    statuses: tuple[UnitStatus, ...]


@final
@dataclass(frozen=True)
class ReportThenDiagnose:
    """Report these statuses, then run snap-check for a diagnostic."""

    statuses: tuple[UnitStatus, ...]


type StatusReport = Report | ReportThenDiagnose


@final
@dataclass(frozen=True)
class ReleasePort53:
    """Take port 53 away from systemd-resolved."""


@final
@dataclass(frozen=True)
class HoldSnapRefresh:
    """Hold the snap against snapd's auto-refresh timer.

    See ADR-0010.
    """


@final
@dataclass(frozen=True)
class InstallSnap:
    """Install the snap at the pinned revision. See ADR-0010."""


@final
@dataclass(frozen=True)
class SetNtpServer:
    """Enable or disable the FTL NTP server on 123/udp.

    See ADR-0003 §2.4.
    """

    active: bool


@final
@dataclass(frozen=True)
class SetAdminPassword:
    """Close the unauthenticated-API hole before the daemon serves."""

    password: str = field(repr=False)


@final
@dataclass(frozen=True)
class StartFTL:
    """Start and enable the daemon the snap ships disabled."""


@final
@dataclass(frozen=True)
class RestartFTL:
    """Restart the FTL daemon so capability warnings clear.

    See snap-constraints §3 and ADR-0003 §2.4.
    """

    reason: str


@final
@dataclass(frozen=True)
class AwaitAPI:
    """Wait for the HTTP API, the only honest readiness signal."""

    timeout: float = API_READY_TIMEOUT


@final
@dataclass(frozen=True)
class SetFTLConfig:
    """Apply the drifted FTL keys over the HTTP API, in one PATCH.

    Sorted by key at construction. See ADR-0004 §5.5 and
    snap-constraints §7.2.8.
    """

    config: tuple[tuple[str, str | bool | int | tuple[str, ...]], ...]
    password: str = field(repr=False)

    def __init__(
        self,
        config: tuple[tuple[str, str | bool | int | tuple[str, ...]], ...],
        password: str,
    ) -> None:
        """Store the config sorted by key for deterministic ordering."""
        object.__setattr__(self, "config", tuple(sorted(config, key=lambda item: item[0])))
        object.__setattr__(self, "password", password)


@final
@dataclass(frozen=True)
class WaitForDhcpBind:
    """Wait until FTL demonstrably holds 67/udp, or fail the reconcile.

    See ADR-0006 §2.9.
    """

    timeout: float = DHCP_BIND_TIMEOUT


@final
@dataclass(frozen=True)
class Noop:
    """Nothing to do: the machine already matches intent."""


@final
@dataclass(frozen=True)
class ConnectPlugs:
    """Connect the snap plugs this intent needs.

    See snap-constraints §3.
    """

    plugs: tuple[str, ...]


@final
@dataclass(frozen=True)
class WriteGravityTimer:
    """Write the host systemd drop-in for the gravity timer schedule.

    See snap-constraints §2.2.
    """

    schedule: str


@final
@dataclass(frozen=True)
class RemoveGravityTimer:
    """Remove the host drop-in, restoring the snap's own timer."""


@final
@dataclass(frozen=True)
class WriteTLSCertificate:
    """Write the combined PEM to the charm-owned path, mode 0600.

    See ADR-0011 §4.4 and snap-constraints §5.3.
    """

    pem: str = field(repr=False)


@final
@dataclass(frozen=True)
class RemoveTLSCertificate:
    """Delete the charm-owned PEM file. Idempotent."""


@final
@dataclass(frozen=True)
class VerifyServedTLS:
    """TLS-handshake 127.0.0.1:443 and compare the served leaf's serial.

    Neither a PATCH's 200 nor an active service is evidence the new
    certificate is being served (rule 6). See ADR-0011 §4.4.
    """

    timeout: float = TLS_VERIFY_TIMEOUT


@final
@dataclass(frozen=True)
class InstallExporterSnap:
    """Install the ``pihole-exporter`` snap at the pinned revision.

    See ADR-0010.
    """


@final
@dataclass(frozen=True)
class RemoveExporterSnap:
    """Remove the ``pihole-exporter`` snap. Idempotent."""


@final
@dataclass(frozen=True)
class WriteExporterDropIn:
    """Write the systemd drop-in with Pi-hole API credentials.

    Mode 0600. Carries ``PIHOLE_HOSTNAME``, ``PIHOLE_PORT``,
    ``PIHOLE_PROTOCOL``, and ``PIHOLE_PASSWORD`` in the daemon's
    environment.
    """

    password: str = field(repr=False)


@final
@dataclass(frozen=True)
class RemoveExporterDropIn:
    """Remove the exporter's systemd drop-in. Idempotent."""


@final
@dataclass(frozen=True)
class StartExporter:
    """Start the exporter daemon (``enable=True``). Idempotent."""


@final
@dataclass(frozen=True)
class RestartExporter:
    """Restart the exporter daemon.

    The Environment= drop-in is read at process start, so a rotated
    password needs a restart to take effect. See B1.
    """


@final
@dataclass(frozen=True)
class AwaitExporterMetrics:
    """Poll ``GET /metrics`` on the loopback until it answers.

    An exit code is not evidence (rule 6); only an exposition-format
    response proves the daemon is serving.
    """

    timeout: float = EXPORTER_METRICS_TIMEOUT


type PiholeOutcome = (
    ReleasePort53
    | InstallSnap
    | HoldSnapRefresh
    | SetNtpServer
    | SetAdminPassword
    | StartFTL
    | RestartFTL
    | AwaitAPI
    | SetFTLConfig
    | WaitForDhcpBind
    | ConnectPlugs
    | WriteGravityTimer
    | RemoveGravityTimer
    | WriteTLSCertificate
    | RemoveTLSCertificate
    | VerifyServedTLS
    | InstallExporterSnap
    | RemoveExporterSnap
    | WriteExporterDropIn
    | RemoveExporterDropIn
    | StartExporter
    | RestartExporter
    | AwaitExporterMetrics
    | Noop
)


class PiholeFacts(Protocol):
    """The reads `fetch` needs, implemented by `pihole.Pihole`."""

    def installed_revision(self) -> str | None:
        """The installed snap revision, or None if it is absent."""
        ...

    def pinned_revision(self) -> str | None:
        """The revision this charm pins for this architecture."""
        ...

    def refresh_held(self) -> bool:
        """Whether snapd will not auto-refresh this snap."""
        ...

    def workload_version(self) -> str | None:
        """The Pi-hole version the snap declares, if any."""
        ...

    def ftl_status(self) -> ServiceStatus:
        """What snapd reports about the FTL daemon."""
        ...

    def api_facts(self, password: str) -> APIFacts:
        """Classify the password and probe readiness in one session."""
        ...

    def settled_api_facts(self, password: str) -> APIFacts:
        """Like `api_facts`, waiting out a restart if not ready."""
        ...

    def port53_released(self) -> bool:
        """Whether port 53 is free for Pi-hole."""
        ...

    def port67_free(self) -> bool:
        """Whether 67/udp is free for FTL's DHCP server."""
        ...

    def ntp_server_active(self) -> bool | None:
        """Whether FTL's NTP server is enabled on 123/udp.

        None when it cannot be read.
        """
        ...

    def ntp_client_active(self) -> bool | None:
        """`ntp.sync.active` as `pihole.toml` holds it.

        None when the file cannot answer.
        """
        ...

    def misc_nice(self) -> int | None:
        """`misc.nice` as `pihole.toml` holds it.

        None when the file cannot answer or the value is not an int.
        """
        ...

    def upstream_dns(self) -> tuple[str, ...] | None:
        """`dns.upstreams` as `pihole.toml` holds it.

        None when the file cannot answer.
        """
        ...

    def listening_mode(self) -> str | None:
        """`dns.listeningMode` as `pihole.toml` holds it."""
        ...

    def blocking_enabled(self) -> bool | None:
        """`dns.blocking.active` as `pihole.toml` holds it."""
        ...

    def dnssec_enabled(self) -> bool | None:
        """`dns.dnssec` as `pihole.toml` holds it."""
        ...

    def connected_plugs(self) -> frozenset[str]:
        """The set of snap plugs currently connected."""
        ...

    def gravity_schedule(self) -> str | None:
        """The schedule OUR drop-in imposes, or None if absent.

        Deliberately not the effective ``OnCalendar``: the snap ships
        its own randomized default.
        """
        ...

    def dhcp_active(self) -> bool | None:
        """Whether ``dhcp.active`` is true in ``pihole.toml``.

        None when the file cannot answer.
        """
        ...

    def dhcp_pool(self) -> DhcpPool | None:
        """The four DHCP pool keys as ``pihole.toml`` holds them.

        None when any of the four is absent.
        """
        ...

    def dhcp_hosts(self) -> tuple[str, ...] | None:
        """``dhcp.hosts`` as pihole.toml holds it.

        None when the file cannot answer.
        """
        ...

    def cname_records(self) -> tuple[str, ...] | None:
        """``dns.cnameRecords`` as pihole.toml holds it.

        None when the file cannot answer.
        """
        ...

    def machine_ipv4_addresses(self) -> frozenset[str] | None:
        """The IPv4 addresses on this machine's non-loopback interfaces.

        None when the command cannot be run. An empty set means the
        read succeeded and found none.
        """
        ...

    def tls_cert_path(self) -> str | None:
        """The configured ``webserver.tls.cert`` value from pihole.toml.

        None when the file cannot answer.
        """
        ...

    def tls_charm_pem_digest(self) -> str | None:
        """The SHA-256 hex digest of the charm-owned PEM file.

        None when the file is absent.
        """
        ...

    def local_domain(self) -> str | None:
        """The configured ``dns.domain.name`` value from pihole.toml.

        None when the file cannot answer.
        """
        ...

    def dns_hosts(self) -> tuple[str, ...] | None:
        """``dns.hosts`` as pihole.toml holds it.

        None when the file cannot answer.
        """
        ...

    def rev_servers(self) -> tuple[str, ...] | None:
        """``dns.revServers`` as pihole.toml holds it.

        None when the file cannot answer.
        """
        ...

    # -- Exporter facts. -----------------------------------------------

    def exporter_revision(self) -> str | None:
        """The installed revision of the exporter snap, or None."""
        ...

    def exporter_pinned_revision(self) -> str | None:
        """The exporter revision pinned for this architecture."""
        ...

    def exporter_active(self) -> bool:
        """Whether the exporter daemon is running."""
        ...

    def exporter_metrics_ready(self) -> bool:
        """Whether ``GET /metrics`` on the loopback answers."""
        ...

    def exporter_drop_in_matches(self, expected: str) -> bool:
        """Whether the on-disk drop-in matches the expected content.

        The pure core computes ``expected`` from the intent's password
        so it can detect a rotation-wedged exporter (B1) without
        reading the file itself.
        """
        ...


def assemble_tls_pem(leaf: str, chain: list[str], key: str) -> str:
    """Combine leaf, chain, and key into one PEM for FTL.

    Order: leaf + chain + key. FTL reads one combined PEM with both a
    ``CERTIFICATE`` and a ``PRIVATE KEY`` section. See snap-constraints
    §5.3 and ADR-0011 §4.4.
    """
    parts = [leaf.strip()]
    parts.extend(cert.strip() for cert in chain)
    parts.append(key.strip())
    return "\n".join(parts) + "\n"


def pem_digest(pem: str) -> str:
    """Return the SHA-256 hex digest of a PEM string."""
    return hashlib.sha256(pem.encode()).hexdigest()


def fetch(pihole: PiholeFacts, admin_password: str) -> PiholeState:
    """Read every fact the reconciler depends on, exactly once.

    Single-shot API readiness: the reconciler runs before any write in
    the hook, and `compute` emits `AwaitAPI` when the API is not ready.
    `admin_password` is a measurement input, not intent. See ADR-0004
    §5.7 and ADR-0007 §4.3.
    """
    return _fetch(pihole, admin_password, _single_shot_api_facts)


def fetch_settled(pihole: PiholeFacts, admin_password: str) -> PiholeState:
    """Read every fact for status collection, waiting out a restart.

    The settled read is used only when systemd reports FTL active; an
    FTL that is not running is never waited on. See ADR-0004 §5.7.
    """
    return _fetch(pihole, admin_password, _settled_api_facts)


def _single_shot_api_facts(
    pihole: PiholeFacts,
    _service: ServiceStatus,
    admin_password: str,
) -> APIFacts:
    """Probe API readiness once, without waiting."""
    return pihole.api_facts(admin_password)


def _settled_api_facts(
    pihole: PiholeFacts,
    service: ServiceStatus,
    admin_password: str,
) -> APIFacts:
    """Wait out a restart if FTL is active, otherwise probe once."""
    if service.active:
        return pihole.settled_api_facts(admin_password)
    return pihole.api_facts(admin_password)


def _fetch(
    pihole: PiholeFacts,
    admin_password: str,
    read_api: Callable[[PiholeFacts, ServiceStatus, str], APIFacts],
) -> PiholeState:
    """Build the state snapshot once, using the chosen API read."""
    revision = pihole.installed_revision()
    if revision is None:
        return SnapAbsent()

    service = pihole.ftl_status()
    api = read_api(pihole, service, admin_password)
    exporter_revision = pihole.exporter_revision()
    return SnapPresent(
        revision=revision,
        pinned_revision=pihole.pinned_revision(),
        refresh_held=pihole.refresh_held(),
        version=pihole.workload_version(),
        ftl_enabled=service.enabled,
        ftl_active=service.active,
        admin_password=api.admin_password,
        api_ready=api.api_ready,
        port53_released=pihole.port53_released(),
        port67_free=pihole.port67_free(),
        ntp_server_active=pihole.ntp_server_active(),
        ntp_client_active=pihole.ntp_client_active(),
        misc_nice=pihole.misc_nice(),
        upstream_dns=pihole.upstream_dns(),
        listening_mode=pihole.listening_mode(),
        blocking_enabled=pihole.blocking_enabled(),
        dnssec_enabled=pihole.dnssec_enabled(),
        connected_plugs=pihole.connected_plugs(),
        gravity_schedule=pihole.gravity_schedule(),
        dhcp_active=pihole.dhcp_active(),
        dhcp_pool=pihole.dhcp_pool(),
        machine_ipv4_addresses=pihole.machine_ipv4_addresses(),
        tls_cert_path=pihole.tls_cert_path(),
        tls_charm_pem_digest=pihole.tls_charm_pem_digest(),
        local_domain=pihole.local_domain(),
        dns_hosts=pihole.dns_hosts(),
        rev_servers=pihole.rev_servers(),
        dhcp_hosts=pihole.dhcp_hosts(),
        cname_records=pihole.cname_records(),
        exporter=ExporterAbsent()
        if exporter_revision is None
        else ExporterPresent(
            revision=exporter_revision,
            pinned_revision=pihole.exporter_pinned_revision(),
            active=pihole.exporter_active(),
            metrics_ready=pihole.exporter_metrics_ready(),
            drop_in_matches=pihole.exporter_drop_in_matches(
                expected_exporter_drop_in(admin_password)
            ),
        ),
    )


def compute(state: PiholeState, intent: PiholeIntent) -> Sequence[PiholeOutcome]:
    """Decide what to do. No IO, and no exceptions for control flow."""
    match state:
        case SnapAbsent():
            return _bootstrap(intent)
        case SnapPresent():
            return _converge(state, intent)
        case _ as unreachable:
            assert_never(unreachable)


def plugs_for(intent: PiholeIntent) -> tuple[str, ...]:
    """Return the snap plugs this intent needs.

    Unconditional plugs always; ``network-control`` and
    ``firewall-control`` join when DHCP is enabled.
    """
    if intent.dhcp_enabled:
        return UNCONDITIONAL_PLUGS + DHCP_PLUGS
    return UNCONDITIONAL_PLUGS


def _bootstrap(intent: PiholeIntent) -> Sequence[PiholeOutcome]:
    """Plan a first install, in the one order that is correct.

    See ADR-0005 §2.9, ADR-0010, snap-constraints §2.1, §3, §11, and
    ADR-0004 §4.
    """
    outcomes: list[PiholeOutcome] = [
        InstallSnap(),
        HoldSnapRefresh(),
        ReleasePort53(),
        ConnectPlugs(plugs=plugs_for(intent)),
        SetNtpServer(active=False),
        SetAdminPassword(intent.admin_password),
        StartFTL(),
        AwaitAPI(),
    ]
    # Always-managed keys applied after the API is up. DHCP lands on
    # the first converge, gated by dhcp_unservable. See snap-constraints
    # §4.4.
    ftl_config: list[tuple[str, str | bool | int | tuple[str, ...]]] = [
        ("dns.blocking.active", intent.blocking_enabled),
        ("dns.dnssec", intent.dnssec_enabled),
        ("ntp.sync.active", NTP_CLIENT_ACTIVE),
        ("misc.nice", MISC_NICE),
    ]
    outcomes.append(SetFTLConfig(config=tuple(ftl_config), password=intent.admin_password))
    if intent.gravity_schedule is not None:
        outcomes.append(WriteGravityTimer(schedule=intent.gravity_schedule))
    return tuple(outcomes)


def _converge(state: SnapPresent, intent: PiholeIntent) -> Sequence[PiholeOutcome]:
    """Plan the steps an already-installed machine still needs.

    A fully converged machine yields `(Noop(),)`.
    """
    outcomes: list[PiholeOutcome] = []
    if state.pinned_revision is not None and state.revision != state.pinned_revision:
        # A manual refresh, or a store-side move: re-pin (ADR-0010).
        # An unpinned architecture yields None and is answered by
        # `install`, which refuses rather than guessing.
        outcomes.append(InstallSnap())
    if not state.refresh_held:
        outcomes.append(HoldSnapRefresh())
    if not state.port53_released:
        outcomes.append(ReleasePort53())

    # Plug drift: ConnectPlugs before RestartFTL — capability
    # warnings clear only after a restart (snap-constraints §3).
    needed = frozenset(plugs_for(intent))
    restarted = False
    if not needed.issubset(state.connected_plugs):
        missing = sorted(needed - state.connected_plugs)
        outcomes.append(ConnectPlugs(plugs=tuple(missing)))
        # Plugs were just connected, so the capability warnings
        # cannot have cleared yet. Force an FTL restart so the
        # warnings disappear on the next status check. The restart
        # itself is idempotent — if the daemon is already down,
        # StartFTL brings it up instead.
        if state.ftl_enabled and state.ftl_active:
            outcomes.append(
                RestartFTL(
                    reason="connecting plugs clears capability warnings only after a restart"
                )
            )
            restarted = True

    # An NTP correction restarts FTL; the step brings its own gate.
    ntp_step = _ntp_step(state, intent)
    if ntp_step is not None:
        outcomes.append(ntp_step)
    if _needs_password(state.admin_password):
        outcomes.append(SetAdminPassword(intent.admin_password))
    if not (state.ftl_enabled and state.ftl_active):
        outcomes.append(StartFTL())
    if ntp_step is not None or not state.api_ready or restarted:
        outcomes.append(AwaitAPI())

    drifted = _drifted_config(state, intent)
    if drifted:
        outcomes.append(SetFTLConfig(config=drifted, password=intent.admin_password))

    # DHCP: pool PATCH before active PATCH. See _dhcp_steps and
    # snap-constraints §4.4.
    outcomes.extend(_dhcp_steps(state, intent))

    # TLS: file before PATCH, verify after. See ADR-0011 §4.4.
    outcomes.extend(_tls_steps(state, intent))

    # Gravity timer drift in both directions: set writes, unset removes.
    if intent.gravity_schedule is None:
        if state.gravity_schedule is not None:
            outcomes.append(RemoveGravityTimer())
    elif state.gravity_schedule != intent.gravity_schedule:
        outcomes.append(WriteGravityTimer(schedule=intent.gravity_schedule))

    # Exporter: presence converges from the cos-agent relation.
    # See ADR-0008 §2.2.
    outcomes.extend(_exporter_steps(state, intent))

    return tuple(outcomes) if outcomes else (Noop(),)


def _exporter_steps(state: SnapPresent, intent: PiholeIntent) -> tuple[PiholeOutcome, ...]:
    """Plan the exporter corrections, or empty when converged.

    The exporter connects to the Pi-hole API, so Pi-hole must be
    running before the exporter can start. See ADR-0008 §2.2.

    Drop-in drift detection (B1): the Environment= drop-in is read at
    process start, so a rotated password needs a restart to take
    effect. The converged arm (active ∧ metrics_ready) now checks
    ``drop_in_matches`` and emits a restart when it drifted, rather
    than relying on a no-op start.
    """
    if not intent.exporter_needed:
        # Not related: remove everything exporter-related.
        steps: list[PiholeOutcome] = []
        match state.exporter:
            case ExporterPresent():
                steps.append(RemoveExporterSnap())
                steps.append(RemoveExporterDropIn())
            case ExporterAbsent():
                pass
            case _ as unreachable:
                assert_never(unreachable)
        return tuple(steps)

    # Exporter needed. Pi-hole must be running before the exporter can
    # connect to it — an exporter started before FTL serves will fail.
    if not (state.ftl_enabled and state.ftl_active):
        return ()

    steps: list[PiholeOutcome] = []
    match state.exporter:
        case ExporterAbsent():
            # First install: snap, drop-in, start, then verify.
            steps.append(InstallExporterSnap())
            steps.append(WriteExporterDropIn(password=intent.admin_password))
            steps.append(StartExporter())
            steps.append(AwaitExporterMetrics())
        case ExporterPresent():
            # Revision drift: a manual refresh or store-side move.
            # Re-install at the pinned revision (S4, ADR-0010).
            if (
                state.exporter.pinned_revision is not None
                and state.exporter.revision != state.exporter.pinned_revision
            ):
                steps.append(InstallExporterSnap())
                steps.append(WriteExporterDropIn(password=intent.admin_password))
                steps.append(StartExporter())
                steps.append(AwaitExporterMetrics())
                return tuple(steps)

            # The drop-in always needs a write (the workload module
            # skips when content matches). A drifted drop-in means the
            # password changed while the daemon was running — the env
            # is read at process start, so a restart must follow.
            drop_in_drifted = not state.exporter.drop_in_matches
            steps.append(WriteExporterDropIn(password=intent.admin_password))

            if not state.exporter.active:
                # Daemon not running (crashed or never started after
                # install). Start it; the drop-in is already current.
                steps.append(StartExporter())
                steps.append(AwaitExporterMetrics())
            elif drop_in_drifted:
                # Active but the drop-in drifted — a rotated password
                # is in the file but the daemon still uses the old
                # one (B1). Restart, then verify metrics recover.
                steps.append(RestartExporter())
                steps.append(AwaitExporterMetrics())
            elif not state.exporter.metrics_ready:
                # Daemon running but not yet serving /metrics.
                steps.append(AwaitExporterMetrics())
            # else: converged — active, metrics ready, drop-in matches.
            # The drop-in write above is idempotent (no-op when
            # content is unchanged).
        case _ as unreachable:
            assert_never(unreachable)
    return tuple(steps)


def _ntp_step(state: SnapPresent, intent: PiholeIntent) -> SetNtpServer | None:
    """The NTP correction, or None when the server already matches."""
    if state.ntp_server_active != intent.ntp_server_enabled:
        return SetNtpServer(active=intent.ntp_server_enabled)
    return None


def _drifted_config(
    state: SnapPresent,
    intent: PiholeIntent,
) -> tuple[tuple[str, str | bool | int | tuple[str, ...]], ...]:
    """The FTL keys whose current value differs from intent.

    Unmanaged keys (None in intent) never drift. See ADR-0004 §5.4.
    """
    drifted: list[tuple[str, str | bool | int | tuple[str, ...]]] = []
    if intent.upstream_dns is not None and state.upstream_dns != intent.upstream_dns:
        drifted.append(("dns.upstreams", intent.upstream_dns))
    if intent.listening_mode is not None and state.listening_mode != intent.listening_mode:
        drifted.append(("dns.listeningMode", intent.listening_mode))
    if state.blocking_enabled != intent.blocking_enabled:
        drifted.append(("dns.blocking.active", intent.blocking_enabled))
    if state.dnssec_enabled != intent.dnssec_enabled:
        drifted.append(("dns.dnssec", intent.dnssec_enabled))
    # Unknown drifts to the correction, same as the NTP server's
    # tri-state: the read-back after the PATCH adjudicates.
    if state.ntp_client_active is not False:
        drifted.append(("ntp.sync.active", NTP_CLIENT_ACTIVE))
    if state.misc_nice != MISC_NICE:
        drifted.append(("misc.nice", MISC_NICE))
    if intent.local_domain is not None and state.local_domain != intent.local_domain:
        drifted.append((LOCAL_DOMAIN_KEY, intent.local_domain))
    if intent.local_dns_records is not None and state.dns_hosts != intent.local_dns_records:
        drifted.append((DNS_HOSTS_KEY, intent.local_dns_records))
    if (
        intent.conditional_forwarding is not None
        and state.rev_servers != intent.conditional_forwarding
    ):
        drifted.append((REV_SERVERS_KEY, intent.conditional_forwarding))
    if intent.dhcp_reservations is not None and state.dhcp_hosts != intent.dhcp_reservations:
        drifted.append((DHCP_HOSTS_KEY, intent.dhcp_reservations))
    if intent.local_cnames is not None and state.cname_records != intent.local_cnames:
        drifted.append((CNAME_RECORDS_KEY, intent.local_cnames))
    return tuple(drifted)


def _needs_password(password: AdminPasswordState) -> bool:
    """Decide whether `pihole setpassword` has to run.

    See ADR-0007 §4.3.
    """
    match password:
        case PasswordUnset() | PasswordRejected():
            return True
        case PasswordAccepted() | PasswordUnverified():
            return False
        case _ as unreachable:
            assert_never(unreachable)


def _pool_config(pool: DhcpPool) -> tuple[tuple[str, str], ...]:
    """Return the four ``(key, value)`` pairs for the pool PATCH.

    See snap-constraints §4.4.
    """
    return (
        ("dhcp.start", pool.start),
        ("dhcp.end", pool.end),
        ("dhcp.router", pool.router),
        ("dhcp.netmask", pool.netmask),
    )


def _dhcp_steps(
    state: SnapPresent, intent: PiholeIntent
) -> tuple[SetFTLConfig | WaitForDhcpBind, ...]:
    """The ordered DHCP corrections, or empty when a gate fires.

    Pool PATCH before active PATCH. See snap-constraints §4.4 and
    ADR-0006 §2.9.
    """
    if dhcp_unservable(state, intent):
        return ()
    if dhcp_port_blocked(state, intent):
        return ()

    if not intent.dhcp_enabled:
        if state.dhcp_active is not False:
            return (
                SetFTLConfig(
                    config=(("dhcp.active", False),),
                    password=intent.admin_password,
                ),
            )
        return ()

    # Enabled: pool must be present (config validation guarantees it).
    assert intent.dhcp_pool is not None
    steps: list[SetFTLConfig | WaitForDhcpBind] = []
    if state.dhcp_pool != intent.dhcp_pool:
        steps.append(
            SetFTLConfig(
                config=_pool_config(intent.dhcp_pool),
                password=intent.admin_password,
            )
        )
    if state.dhcp_active is not True:
        steps.append(
            SetFTLConfig(
                config=(("dhcp.active", True),),
                password=intent.admin_password,
            )
        )
        # The active PATCH makes FTL bind 67; the wait closes the
        # window before a status collection can sample 67 free. See
        # ADR-0006 §2.9.
        steps.append(WaitForDhcpBind())
    return tuple(steps)


def _tls_steps(state: SnapPresent, intent: PiholeIntent) -> tuple[PiholeOutcome, ...]:
    """The ordered TLS corrections, or empty when converged.

    File before PATCH (the PATCH auto-restarts FTL and must pick up
    the new file). Content-only drift (renewal: file changed, path
    unchanged) emits an explicit ``RestartFTL`` — there is no hot
    reload (snap-constraints §5.3). See ADR-0011 §4.4.
    """
    match intent.tls:
        case TLSOff():
            return _tls_revert(state, intent.admin_password)
        case TLSPending():
            return ()
        case TLSReady(pem=pem):
            return _tls_apply(state, pem, intent.admin_password)
        case _ as unreachable:
            assert_never(unreachable)


def _tls_revert(state: SnapPresent, password: str) -> tuple[PiholeOutcome, ...]:
    """Revert to the FTL default when the TLS relation is gone."""
    outcomes: list[PiholeOutcome] = []
    if state.tls_cert_path == TLS_CHARM_PEM_SANDBOX:
        outcomes.append(
            SetFTLConfig(
                config=((TLS_CERT_KEY, FTL_DEFAULT_TLS_CERT),),
                password=password,
            )
        )
    if state.tls_charm_pem_digest is not None:
        outcomes.append(RemoveTLSCertificate())
    return tuple(outcomes)


def _tls_apply(state: SnapPresent, pem: str, password: str) -> tuple[PiholeOutcome, ...]:
    """Apply the TLS certificate, or verify it is already served."""
    outcomes: list[PiholeOutcome] = []
    desired_digest = pem_digest(pem)
    path_drifted = state.tls_cert_path != TLS_CHARM_PEM_SANDBOX
    content_drifted = state.tls_charm_pem_digest != desired_digest

    if not path_drifted and not content_drifted:
        return ()

    # File before PATCH: the PATCH auto-restarts FTL and must pick up
    # the new file. See ADR-0011 §4.4.
    if content_drifted:
        outcomes.append(WriteTLSCertificate(pem=pem))

    if path_drifted:
        outcomes.append(
            SetFTLConfig(
                config=((TLS_CERT_KEY, TLS_CHARM_PEM_SANDBOX),),
                password=password,
            )
        )
        # The PATCH auto-restarts FTL; verify afterwards.
        outcomes.append(VerifyServedTLS())
    if not path_drifted and content_drifted:
        # Content-only drift: no config change, so no automatic restart.
        # Explicit restart needed — there is no hot reload (§5.3).
        outcomes.append(
            RestartFTL(reason="the TLS certificate changed; FTL needs a restart to serve it")
        )
        outcomes.append(VerifyServedTLS())

    return tuple(outcomes)


def dhcp_unservable(state: SnapPresent, intent: PiholeIntent) -> bool:
    """Whether the DHCP pool cannot be served on this machine.

    See snap-constraints §4.4.
    """
    if not intent.dhcp_enabled or intent.dhcp_pool is None:
        return False
    if state.machine_ipv4_addresses is None:
        return True
    return not any(in_pool_subnet(addr, intent.dhcp_pool) for addr in state.machine_ipv4_addresses)


def dhcp_unservable_reason(state: SnapPresent, intent: PiholeIntent) -> str:
    """Name why the DHCP pool cannot be served."""
    assert intent.dhcp_pool is not None
    pool = intent.dhcp_pool
    if state.machine_ipv4_addresses is None:
        return (
            f"DHCP pool {pool.start}-{pool.end}/{pool.netmask} cannot be served: "
            "the machine's IPv4 addresses could not be read; "
            "check the unit's network tooling"
        )
    return (
        f"DHCP pool {pool.start}-{pool.end}/{pool.netmask} cannot be served: "
        "no machine IPv4 address falls inside the pool's subnet; "
        "the serving interface needs an address in the pool's subnet "
        "(see snap-constraints §4.4)"
    )


def dhcp_port_blocked(state: SnapPresent, intent: PiholeIntent) -> bool:
    """Whether DHCP is enabled but FTL is not demonstrably serving 67.

    Evidence-based, not inferred from the config key alone (rule 6).
    See snap-constraints §4.4.
    """
    if not intent.dhcp_enabled or intent.dhcp_pool is None:
        return False
    if state.port67_free:
        # Port free: only a problem when FTL is up with DHCP
        # active but never bound it.
        return state.ftl_active and state.dhcp_active is True
    # Port taken: a problem unless FTL itself holds it.
    return not (state.ftl_active and state.dhcp_active is True)


def dhcp_port_blocked_reason(state: SnapPresent) -> str:
    """Name why DHCP is not being served, for a Blocked message."""
    if state.port67_free:
        return (
            "DHCP is enabled but FTL is not holding 67/udp; check "
            "`snap logs pihole` for why the DHCP server did not start"
        )
    return (
        "DHCP cannot be served: 67/udp is already in use, and FTL "
        "crash-loops when it cannot bind the port (snap-constraints "
        "§4.4); stop the other service so FTL can bind the port"
    )


def in_pool_subnet(address: str, pool: DhcpPool) -> bool:
    """Whether an IPv4 address falls inside the pool's subnet."""
    try:
        network = ipaddress.IPv4Network(f"{pool.start}/{pool.netmask}", strict=False)
        return ipaddress.IPv4Address(address) in network
    except ValueError:
        return False


def open_ports(intent: PiholeIntent) -> tuple[tuple[PortProtocol, int], ...]:
    """The ports this intent serves.

    DNS and web always; NTP and DHCP when enabled. See ADR-0006 §2.8.
    """
    ports = DNS_PORTS + WEB_PORTS
    if intent.ntp_server_enabled:
        ports += NTP_PORTS
    if intent.dhcp_enabled:
        ports += DHCP_PORTS
    return ports


# -- Status decisions. ------------------------------------------------


def unmanaged_local_domain_message(
    state: SnapPresent,
    intent: PiholeIntent,
) -> str | None:
    """Name a non-default local domain the charm is not managing.

    None when the intent manages the domain, the observed value is
    unknown, or it already equals FTL's default. See ADR-0005 §2.3.
    """
    if intent.local_domain is not None:
        return None
    if state.local_domain is None or state.local_domain == FTL_DEFAULT_LOCAL_DOMAIN:
        return None
    if state.local_domain == "":
        return (
            "local DNS domain is disabled on the unit but not managed "
            "(local-domain is empty); this option cannot disable a domain, and "
            "local-domain=lan restores FTL's default"
        )
    return (
        f'local DNS domain "{state.local_domain}" is set on the unit but not managed '
        "(local-domain is empty); set local-domain to manage this key, or "
        "local-domain=lan to restore FTL's default"
    )


def unmanaged_local_dns_records_message(
    state: SnapPresent,
    intent: PiholeIntent,
) -> str | None:
    """Name local DNS records the charm is not managing.

    None when the intent manages the key, or the unit holds no record
    or cannot answer. See ADR-0005 §2.3.
    """
    if intent.local_dns_records is not None:
        return None
    if not state.dns_hosts:
        return None
    return (
        "local DNS records are set on the unit but not managed "
        "(local-dns-records is empty); setting local-dns-records replaces all "
        "records on the unit; include any records you want to keep, or set "
        "local-dns-records=[] to remove them"
    )


def unmanaged_conditional_forwarding_message(
    state: SnapPresent,
    intent: PiholeIntent,
) -> str | None:
    """Name conditional forwarding entries the charm is not managing.

    None when the intent manages the key, or the unit holds no entry
    or cannot answer. See ADR-0005 §2.3.
    """
    if intent.conditional_forwarding is not None:
        return None
    if not state.rev_servers:
        return None
    return (
        "conditional forwarding entries are set on the unit but not managed "
        "(conditional-forwarding is empty); setting conditional-forwarding "
        "replaces them all, so include any you want to keep, or set "
        "conditional-forwarding=[] to remove them"
    )


def unmanaged_dhcp_reservations_message(
    state: SnapPresent,
    intent: PiholeIntent,
) -> str | None:
    """Name DHCP reservations the charm is not managing.

    None when the intent manages the key, or the unit holds no
    reservation or cannot answer. See ADR-0005 §2.3.
    """
    if intent.dhcp_reservations is not None:
        return None
    if not state.dhcp_hosts:
        return None
    return (
        "DHCP reservations are set on the unit but not managed "
        "(dhcp-reservations is empty); setting dhcp-reservations replaces them all, "
        "so include any you want to keep, or set dhcp-reservations=[] to remove them"
    )


def unmanaged_local_cnames_message(
    state: SnapPresent,
    intent: PiholeIntent,
) -> str | None:
    """Name local CNAME records the charm is not managing.

    None when the intent manages the key, or the unit holds no alias
    or cannot answer. See ADR-0005 §2.3.
    """
    if intent.local_cnames is not None:
        return None
    if not state.cname_records:
        return None
    return (
        "local CNAME records are set on the unit but not managed "
        "(local-cnames is empty); setting local-cnames replaces them all, "
        "so include any you want to keep, or set local-cnames=[] to remove them"
    )


def unmanaged_status_notes(state: SnapPresent, intent: PiholeIntent) -> str | None:
    """Compose all unmanaged status notes."""
    notes = [
        note
        for note in (
            unmanaged_local_domain_message(state, intent),
            unmanaged_local_dns_records_message(state, intent),
            unmanaged_conditional_forwarding_message(state, intent),
            unmanaged_dhcp_reservations_message(state, intent),
            unmanaged_local_cnames_message(state, intent),
        )
        if note is not None
    ]
    return "; ".join(notes) if notes else None


def status_without_intent(failure: Blocked | None) -> Report:
    """Decide the status when nothing can be declared yet.

    The pushed failure is the only truth available. See ADR-0005 §2.4.
    """
    if failure is not None:
        return Report(statuses=(failure,))
    return Report(statuses=(Maintenance("generating the admin password"),))


def status_plan(
    state: PiholeState,
    intent: PiholeIntent,
    failure: Blocked | None,
    *,
    config_write_applied: bool = False,
) -> StatusReport:
    """Decide which statuses to report, in the order they are added.

    A config write in this hook returns `Report`, deferring snap-check
    so its webserver probe cannot race an in-place restart. Pull gates
    come before the pushed failure, and a failure stops the plan. See
    ADR-0004 §5.7, ADR-0005 §2.4 and ADR-0006 §2.9.
    """
    statuses: list[UnitStatus] = []
    match state:
        case SnapPresent():
            if dhcp_unservable(state, intent):
                statuses.append(Blocked(dhcp_unservable_reason(state, intent)))
            if dhcp_port_blocked(state, intent):
                statuses.append(Blocked(dhcp_port_blocked_reason(state)))
            match intent.tls:
                case TLSPending(provider_error=str() as error) if error:
                    statuses.append(Blocked(error))
                case TLSPending():
                    statuses.append(
                        Maintenance("waiting for a TLS certificate from the certificates provider")
                    )
                case TLSOff() | TLSReady():
                    pass
                case _ as unreachable:
                    assert_never(unreachable)
        case SnapAbsent():
            pass
        case _ as unreachable:
            assert_never(unreachable)

    if failure is not None:
        statuses.append(failure)
        return Report(statuses=tuple(statuses))

    machine = _machine_status(state)
    if isinstance(state, SnapPresent) and isinstance(machine, Active) and not machine.message:
        note = unmanaged_status_notes(state, intent)
        if note is not None:
            machine = Active(message=note)
    statuses.append(machine)
    if isinstance(machine, Maintenance) or config_write_applied:
        return Report(statuses=tuple(statuses))
    return ReportThenDiagnose(statuses=tuple(statuses))


def snap_check_status(result: SnapCheckResult) -> Blocked | None:
    """Map a snap-check result onto a Blocked status, or None.

    See snap-constraints §7.3.
    """
    match result:
        case SnapCheckOk():
            return None
        case SnapCheckConfigError(output=output):
            # The first line is always a banner; failures live in
            # [FAIL] lines further down.
            fails = [ln for ln in output.splitlines() if "[FAIL]" in ln]
            detail = " | ".join(fails) if fails else "snap-check exit 1"
            return Blocked(f"{detail}; run the snap-check action for the full output")
        case SnapCheckRuntimeError(output=output):
            return Blocked(
                f"port conflict detected by snap-check: {output}; run the free-port-53 action"
            )
        case _ as unreachable:
            assert_never(unreachable)


def password_problem(password: AdminPasswordState) -> str | None:
    """Name what is wrong with the admin password, if anything."""
    match password:
        case PasswordUnset():
            return (
                "no admin password is set, so the Pi-hole config API accepts "
                "unauthenticated writes from the network; run the "
                "rotate-admin-password action"
            )
        case PasswordRejected():
            return (
                "Pi-hole rejects the password this charm holds; run the "
                "rotate-admin-password action"
            )
        case PasswordAccepted() | PasswordUnverified():
            return None
        case _ as unreachable:
            assert_never(unreachable)


def _machine_status(state: PiholeState) -> UnitStatus:
    """Map the machine's state onto one status."""
    match state:
        case SnapAbsent():
            return Maintenance(f"installing the {SNAP_NAME} snap")
        case SnapPresent():
            return _installed_status(state)
        case _ as unreachable:
            assert_never(unreachable)


def _installed_status(state: SnapPresent) -> UnitStatus:
    """Map an installed machine's facts onto one status.

    `Blocked` is reserved for what a human can act on. See ADR-0005
    §2.8.
    """
    problem = password_problem(state.admin_password)
    if problem is not None and state.ftl_active:
        return Blocked(problem)
    if not (state.ftl_enabled and state.ftl_active):
        return Maintenance("starting the Pi-hole FTL daemon")
    if not state.api_ready:
        return Blocked(
            "FTL is running but its HTTP API on port 80 is not answering; "
            "check the webserver lines in FTL.log on the machine"
        )
    return Active()
