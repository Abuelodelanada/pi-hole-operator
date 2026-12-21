"""Tests for the functional core.

There is not a single mock in this file, and that is the point: every
decision the charm makes is a pure function of frozen data, so testing
it is construction and `==`. The ordering assertions in particular are
assertions on a returned tuple rather than on mock call order — which
is precisely why the ordering lives in data.
"""

import dataclasses
from collections.abc import Sequence

import pytest

from pihole_config import PiholeConfig
from pihole_state import (
    API_READY_TIMEOUT,
    CNAME_RECORDS_KEY,
    DHCP_HOSTS_KEY,
    EXPORTER_SNAP_REVISIONS,
    FTL_DEFAULT_TLS_CERT,
    LOCAL_DOMAIN_KEY,
    REV_SERVERS_KEY,
    SNAP_NAME,
    SNAP_REVISIONS,
    TLS_CERT_KEY,
    TLS_CHARM_PEM_SANDBOX,
    UNCONDITIONAL_PLUGS,
    Active,
    AdminPasswordState,
    APIFacts,
    AwaitAPI,
    AwaitExporterMetrics,
    Blocked,
    ConnectPlugs,
    DhcpPool,
    ExporterAbsent,
    ExporterPresent,
    HoldSnapRefresh,
    InstallExporterSnap,
    InstallSnap,
    Maintenance,
    Noop,
    PasswordAccepted,
    PasswordRejected,
    PasswordUnset,
    PasswordUnverified,
    PiholeIntent,
    PiholeOutcome,
    ReleasePort53,
    RemoveExporterDropIn,
    RemoveExporterSnap,
    RemoveGravityTimer,
    RemoveTLSCertificate,
    Report,
    ReportThenDiagnose,
    RestartExporter,
    RestartFTL,
    ServiceStatus,
    SetAdminPassword,
    SetFTLConfig,
    SetNtpServer,
    SnapAbsent,
    SnapCheckConfigError,
    SnapCheckOk,
    SnapCheckRuntimeError,
    SnapPresent,
    StartExporter,
    StartFTL,
    TLSOff,
    TLSPending,
    TLSReady,
    VerifyServedTLS,
    WaitForDhcpBind,
    WriteExporterDropIn,
    WriteGravityTimer,
    WriteTLSCertificate,
    assemble_tls_pem,
    compute,
    dhcp_port_blocked,
    dhcp_port_blocked_reason,
    dhcp_unservable,
    dhcp_unservable_reason,
    expected_exporter_drop_in,
    exporter_revision_for,
    fetch,
    fetch_settled,
    in_pool_subnet,
    open_ports,
    password_problem,
    pem_digest,
    plugs_for,
    revision_for,
    snap_check_status,
    status_plan,
    status_without_intent,
)

PASSWORD = "a-generated-password"
INTENT = PiholeIntent(admin_password=PASSWORD)


def converged(**overrides: object) -> SnapPresent:
    """A machine that already matches intent, with fields overridden."""
    state = SnapPresent(
        revision=SNAP_REVISIONS["amd64"],
        pinned_revision=SNAP_REVISIONS["amd64"],
        refresh_held=True,
        version="6.4.3",
        ftl_enabled=True,
        ftl_active=True,
        admin_password=PasswordAccepted(),
        api_ready=True,
        port53_released=True,
        port67_free=True,
        ntp_server_active=False,
        ntp_client_active=False,
        misc_nice=-999,
        upstream_dns=None,
        listening_mode=None,
        blocking_enabled=True,
        dnssec_enabled=False,
        connected_plugs=frozenset(UNCONDITIONAL_PLUGS),
        gravity_schedule=None,
        dhcp_active=False,
        dhcp_pool=None,
        machine_ipv4_addresses=frozenset(),
        tls_cert_path=None,
        tls_charm_pem_digest=None,
        local_domain=None,
        dns_hosts=None,
        rev_servers=None,
        dhcp_hosts=None,
        cname_records=None,
    )
    return dataclasses.replace(state, **overrides)


@dataclasses.dataclass
class FactsStub:
    """A stand-in for `pihole.Pihole` that counts its reads.

    Not a mock: `fetch` is the boundary between the pure core and the
    machine, so something has to play the machine. It returns plain
    values and records nothing but call counts.
    """

    revision: str | None = SNAP_REVISIONS["amd64"]
    pinned: str | None = SNAP_REVISIONS["amd64"]
    held: bool = True
    version: str | None = "6.4.3"
    service: ServiceStatus = dataclasses.field(
        default_factory=lambda: ServiceStatus(enabled=True, active=True)
    )
    password: AdminPasswordState = dataclasses.field(default_factory=PasswordAccepted)
    ready: bool = True
    settled_ready: bool | None = None
    port53_free: bool = True
    port67_free_value: bool = True
    ntp: bool | None = False
    ntp_client: bool | None = False
    misc_nice_value: int | None = -999
    upstreams: tuple[str, ...] | None = None
    mode: str | None = None
    blocking: bool | None = True
    dnssec: bool | None = False
    plugs: frozenset[str] = dataclasses.field(
        default_factory=lambda: frozenset(UNCONDITIONAL_PLUGS)
    )
    schedule: str | None = None
    dhcp_active_value: bool | None = False
    pool: DhcpPool | None = None
    machine_addrs: frozenset[str] | None = frozenset()
    tls_path: str | None = None
    tls_digest: str | None = None
    local_domain_value: str | None = None
    dns_hosts_value: tuple[str, ...] | None = None
    rev_servers_value: tuple[str, ...] | None = None
    dhcp_hosts_value: tuple[str, ...] | None = None
    cname_records_value: tuple[str, ...] | None = None
    exporter_rev: str | None = None
    exporter_pinned: str | None = None
    exporter_active_value: bool = False
    exporter_metrics: bool = False
    exporter_drop_in_ok: bool = True
    reads: list[str] = dataclasses.field(default_factory=list[str])
    passwords_offered: list[str] = dataclasses.field(default_factory=list[str])

    def installed_revision(self) -> str | None:
        """Report the installed revision."""
        self.reads.append("installed_revision")
        return self.revision

    def pinned_revision(self) -> str | None:
        """Report the revision pinned for this machine."""
        self.reads.append("pinned_revision")
        return self.pinned

    def refresh_held(self) -> bool:
        """Report whether the snap is held."""
        self.reads.append("refresh_held")
        return self.held

    def workload_version(self) -> str | None:
        """Report the Pi-hole version."""
        self.reads.append("workload_version")
        return self.version

    def ftl_status(self) -> ServiceStatus:
        """Report what snapd knows about the daemon."""
        self.reads.append("ftl_status")
        return self.service

    def api_facts(self, password: str) -> APIFacts:
        """Classify the offered password and probe readiness at once."""
        self.reads.append("api_facts")
        self.passwords_offered.append(password)
        return APIFacts(admin_password=self.password, api_ready=self.ready)

    def settled_api_facts(self, password: str) -> APIFacts:
        """Classify the password and probe settled readiness."""
        self.reads.append("settled_api_facts")
        self.passwords_offered.append(password)
        ready = self.ready if self.settled_ready is None else self.settled_ready
        return APIFacts(admin_password=self.password, api_ready=ready)

    def port53_released(self) -> bool:
        """Report whether port 53 has been freed."""
        self.reads.append("port53_released")
        return self.port53_free

    def port67_free(self) -> bool:
        """Report whether 67/udp is free."""
        self.reads.append("port67_free")
        return self.port67_free_value

    def ntp_server_active(self) -> bool | None:
        """Report whether FTL's NTP server is enabled."""
        self.reads.append("ntp_server_active")
        return self.ntp

    def ntp_client_active(self) -> bool | None:
        """Report whether FTL's NTP client is enabled."""
        self.reads.append("ntp_client_active")
        return self.ntp_client

    def misc_nice(self) -> int | None:
        """Report misc.nice as pihole.toml holds it."""
        self.reads.append("misc_nice")
        return self.misc_nice_value

    def upstream_dns(self) -> tuple[str, ...] | None:
        """Report the upstream DNS servers."""
        self.reads.append("upstream_dns")
        return self.upstreams

    def listening_mode(self) -> str | None:
        """Report the listening mode."""
        self.reads.append("listening_mode")
        return self.mode

    def blocking_enabled(self) -> bool | None:
        """Report whether blocking is enabled."""
        self.reads.append("blocking_enabled")
        return self.blocking

    def dnssec_enabled(self) -> bool | None:
        """Report whether DNSSEC is enabled."""
        self.reads.append("dnssec_enabled")
        return self.dnssec

    def connected_plugs(self) -> frozenset[str]:
        """Report the set of connected snap plugs."""
        self.reads.append("connected_plugs")
        return self.plugs

    def gravity_schedule(self) -> str | None:
        """Report our drop-in schedule, or None if absent."""
        self.reads.append("gravity_schedule")
        return self.schedule

    def dhcp_active(self) -> bool | None:
        """Report whether dhcp.active is true."""
        self.reads.append("dhcp_active")
        return self.dhcp_active_value

    def dhcp_pool(self) -> DhcpPool | None:
        """Report the DHCP pool."""
        self.reads.append("dhcp_pool")
        return self.pool

    def machine_ipv4_addresses(self) -> frozenset[str] | None:
        """Report machine's IPv4 addresses, or None if unreadable."""
        self.reads.append("machine_ipv4_addresses")
        return self.machine_addrs

    def tls_cert_path(self) -> str | None:
        """Report the configured webserver.tls.cert value."""
        self.reads.append("tls_cert_path")
        return self.tls_path

    def tls_charm_pem_digest(self) -> str | None:
        """Report the SHA-256 digest of the charm PEM file."""
        self.reads.append("tls_charm_pem_digest")
        return self.tls_digest

    def local_domain(self) -> str | None:
        """Report the configured dns.domain.name value."""
        self.reads.append("local_domain")
        return self.local_domain_value

    def dns_hosts(self) -> tuple[str, ...] | None:
        """Report the configured dns.hosts sequence."""
        self.reads.append("dns_hosts")
        return self.dns_hosts_value

    def rev_servers(self) -> tuple[str, ...] | None:
        """Report the configured dns.revServers sequence."""
        self.reads.append("rev_servers")
        return self.rev_servers_value

    def dhcp_hosts(self) -> tuple[str, ...] | None:
        """Report the configured dhcp.hosts sequence."""
        self.reads.append("dhcp_hosts")
        return self.dhcp_hosts_value

    def cname_records(self) -> tuple[str, ...] | None:
        """Report the configured dns.cnameRecords sequence."""
        self.reads.append("cname_records")
        return self.cname_records_value

    def exporter_revision(self) -> str | None:
        """Report the installed exporter revision."""
        self.reads.append("exporter_revision")
        return self.exporter_rev

    def exporter_pinned_revision(self) -> str | None:
        """Report the pinned exporter revision."""
        self.reads.append("exporter_pinned_revision")
        return self.exporter_pinned

    def exporter_active(self) -> bool:
        """Report whether the exporter daemon is running."""
        self.reads.append("exporter_active")
        return self.exporter_active_value

    def exporter_metrics_ready(self) -> bool:
        """Report whether /metrics answers."""
        self.reads.append("exporter_metrics_ready")
        return self.exporter_metrics

    def exporter_drop_in_matches(self, expected: str) -> bool:
        """Report whether the on-disk drop-in matches."""
        self.reads.append("exporter_drop_in_matches")
        return self.exporter_drop_in_ok


def test_absent_snap_yields_the_whole_ordered_install_sequence():
    # GIVEN a machine with nothing installed
    # WHEN the plan is computed
    outcomes = compute(SnapAbsent(), INTENT)

    # THEN it is exactly the sequence the workload demands, in order.
    # The literal port value is spelled out here on purpose: it is the
    # workaround for a workload defect, and a test that read the
    # constant would not notice it changing.
    assert outcomes == (
        InstallSnap(),
        HoldSnapRefresh(),
        ReleasePort53(),
        ConnectPlugs(plugs=UNCONDITIONAL_PLUGS),
        SetNtpServer(active=False),
        SetAdminPassword(PASSWORD),
        StartFTL(),
        AwaitAPI(),
        SetFTLConfig(
            password=PASSWORD,
            config=(
                ("dns.blocking.active", True),
                ("dns.dnssec", False),
                ("misc.nice", -999),
                ("ntp.sync.active", False),
            ),
        ),
    )


def test_the_bootstrap_order_is_the_correctness_condition():
    # GIVEN a machine with nothing installed
    kinds = [type(outcome) for outcome in compute(SnapAbsent(), INTENT)]

    # WHEN the relative order of the steps is inspected
    # THEN the snap is fetched before the host's resolver is displaced.
    # If the store fails after its retries the drop-in was never
    # written, so error state leaves the machine's DNS intact — and a
    # unit in error needs `--force` to remove, which skips the handler
    # that would have put the resolver back. See ADR-0005 section 2.9.
    assert kinds.index(InstallSnap) < kinds.index(ReleasePort53)

    # AND port 53 is still freed before anything starts, which is the
    # workload's actual constraint: the launcher no longer pre-checks
    # the port and crash-loops on EADDRINUSE. Installing does not start
    # it, because the snap ships install-mode: disable.
    assert kinds.index(ReleasePort53) < kinds.index(StartFTL)

    # AND the NTP server is closed before the first start, so 123/udp
    # is never served, not even briefly
    assert kinds.index(SetNtpServer) < kinds.index(StartFTL)

    # AND the admin password is applied before the daemon serves, so
    # there is no window in which the config API is open to the network
    assert kinds.index(SetAdminPassword) < kinds.index(StartFTL)

    # AND readiness is gated after the start, not before it
    assert kinds.index(StartFTL) < kinds.index(AwaitAPI)

    # AND config lands last, because the API only exists after the gate
    assert kinds.index(AwaitAPI) < kinds.index(SetFTLConfig)


def test_converged_machine_yields_only_noop():
    # GIVEN a machine that already matches intent
    # WHEN the plan is computed
    outcomes = compute(converged(), INTENT)

    # THEN nothing happens: the literal "safe to run twice" proof
    assert outcomes == (Noop(),)


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"port53_released": False}, ReleasePort53()),
        ({"revision": "1348"}, InstallSnap()),
        ({"refresh_held": False}, HoldSnapRefresh()),
        ({"admin_password": PasswordUnset()}, SetAdminPassword(PASSWORD)),
        ({"admin_password": PasswordRejected()}, SetAdminPassword(PASSWORD)),
        ({"ftl_active": False}, StartFTL()),
        ({"ftl_enabled": False}, StartFTL()),
        ({"api_ready": False}, AwaitAPI()),
    ],
)
def test_one_drifted_fact_yields_exactly_one_outcome(
    overrides: dict[str, object],
    expected: PiholeOutcome,
):
    # GIVEN an otherwise converged machine with one fact drifted
    state = converged(**overrides)

    # WHEN the plan is computed
    outcomes = compute(state, INTENT)

    # THEN only the step that fact needs is planned
    assert outcomes == (expected,)


def test_closing_the_ntp_server_brings_its_own_readiness_gate():
    # GIVEN a machine that is converged apart from the NTP server it
    # serves, and whose API is answering right now
    state = converged(ntp_server_active=True, api_ready=True)

    # WHEN the plan is computed
    outcomes = compute(state, INTENT)

    # THEN the plan does not end by bouncing the daemon with nothing
    # waiting for it. The configure hook restarts FTL whenever a value
    # actually changes, so `api_ready` being true at fetch time says
    # nothing about the state this plan leaves behind.
    assert outcomes == (SetNtpServer(active=False), AwaitAPI())


def test_an_unknown_ntp_state_is_treated_as_open():
    # GIVEN a machine whose pihole.toml could not answer — the fact is
    # None rather than True or False
    state = converged(ntp_server_active=None, api_ready=True)

    # WHEN the plan is computed
    outcomes = compute(state, INTENT)

    # THEN the correction is planned anyway. Treating unknown as open
    # costs one idempotent `snap set` whose own read-back has the final
    # word; treating it as closed would leave 123/udp bound on a
    # machine this charm could have fixed.
    assert outcomes == (SetNtpServer(active=False), AwaitAPI())


def test_an_unverifiable_password_is_left_alone():
    # GIVEN a machine whose pwhash is set but whose API cannot be asked
    # — the normal state between setting the password and starting FTL
    state = converged(admin_password=PasswordUnverified(), ftl_active=False, api_ready=False)

    # WHEN the plan is computed
    outcomes = compute(state, INTENT)

    # THEN the password is not rewritten: nothing is exposed while a
    # hash is set, and rewriting it every reconcile would be churn
    assert outcomes == (StartFTL(), AwaitAPI())


def test_an_empty_pwhash_is_always_reapplied():
    # GIVEN a running daemon whose config API is open to the network
    state = converged(admin_password=PasswordUnset())

    # WHEN the plan is computed
    outcomes = compute(state, INTENT)

    # THEN the password is applied, because while pwhash is empty the
    # /api/auth oracle cannot tell a correct password from no password
    assert outcomes == (SetAdminPassword(PASSWORD),)


def test_a_wholly_drifted_machine_keeps_the_bootstrap_order():
    # GIVEN an installed machine on which nothing else was ever done
    state = converged(
        port53_released=False,
        admin_password=PasswordUnset(),
        ftl_enabled=False,
        ftl_active=False,
        api_ready=False,
        ntp_server_active=True,
    )

    # WHEN the plan is computed
    outcomes = compute(state, INTENT)

    # THEN it is the install sequence without the install, plus the
    # FTL config that always follows the API gate
    kinds = [type(outcome) for outcome in outcomes]
    assert ReleasePort53 in kinds
    assert SetNtpServer in kinds
    assert SetAdminPassword in kinds
    assert StartFTL in kinds
    assert AwaitAPI in kinds
    # The port correction precedes the NTP correction, exactly as in
    # `_bootstrap` — the parity this test exists to enforce
    assert kinds.index(SetAdminPassword) < kinds.index(StartFTL)
    assert kinds.index(StartFTL) < kinds.index(AwaitAPI)


def test_awaiting_the_api_carries_a_bounded_timeout():
    # GIVEN the default readiness gate
    # WHEN it is constructed without arguments
    # THEN it still cannot wait forever
    assert AwaitAPI().timeout == API_READY_TIMEOUT
    assert AwaitAPI().timeout > 0


def test_the_password_never_appears_in_a_repr():
    # GIVEN the three places the plaintext password is carried
    intent = PiholeIntent(admin_password="hunter2")
    outcome = SetAdminPassword("hunter2")
    config = SetFTLConfig(config=(("dns.dnssec", True),), password="hunter2")

    # WHEN any of them is rendered, as logging an outcome does
    # THEN the password is not in the output
    assert "hunter2" not in repr(intent)
    assert "hunter2" not in repr(outcome)
    assert "hunter2" not in repr(config)


def test_fetch_reports_an_uninstalled_machine_without_reading_further():
    # GIVEN a machine with no snap
    facts = FactsStub(revision=None)

    # WHEN the world is read
    state = fetch(facts, PASSWORD)

    # THEN the state is the absent case, and nothing else was probed:
    # there is no daemon to ask about
    assert state == SnapAbsent()
    assert facts.reads == ["installed_revision"]


def test_fetch_reads_every_fact_exactly_once():
    # GIVEN an installed machine
    facts = FactsStub()

    # WHEN the world is read
    state = fetch(facts, PASSWORD)

    # THEN the snapshot holds what the machine said
    assert state == converged()

    # AND each fact was read once: fetch is the single read path, and a
    # second read of the same fact would mean two sources of truth
    # exporter_revision is always read; the other exporter facts are
    # only called when the exporter is installed (revision is not
    # None). The default FactsStub has no exporter installed.
    assert sorted(facts.reads) == [
        "api_facts",
        "blocking_enabled",
        "cname_records",
        "connected_plugs",
        "dhcp_active",
        "dhcp_hosts",
        "dhcp_pool",
        "dns_hosts",
        "dnssec_enabled",
        "exporter_revision",
        "ftl_status",
        "gravity_schedule",
        "installed_revision",
        "listening_mode",
        "local_domain",
        "machine_ipv4_addresses",
        "misc_nice",
        "ntp_client_active",
        "ntp_server_active",
        "pinned_revision",
        "port53_released",
        "port67_free",
        "refresh_held",
        "rev_servers",
        "tls_cert_path",
        "tls_charm_pem_digest",
        "upstream_dns",
        "workload_version",
    ]


def test_fetch_offers_the_candidate_password_to_the_oracle():
    # GIVEN an installed machine
    facts = FactsStub()

    # WHEN the world is read with a candidate password
    fetch(facts, PASSWORD)

    # THEN that candidate is what the oracle was asked about — the
    # salted hash cannot be compared, so the answer is only ever
    # "does FTL accept *this* one", never a free-standing fact
    assert facts.passwords_offered == [PASSWORD]


def test_fetch_reads_both_api_facts_in_one_go():
    # GIVEN a machine whose API says the password is right and whose
    # readiness endpoint says it is not serving yet
    facts = FactsStub(password=PasswordAccepted(), ready=False)

    # WHEN the world is read
    state = fetch(facts, PASSWORD)

    # THEN both facts landed, from a single read. FTL allows 16
    # concurrent API sessions, so asking twice per fetch — twice per
    # hook — spends slots the readiness poll needs.
    assert state == converged(admin_password=PasswordAccepted(), api_ready=False)
    assert facts.reads.count("api_facts") == 1


def test_fetch_never_takes_the_settled_read_even_when_ftl_is_active():
    # GIVEN FTL active with different answers from the two reads
    facts = FactsStub(ready=False, settled_ready=True)

    # WHEN the reconciler reads the world
    state = fetch(facts, PASSWORD)

    # THEN the single-shot answer is kept, without waiting for a restart
    assert state == converged(api_ready=False)
    assert "api_facts" in facts.reads
    assert "settled_api_facts" not in facts.reads


def test_fetch_settled_uses_settled_read_when_ftl_is_active():
    # GIVEN FTL active and different answers from the two reads
    facts = FactsStub(ready=False, settled_ready=True)

    # WHEN status collection reads the world
    state = fetch_settled(facts, PASSWORD)

    # THEN the settled read wins
    assert state == converged(api_ready=True)
    assert "settled_api_facts" in facts.reads
    assert "api_facts" not in facts.reads


def test_fetch_settled_uses_single_shot_read_when_ftl_is_inactive():
    # GIVEN FTL inactive and different answers from the two reads
    facts = FactsStub(
        ready=True,
        settled_ready=False,
        service=ServiceStatus(enabled=True, active=False),
    )

    # WHEN status collection reads the world
    state = fetch_settled(facts, PASSWORD)

    # THEN the single-shot read wins and no settled wait is attempted
    assert state == converged(api_ready=True, ftl_active=False)
    assert "api_facts" in facts.reads
    assert "settled_api_facts" not in facts.reads


def test_an_unknown_ntp_fact_passes_through_fetch_unchanged():
    # GIVEN a machine whose pihole.toml cannot answer about NTP — the
    # workload fact is None, and fetch must not guess on its way past
    facts = FactsStub(ntp=None)

    # WHEN the world is read
    state = fetch(facts, PASSWORD)

    # THEN the unknown reaches the pure core intact, where it is
    # treated as open rather than silently resolved to closed
    assert state == converged(ntp_server_active=None)


# -- Stage 2: FTL config diff. ----------------------------------------


def test_drifted_blocking_enabled_yields_set_ftl_config():
    # GIVEN a machine where blocking is off but intent says on
    state = converged(blocking_enabled=False)

    # WHEN the plan is computed
    outcomes = compute(state, INTENT)

    # THEN the drifted key is applied via the API
    assert outcomes == (SetFTLConfig(password=PASSWORD, config=(("dns.blocking.active", True),)),)


def test_drifted_dnssec_yields_set_ftl_config():
    # GIVEN a machine where dnssec is on but intent says off
    state = converged(dnssec_enabled=True)

    # WHEN the plan is computed
    outcomes = compute(state, INTENT)

    # THEN the drifted key is applied
    assert outcomes == (SetFTLConfig(password=PASSWORD, config=(("dns.dnssec", False),)),)


def test_drifted_upstream_dns_yields_set_ftl_config():
    # GIVEN an intent with managed upstreams that differ from state
    intent = PiholeIntent(admin_password=PASSWORD, upstream_dns=("1.1.1.1", "9.9.9.9"))
    state = converged(upstream_dns=("8.8.8.8",))

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN the drifted key is applied
    assert outcomes == (
        SetFTLConfig(password=PASSWORD, config=(("dns.upstreams", ("1.1.1.1", "9.9.9.9")),)),
    )


def test_drifted_listening_mode_yields_set_ftl_config():
    # GIVEN an intent with a managed listening mode that differs
    intent = PiholeIntent(admin_password=PASSWORD, listening_mode="ALL")
    state = converged(listening_mode="LOCAL")

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN the drifted key is applied
    assert outcomes == (SetFTLConfig(password=PASSWORD, config=(("dns.listeningMode", "ALL"),)),)


def test_multiple_drifts_are_sorted_by_key():
    # GIVEN a machine with several drifted FTL config keys
    intent = PiholeIntent(
        admin_password=PASSWORD,
        upstream_dns=("1.1.1.1",),
        listening_mode="ALL",
        blocking_enabled=False,
        dnssec_enabled=True,
    )
    state = converged(
        upstream_dns=None,
        listening_mode="LOCAL",
        blocking_enabled=True,
        dnssec_enabled=False,
    )

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN the config is sorted by key name, not by insertion order
    assert outcomes == (
        SetFTLConfig(
            password=PASSWORD,
            config=(
                ("dns.blocking.active", False),
                ("dns.dnssec", True),
                ("dns.listeningMode", "ALL"),
                ("dns.upstreams", ("1.1.1.1",)),
            ),
        ),
    )


def test_unmanaged_upstream_dns_produces_no_outcome():
    # GIVEN an intent where upstream_dns is None (unmanaged)
    intent = PiholeIntent(admin_password=PASSWORD, upstream_dns=None)
    state = converged(upstream_dns=("8.8.8.8",))

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN no SetFTLConfig is emitted for upstreams
    assert outcomes == (Noop(),)


def test_unmanaged_listening_mode_produces_no_outcome():
    # GIVEN an intent where listening_mode is None (unmanaged)
    intent = PiholeIntent(admin_password=PASSWORD, listening_mode=None)
    state = converged(listening_mode="ALL")

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN no SetFTLConfig is emitted for listening mode
    assert outcomes == (Noop(),)


# -- Stage 9: local-domain drift. --------------------------------------


def test_drifted_local_domain_yields_set_ftl_config():
    # GIVEN a managed domain and a machine holding another
    intent = PiholeIntent(admin_password=PASSWORD, local_domain="home.arpa")
    state = converged(local_domain="lan")

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN the domain is applied via the API
    assert outcomes == (
        SetFTLConfig(password=PASSWORD, config=(("dns.domain.name", "home.arpa"),)),
    )


def test_matching_local_domain_is_converged():
    # GIVEN an intent that manages a domain the machine already holds
    intent = PiholeIntent(admin_password=PASSWORD, local_domain="home.arpa")
    state = converged(local_domain="home.arpa")

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN nothing happens
    assert outcomes == (Noop(),)


def test_unmanaged_local_domain_never_emits_the_key():
    # GIVEN an unmanaged intent and a machine holding some domain
    intent = PiholeIntent(admin_password=PASSWORD, local_domain=None)
    state = converged(local_domain="lan")

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN the charm leaves the key alone
    assert outcomes == (Noop(),)
    assert not any(
        k == LOCAL_DOMAIN_KEY
        for outcome in outcomes
        if isinstance(outcome, SetFTLConfig)
        for k, _ in outcome.config
    )


def test_fetch_populates_local_domain():
    # GIVEN an installed machine whose pihole.toml names a domain
    facts = FactsStub(local_domain_value="home.arpa")

    # WHEN the world is read
    state = fetch(facts, PASSWORD)

    # THEN the fact lands in the snapshot
    assert state == converged(local_domain="home.arpa")


# -- Stage 9: local-dns-records drift. ---------------------------------

RECORD = "192.168.1.10 host.lan"
OTHER_RECORD = "192.168.1.11 other.lan"
FORWARDING_ENTRY = "true,192.168.0.0/24,192.168.1.1,lan"
OTHER_FORWARDING_ENTRY = "true,192.168.1.0/24,192.168.1.1,other.lan"


def test_managed_local_dns_records_with_absent_state_yields_set_ftl_config():
    # GIVEN a managed record and a unit whose dns.hosts cannot answer
    intent = PiholeIntent(admin_password=PASSWORD, local_dns_records=(RECORD,))
    state = converged(dns_hosts=None)

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN the records are applied via the API
    assert outcomes == (SetFTLConfig(password=PASSWORD, config=(("dns.hosts", (RECORD,)),)),)


def test_managed_local_dns_records_with_different_state_yields_set_ftl_config():
    # GIVEN a managed record and a different observed list
    intent = PiholeIntent(admin_password=PASSWORD, local_dns_records=(RECORD,))
    state = converged(dns_hosts=(OTHER_RECORD,))

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN the records are applied via the API
    assert outcomes == (SetFTLConfig(password=PASSWORD, config=(("dns.hosts", (RECORD,)),)),)


def test_managed_empty_local_dns_records_with_records_yields_set_ftl_config():
    # GIVEN a managed empty list and a unit holding records
    intent = PiholeIntent(admin_password=PASSWORD, local_dns_records=())
    state = converged(dns_hosts=(RECORD,))

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN the records are cleared via the API
    assert outcomes == (SetFTLConfig(password=PASSWORD, config=(("dns.hosts", ()),)),)


def test_managed_empty_local_dns_records_with_no_records_is_converged():
    # GIVEN a managed empty list and a unit holding no records
    intent = PiholeIntent(admin_password=PASSWORD, local_dns_records=())
    state = converged(dns_hosts=())

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN nothing happens
    assert outcomes == (Noop(),)


def test_matching_local_dns_records_is_converged():
    # GIVEN a managed record equal to the observed list
    intent = PiholeIntent(admin_password=PASSWORD, local_dns_records=(RECORD,))
    state = converged(dns_hosts=(RECORD,))

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN nothing happens
    assert outcomes == (Noop(),)


def test_unmanaged_local_dns_records_never_emit_the_key():
    # GIVEN unmanaged records and a unit holding records
    state = converged(dns_hosts=(RECORD,))

    # WHEN the plan is computed
    outcomes = compute(state, INTENT)

    # THEN no SetFTLConfig carries dns.hosts
    assert outcomes == (Noop(),)
    assert not any(
        key == "dns.hosts"
        for outcome in outcomes
        if isinstance(outcome, SetFTLConfig)
        for key, _ in outcome.config
    )


def test_fetch_populates_local_dns_records():
    # GIVEN an installed machine whose pihole.toml holds records
    facts = FactsStub(dns_hosts_value=(RECORD,))

    # WHEN the world is read
    state = fetch(facts, PASSWORD)

    # THEN the tuple lands in the snapshot
    assert state == converged(dns_hosts=(RECORD,))


def test_managed_conditional_forwarding_with_absent_state_yields_set_ftl_config():
    # GIVEN a managed entry and unreadable dns.revServers
    intent = PiholeIntent(admin_password=PASSWORD, conditional_forwarding=(FORWARDING_ENTRY,))
    state = converged(rev_servers=None)

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN the entry is applied via the API
    assert outcomes == (
        SetFTLConfig(password=PASSWORD, config=((REV_SERVERS_KEY, (FORWARDING_ENTRY,)),)),
    )


def test_managed_conditional_forwarding_with_different_state_yields_set_ftl_config():
    # GIVEN a managed entry and a different observed list
    intent = PiholeIntent(admin_password=PASSWORD, conditional_forwarding=(FORWARDING_ENTRY,))
    state = converged(rev_servers=(OTHER_FORWARDING_ENTRY,))

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN the entry is applied via the API
    assert outcomes == (
        SetFTLConfig(password=PASSWORD, config=((REV_SERVERS_KEY, (FORWARDING_ENTRY,)),)),
    )


def test_managed_empty_conditional_forwarding_with_entries_yields_set_ftl_config():
    # GIVEN a managed empty list and a unit holding entries
    intent = PiholeIntent(admin_password=PASSWORD, conditional_forwarding=())
    state = converged(rev_servers=(FORWARDING_ENTRY,))

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN the entries are cleared via the API
    assert outcomes == (SetFTLConfig(password=PASSWORD, config=((REV_SERVERS_KEY, ()),)),)


def test_managed_empty_conditional_forwarding_with_no_entries_is_converged():
    # GIVEN a managed empty list and a unit holding no entries
    intent = PiholeIntent(admin_password=PASSWORD, conditional_forwarding=())
    state = converged(rev_servers=())

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN nothing happens
    assert outcomes == (Noop(),)


def test_conditional_forwarding_order_change_yields_set_ftl_config():
    # GIVEN the same entries in a different written order
    intent = PiholeIntent(
        admin_password=PASSWORD,
        conditional_forwarding=(OTHER_FORWARDING_ENTRY, FORWARDING_ENTRY),
    )
    state = converged(rev_servers=(FORWARDING_ENTRY, OTHER_FORWARDING_ENTRY))

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN the order change is applied via the API
    assert outcomes == (
        SetFTLConfig(
            password=PASSWORD,
            config=(
                (
                    REV_SERVERS_KEY,
                    (OTHER_FORWARDING_ENTRY, FORWARDING_ENTRY),
                ),
            ),
        ),
    )


def test_matching_conditional_forwarding_is_converged():
    # GIVEN a managed entry equal to the observed list
    intent = PiholeIntent(admin_password=PASSWORD, conditional_forwarding=(FORWARDING_ENTRY,))
    state = converged(rev_servers=(FORWARDING_ENTRY,))

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN nothing happens
    assert outcomes == (Noop(),)


def test_unmanaged_conditional_forwarding_never_emits_the_key():
    # GIVEN unmanaged forwarding and a unit holding entries
    state = converged(rev_servers=(FORWARDING_ENTRY,))

    # WHEN the plan is computed
    outcomes = compute(state, INTENT)

    # THEN no SetFTLConfig carries dns.revServers
    assert outcomes == (Noop(),)
    assert not any(
        key == REV_SERVERS_KEY
        for outcome in outcomes
        if isinstance(outcome, SetFTLConfig)
        for key, _ in outcome.config
    )


def test_fetch_populates_conditional_forwarding():
    # GIVEN a machine whose pihole.toml holds forwarding entries
    facts = FactsStub(rev_servers_value=(FORWARDING_ENTRY,))

    # WHEN the world is read
    state = fetch(facts, PASSWORD)

    # THEN the tuple lands in the snapshot
    assert state == converged(rev_servers=(FORWARDING_ENTRY,))


# -- Stage 9: dhcp-reservations drift. ---------------------------------

RESERVATION = "aa:bb:cc:dd:ee:ff,192.168.1.50,pirunas"
OTHER_RESERVATION = "11:22:33:44:55:66,192.168.1.51,other"


def test_managed_dhcp_reservations_with_absent_state_yields_set_ftl_config():
    # GIVEN a managed reservation and unreadable dhcp.hosts
    intent = PiholeIntent(admin_password=PASSWORD, dhcp_reservations=(RESERVATION,))
    state = converged(dhcp_hosts=None)

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN the reservation is applied via the API
    assert outcomes == (
        SetFTLConfig(password=PASSWORD, config=((DHCP_HOSTS_KEY, (RESERVATION,)),)),
    )


def test_managed_dhcp_reservations_with_different_state_yields_set_ftl_config():
    # GIVEN a managed reservation and a different observed list
    intent = PiholeIntent(admin_password=PASSWORD, dhcp_reservations=(RESERVATION,))
    state = converged(dhcp_hosts=(OTHER_RESERVATION,))

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN the reservation is applied via the API
    assert outcomes == (
        SetFTLConfig(password=PASSWORD, config=((DHCP_HOSTS_KEY, (RESERVATION,)),)),
    )


def test_managed_empty_dhcp_reservations_with_entries_yields_set_ftl_config():
    # GIVEN a managed empty list and a unit holding reservations
    intent = PiholeIntent(admin_password=PASSWORD, dhcp_reservations=())
    state = converged(dhcp_hosts=(RESERVATION,))

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN the reservations are cleared via the API
    assert outcomes == (SetFTLConfig(password=PASSWORD, config=((DHCP_HOSTS_KEY, ()),)),)


def test_managed_empty_dhcp_reservations_with_no_entries_is_converged():
    # GIVEN a managed empty list and a unit holding no reservations
    intent = PiholeIntent(admin_password=PASSWORD, dhcp_reservations=())
    state = converged(dhcp_hosts=())

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN nothing happens
    assert outcomes == (Noop(),)


def test_dhcp_reservations_order_change_yields_set_ftl_config():
    # GIVEN the same reservations in a different written order
    intent = PiholeIntent(
        admin_password=PASSWORD,
        dhcp_reservations=(OTHER_RESERVATION, RESERVATION),
    )
    state = converged(dhcp_hosts=(RESERVATION, OTHER_RESERVATION))

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN the order change is applied via the API
    assert outcomes == (
        SetFTLConfig(
            password=PASSWORD,
            config=((DHCP_HOSTS_KEY, (OTHER_RESERVATION, RESERVATION)),),
        ),
    )


def test_matching_dhcp_reservations_is_converged():
    # GIVEN a managed reservation equal to the observed list
    intent = PiholeIntent(admin_password=PASSWORD, dhcp_reservations=(RESERVATION,))
    state = converged(dhcp_hosts=(RESERVATION,))

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN nothing happens
    assert outcomes == (Noop(),)


def test_unmanaged_dhcp_reservations_never_emits_the_key():
    # GIVEN unmanaged reservations and a unit holding reservations
    state = converged(dhcp_hosts=(RESERVATION,))

    # WHEN the plan is computed
    outcomes = compute(state, INTENT)

    # THEN no SetFTLConfig carries dhcp.hosts
    assert outcomes == (Noop(),)
    assert not any(
        key == DHCP_HOSTS_KEY
        for outcome in outcomes
        if isinstance(outcome, SetFTLConfig)
        for key, _ in outcome.config
    )


def test_fetch_populates_dhcp_reservations():
    # GIVEN a machine whose pihole.toml holds reservations
    facts = FactsStub(dhcp_hosts_value=(RESERVATION,))

    # WHEN the world is read
    state = fetch(facts, PASSWORD)

    # THEN the tuple lands in the snapshot
    assert state == converged(dhcp_hosts=(RESERVATION,))


# -- Stage 9: local-cnames drift. --------------------------------------

CNAME = "web.home.arpa,alpha.home.arpa"
OTHER_CNAME = "other.home.arpa,beta.home.arpa"
CNAME_WITH_TTL = "web.home.arpa,alpha.home.arpa,300"


def test_managed_local_cnames_with_absent_state_yields_set_ftl_config():
    # GIVEN a managed CNAME and unreadable dns.cnameRecords
    intent = PiholeIntent(admin_password=PASSWORD, local_cnames=(CNAME,))
    state = converged(cname_records=None)

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN the CNAME is applied via the API
    assert outcomes == (SetFTLConfig(password=PASSWORD, config=((CNAME_RECORDS_KEY, (CNAME,)),)),)


def test_managed_local_cnames_with_different_state_yields_set_ftl_config():
    # GIVEN a managed CNAME and a different observed list
    intent = PiholeIntent(admin_password=PASSWORD, local_cnames=(CNAME,))
    state = converged(cname_records=(OTHER_CNAME,))

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN the CNAME is applied via the API
    assert outcomes == (SetFTLConfig(password=PASSWORD, config=((CNAME_RECORDS_KEY, (CNAME,)),)),)


def test_managed_empty_local_cnames_with_aliases_yields_set_ftl_config():
    # GIVEN a managed empty list and aliases on the unit
    intent = PiholeIntent(admin_password=PASSWORD, local_cnames=())
    state = converged(cname_records=(CNAME,))

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN the aliases are cleared via the API
    assert outcomes == (SetFTLConfig(password=PASSWORD, config=((CNAME_RECORDS_KEY, ()),)),)


def test_managed_empty_local_cnames_with_no_aliases_is_converged():
    # GIVEN a managed empty list and no aliases on the unit
    intent = PiholeIntent(admin_password=PASSWORD, local_cnames=())
    state = converged(cname_records=())

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN nothing happens
    assert outcomes == (Noop(),)


def test_local_cnames_order_change_yields_set_ftl_config():
    # GIVEN the same aliases in a different written order
    intent = PiholeIntent(
        admin_password=PASSWORD,
        local_cnames=(OTHER_CNAME, CNAME),
    )
    state = converged(cname_records=(CNAME, OTHER_CNAME))

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN the order change is applied via the API
    assert outcomes == (
        SetFTLConfig(
            password=PASSWORD,
            config=((CNAME_RECORDS_KEY, (OTHER_CNAME, CNAME)),),
        ),
    )


def test_matching_local_cnames_is_converged():
    # GIVEN a managed CNAME equal to the observed list
    intent = PiholeIntent(admin_password=PASSWORD, local_cnames=(CNAME,))
    state = converged(cname_records=(CNAME,))

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN nothing happens
    assert outcomes == (Noop(),)


def test_unmanaged_local_cnames_never_emits_the_key():
    # GIVEN unmanaged aliases and a unit holding aliases
    state = converged(cname_records=(CNAME,))

    # WHEN the plan is computed
    outcomes = compute(state, INTENT)

    # THEN no SetFTLConfig carries dns.cnameRecords
    assert outcomes == (Noop(),)
    assert not any(
        key == CNAME_RECORDS_KEY
        for outcome in outcomes
        if isinstance(outcome, SetFTLConfig)
        for key, _ in outcome.config
    )


def test_fetch_populates_local_cnames():
    # GIVEN a machine whose pihole.toml holds CNAME records
    facts = FactsStub(cname_records_value=(CNAME, CNAME_WITH_TTL))

    # WHEN the world is read
    state = fetch(facts, PASSWORD)

    # THEN the tuple lands in the snapshot
    assert state == converged(cname_records=(CNAME, CNAME_WITH_TTL))


def test_dhcp_reservations_apply_while_dhcp_is_disabled():
    # GIVEN a machine with DHCP disabled and no reservations
    intent = PiholeIntent(admin_password=PASSWORD, dhcp_reservations=(RESERVATION,))
    state = converged(dhcp_active=False, dhcp_hosts=())

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN dhcp.hosts is applied without touching dhcp.active
    assert outcomes == (
        SetFTLConfig(password=PASSWORD, config=((DHCP_HOSTS_KEY, (RESERVATION,)),)),
    )


def test_dhcp_reservations_drift_preserves_pool_before_active_order():
    # GIVEN a machine where DHCP is about to be enabled and
    # dhcp.hosts also drifts
    state = converged(
        dhcp_active=False,
        dhcp_pool=None,
        dhcp_hosts=(),
        machine_ipv4_addresses=frozenset({"192.168.1.5"}),
    )
    intent = PiholeIntent(
        admin_password=PASSWORD,
        dhcp_enabled=True,
        dhcp_pool=DHCP_POOL,
        dhcp_reservations=(RESERVATION,),
    )

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN dhcp.hosts rides the initial _drifted_config PATCH, and the
    # DHCP pool PATCH still strictly precedes dhcp.active. The new key
    # cannot disturb that order because it is not part of _dhcp_steps.
    set_ftls = [o for o in outcomes if isinstance(o, SetFTLConfig)]
    reservation_step = next(o for o in set_ftls if any(k == DHCP_HOSTS_KEY for k, _ in o.config))
    pool_step = next(o for o in set_ftls if any(k == "dhcp.start" for k, _ in o.config))
    active_step = next(o for o in set_ftls if any(k == "dhcp.active" for k, _ in o.config))
    assert set_ftls.index(reservation_step) < set_ftls.index(pool_step)
    assert set_ftls.index(pool_step) < set_ftls.index(active_step)
    assert outcomes[-1] == WaitForDhcpBind()


def test_local_domain_change_reexpands_short_records_in_one_patch():
    # GIVEN home.arpa with a short record and a unit holding lan
    config = PiholeConfig.model_validate(
        {
            "local_domain": "home.arpa",
            "local_dns_records": "192.0.2.1 nas",
        }
    )
    intent = PiholeIntent(admin_password=PASSWORD, **config.intent_fields())
    state = converged(
        local_domain="lan",
        dns_hosts=("192.0.2.1 nas.lan",),
    )

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN one SetFTLConfig carries both keys
    assert outcomes == (
        SetFTLConfig(
            password=PASSWORD,
            config=(
                ("dns.domain.name", "home.arpa"),
                ("dns.hosts", ("192.0.2.1 nas.home.arpa",)),
            ),
        ),
    )


def test_none_blocking_state_drifts():
    # GIVEN a machine where blocking_enabled is None (unreadable)
    state = converged(blocking_enabled=None)

    # WHEN the plan is computed
    outcomes = compute(state, INTENT)

    # THEN None drifts — it is not the same as True
    assert outcomes == (SetFTLConfig(password=PASSWORD, config=(("dns.blocking.active", True),)),)


def test_none_dnssec_state_drifts():
    # GIVEN a machine where dnssec_enabled is None (unreadable)
    state = converged(dnssec_enabled=None)

    # WHEN the plan is computed
    outcomes = compute(state, INTENT)

    # THEN None drifts — it is not the same as False
    assert outcomes == (SetFTLConfig(password=PASSWORD, config=(("dns.dnssec", False),)),)


def test_ntp_server_enabled_when_state_is_not_clearly_enabled():
    # GIVEN an intent that wants NTP on, and a state that is not
    # clearly enabled (None or False)
    intent = PiholeIntent(admin_password=PASSWORD, ntp_server_enabled=True)
    state = converged(ntp_server_active=None)

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN the NTP server is enabled, and the restart is waited out
    assert outcomes == (SetNtpServer(active=True), AwaitAPI())


def test_ntp_server_not_enabled_when_already_on():
    # GIVEN an intent that wants NTP on, and a state that already has it
    intent = PiholeIntent(admin_password=PASSWORD, ntp_server_enabled=True)
    state = converged(ntp_server_active=True)

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN nothing happens — already converged
    assert outcomes == (Noop(),)


def test_ntp_server_disabled_when_intent_says_off_and_state_is_open():
    # GIVEN an intent that wants NTP off (default), and a state that is
    # open (True or None)
    state = converged(ntp_server_active=True)

    # WHEN the plan is computed
    outcomes = compute(state, INTENT)

    # THEN the NTP server is closed
    assert outcomes == (SetNtpServer(active=False), AwaitAPI())


# -- open_ports. -------------------------------------------------------


def test_open_ports_without_ntp():
    # GIVEN an intent with NTP disabled
    # WHEN the ports are computed
    ports = open_ports(PiholeIntent(admin_password=PASSWORD, ntp_server_enabled=False))

    # THEN 123/udp is not included
    assert ports == (("tcp", 53), ("udp", 53), ("tcp", 80), ("tcp", 443))


def test_open_ports_with_ntp():
    # GIVEN an intent with NTP enabled
    # WHEN the ports are computed
    ports = open_ports(PiholeIntent(admin_password=PASSWORD, ntp_server_enabled=True))

    # THEN 123/udp is included
    assert ports == (("tcp", 53), ("udp", 53), ("tcp", 80), ("tcp", 443), ("udp", 123))


# -- The NTP tri-state comparison. -------------------------------------


@pytest.mark.parametrize(
    ("ntp_server_active", "ntp_server_enabled", "expected"),
    [
        (True, True, (Noop(),)),
        (False, True, (SetNtpServer(active=True), AwaitAPI())),
        (None, True, (SetNtpServer(active=True), AwaitAPI())),
        (True, False, (SetNtpServer(active=False), AwaitAPI())),
        (False, False, (Noop(),)),
        (None, False, (SetNtpServer(active=False), AwaitAPI())),
    ],
    ids=[
        "on-and-wanted",
        "off-but-wanted",
        "unknown-but-wanted",
        "on-but-unwanted",
        "off-and-unwanted",
        "unknown-and-unwanted",
    ],
)
def test_the_ntp_decision_is_a_tri_state_comparison(
    ntp_server_active: bool | None,
    ntp_server_enabled: bool,
    expected: tuple[PiholeOutcome, ...],
):
    # GIVEN a machine's NTP state and an operator's NTP intent
    state = converged(ntp_server_active=ntp_server_active)
    intent = PiholeIntent(admin_password=PASSWORD, ntp_server_enabled=ntp_server_enabled)

    # WHEN the plan is computed
    # THEN the NTP step is the one-line drift answer — with unknown
    # drifting to a correction in both directions — and a correction
    # always carries its own readiness gate
    assert compute(state, intent) == expected


# -- The NTP client tri-state comparison. -----------------------------


def test_ntp_client_active_true_drifts_to_false():
    # GIVEN a converged machine where ntp_client_active is True — the
    # snap default, which the charm always overrides
    state = converged(ntp_client_active=True)

    # WHEN the plan is computed
    outcomes = compute(state, INTENT)

    # THEN the drifted key is applied via the API — no restart needed
    assert outcomes == (SetFTLConfig(password=PASSWORD, config=(("ntp.sync.active", False),)),)


def test_ntp_client_active_none_drifts_to_false():
    # GIVEN a machine where ntp_client_active is None (unreadable TOML)
    state = converged(ntp_client_active=None)

    # WHEN the plan is computed
    # THEN unknown drifts to the correction — the read-back after the
    # PATCH adjudicates, same as the NTP server's tri-state
    outcomes = compute(state, INTENT)
    assert outcomes == (SetFTLConfig(password=PASSWORD, config=(("ntp.sync.active", False),)),)


# -- misc.nice drift. --------------------------------------------------


def test_misc_nice_converged_yields_noop():
    # GIVEN a converged machine where misc_nice is already -999
    state = converged(misc_nice=-999)

    # WHEN the plan is computed
    outcomes = compute(state, INTENT)

    # THEN nothing happens
    assert outcomes == (Noop(),)


def test_misc_nice_drifted_drifts_to_minus_999():
    # GIVEN a machine where misc_nice is not -999 (a drifted value)
    state = converged(misc_nice=0)

    # WHEN the plan is computed
    outcomes = compute(state, INTENT)

    # THEN the drifted key is applied via the API
    assert outcomes == (SetFTLConfig(password=PASSWORD, config=(("misc.nice", -999),)),)


def test_misc_nice_none_drifts_to_minus_999():
    # GIVEN a machine where misc_nice is None (unreadable TOML)
    state = converged(misc_nice=None)

    # WHEN the plan is computed
    # THEN unknown drifts to the correction — the read-back after the
    # PATCH adjudicates
    outcomes = compute(state, INTENT)
    assert outcomes == (SetFTLConfig(password=PASSWORD, config=(("misc.nice", -999),)),)


# -- The per-architecture pin (ADR-0010). ------------------------------


@pytest.mark.parametrize(
    ("machine", "expected"),
    [
        ("x86_64", SNAP_REVISIONS["amd64"]),
        ("aarch64", SNAP_REVISIONS["arm64"]),
        ("armv7l", None),
        ("riscv64", None),
        ("", None),
    ],
    ids=["amd64", "arm64", "armhf", "riscv64", "empty"],
)
def test_the_pin_is_resolved_per_architecture(machine: str, expected: str | None):
    # GIVEN what `platform.machine()` reports on some host
    # WHEN the pinned revision is resolved
    # THEN each supported architecture gets its own number — the store
    # numbers every build separately, so one constant cannot fit both —
    # and an unsupported one gets None rather than a wrong revision
    assert revision_for(machine) == expected


def test_the_two_pinned_revisions_are_different_numbers():
    # GIVEN the pin map
    # WHEN the two supported architectures are compared
    # THEN they differ: assuming otherwise is the bug this map fixes
    assert SNAP_REVISIONS["amd64"] != SNAP_REVISIONS["arm64"]


def test_an_unpinned_architecture_plans_no_reinstall():
    # GIVEN an installed machine whose architecture this release does
    # not pin — the fact reads None
    state = converged(pinned_revision=None, revision="9999")

    # WHEN the plan is computed
    outcomes = compute(state, INTENT)

    # THEN no re-pin is planned against a revision that does not exist.
    # `install` is what refuses, with the architecture in the message.
    assert outcomes == (Noop(),)


# -- plugs_for. --------------------------------------------------------


def test_plugs_for_returns_the_unconditional_plugs_only():
    # GIVEN an intent without DHCP enabled
    # WHEN the required plugs are computed
    plugs = plugs_for(INTENT)

    # THEN only the unconditional plugs are returned
    assert plugs == UNCONDITIONAL_PLUGS


def test_disconnected_plugs_yield_connectplugs_and_restartftl():
    # GIVEN a converged machine where one required plug is disconnected
    state = converged(connected_plugs=frozenset({"system-observe", "hardware-observe"}))

    # WHEN the plan is computed
    outcomes = compute(state, INTENT)

    # THEN the missing plug is connected, and because capability
    # warnings clear only after a restart, FTL is restarted — and the
    # restart is gated: the API is down until it comes back, so AwaitAPI
    # follows rather than leaving an unguarded bounce.
    assert outcomes == (
        ConnectPlugs(plugs=("mount-observe",)),
        RestartFTL(reason="connecting plugs clears capability warnings only after a restart"),
        AwaitAPI(),
    )


def test_all_plugs_connected_yields_no_connectplugs():
    # GIVEN a converged machine with all plugs connected
    state = converged(
        connected_plugs=frozenset(UNCONDITIONAL_PLUGS),
    )

    # WHEN the plan is computed
    outcomes = compute(state, INTENT)

    # THEN nothing happens
    assert outcomes == (Noop(),)


# -- WriteGravityTimer. ------------------------------------------------


def test_gravity_schedule_drift_yields_writegravitytimer():
    # GIVEN an intent with a managed schedule that differs from state
    intent = PiholeIntent(admin_password=PASSWORD, gravity_schedule="Sun *-*-* 03:00")
    state = converged(gravity_schedule="Sun *-*-* 04:25")

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN a write is planned
    assert outcomes == (WriteGravityTimer(schedule="Sun *-*-* 03:00"),)


def test_gravity_schedule_matches_yields_no_write():
    # GIVEN an intent with a schedule that already matches state
    intent = PiholeIntent(admin_password=PASSWORD, gravity_schedule="Sun *-*-* 03:00")
    state = converged(gravity_schedule="Sun *-*-* 03:00")

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN nothing happens
    assert outcomes == (Noop(),)


def test_unmanaged_gravity_schedule_with_no_drop_in_yields_no_write():
    # GIVEN an intent where gravity_schedule is None (unmanaged) and no
    # drop-in on disk either
    intent = PiholeIntent(admin_password=PASSWORD, gravity_schedule=None)
    state = converged(gravity_schedule=None)

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN nothing is emitted — unmanaged and already absent
    assert outcomes == (Noop(),)


def test_gravity_schedule_in_bootstrap():
    # GIVEN an intent with a gravity schedule set
    intent = PiholeIntent(admin_password=PASSWORD, gravity_schedule="Sun *-*-* 03:00")

    # WHEN a fresh machine is bootstrapped
    outcomes = compute(SnapAbsent(), intent)

    # THEN WriteGravityTimer appears after SetFTLConfig
    kinds = [type(o) for o in outcomes]
    assert WriteGravityTimer in kinds
    assert kinds.index(SetFTLConfig) < kinds.index(WriteGravityTimer)


def test_unsetting_the_schedule_removes_the_drop_in():
    """Unmanaged intent with a drop-in on disk plans its removal.

    The one-directional version of this drift check was a real bug,
    found while covering the error paths: unset config left the old
    override behind forever, and `remove_gravity_timer` was dead code.
    """
    # GIVEN a machine with a drop-in active and an intent that no
    # longer manages the schedule
    state = converged(gravity_schedule="Sun *-*-* 04:00")
    intent = PiholeIntent(admin_password=PASSWORD, gravity_schedule=None)

    # WHEN the machine converges
    outcomes = compute(state, intent)

    # THEN the removal is planned, as its own variant — the
    # discriminator lives in the type, not in a sentinel value
    assert outcomes == (RemoveGravityTimer(),)


def test_disconnected_plugs_with_ftl_not_active_skips_restart():
    # GIVEN a machine where plugs are disconnected but FTL is not active
    # — the daemon is down, so there is nothing to restart
    state = converged(
        connected_plugs=frozenset({"system-observe", "hardware-observe"}),
        ftl_enabled=False,
        ftl_active=False,
        api_ready=False,
    )

    # WHEN the plan is computed
    outcomes = compute(state, INTENT)

    # THEN the missing plugs are connected, but StartFTL is NOT emitted
    # as a restart — it will be emitted by the separate ftl_active check
    # later in _converge. The restart guard only fires when FTL is
    # already running.
    kinds = [type(o) for o in outcomes]
    assert ConnectPlugs in kinds
    assert RestartFTL not in kinds
    # StartFTL appears once (from the ftl_active check), not twice
    assert kinds.count(StartFTL) == 1
    # The ConnectPlugs comes before the single StartFTL
    assert kinds.index(ConnectPlugs) < kinds.index(StartFTL)


# -- Stage 7.b: DHCP server mode. --------------------------------------

DHCP_POOL = DhcpPool(
    start="192.168.1.10", end="192.168.1.50", router="192.168.1.1", netmask="255.255.255.0"
)
DHCP_INTENT = PiholeIntent(admin_password=PASSWORD, dhcp_enabled=True, dhcp_pool=DHCP_POOL)


def test_dhcp_first_enable_orders_pool_before_active():
    """The roadmap acceptance criterion: pool PATCH before active.

    The spike recorded that one PATCH /api/config applies the pool
    atomically, but the mandatory order still applies to the first
    enable (active false → true). See snap-constraints §4.4.
    """
    # GIVEN a converged machine with DHCP disabled and no pool
    state = converged(
        dhcp_active=False,
        dhcp_pool=None,
        machine_ipv4_addresses=frozenset[str]({"192.168.1.5"}),
    )

    # WHEN the plan is computed with DHCP enabled
    outcomes = compute(state, DHCP_INTENT)

    # THEN the pool SetFTLConfig (contains dhcp.start) strictly
    # precedes the active SetFTLConfig (contains dhcp.active)
    set_ftl_indices = [i for i, o in enumerate(outcomes) if isinstance(o, SetFTLConfig)]
    assert len(set_ftl_indices) >= 2
    pool_step = outcomes[set_ftl_indices[0]]
    active_step = outcomes[set_ftl_indices[1]]
    assert isinstance(pool_step, SetFTLConfig)
    assert isinstance(active_step, SetFTLConfig)
    assert any(k == "dhcp.start" for k, _ in pool_step.config)
    assert any(k == "dhcp.active" for k, _ in active_step.config)
    assert set_ftl_indices[0] < set_ftl_indices[1]


def test_dhcp_enable_with_pool_already_matching_emits_active_only():
    """Pool already matches, only active step needed."""
    # GIVEN a machine where the pool already matches but active is False
    state = converged(
        dhcp_active=False,
        dhcp_pool=DHCP_POOL,
        machine_ipv4_addresses=frozenset[str]({"192.168.1.5"}),
    )

    # WHEN the plan is computed
    outcomes = compute(state, DHCP_INTENT)

    # THEN only the active step is emitted
    set_ftls = [o for o in outcomes if isinstance(o, SetFTLConfig)]
    assert len(set_ftls) == 1
    assert set_ftls[0].config == (("dhcp.active", True),)


def test_dhcp_pool_drift_with_active_true_emits_pool_only():
    """Pool drifted but active is already True — pool step only."""
    # GIVEN a machine with a different pool but active already True
    # (FTL holds 67, so the port gate's exemption applies)
    old_pool = DhcpPool(
        start="10.0.0.10", end="10.0.0.50", router="10.0.0.1", netmask="255.255.255.0"
    )
    state = converged(
        dhcp_active=True,
        dhcp_pool=old_pool,
        port67_free=False,
        machine_ipv4_addresses=frozenset[str]({"10.0.0.5", "192.168.1.5"}),
    )

    # WHEN the plan is computed
    outcomes = compute(state, DHCP_INTENT)

    # THEN only the pool step is emitted
    set_ftls = [o for o in outcomes if isinstance(o, SetFTLConfig)]
    assert len(set_ftls) == 1
    assert any(k == "dhcp.start" for k, _ in set_ftls[0].config)


def test_dhcp_first_enable_waits_for_the_bind():
    """The enable ends with WaitForDhcpBind, after the active PATCH.

    The PATCH lands in pihole.toml before FTL binds 67, so the wait
    closes the window in which a status collection would sample the
    port free and Block on a gate that self-clears (ADR-0006 §2.9).
    """
    # GIVEN a converged machine with DHCP disabled and no pool
    state = converged(
        dhcp_active=False,
        dhcp_pool=None,
        machine_ipv4_addresses=frozenset[str]({"192.168.1.5"}),
    )

    # WHEN the plan is computed with DHCP enabled
    outcomes = compute(state, DHCP_INTENT)

    # THEN the last DHCP outcome is the bind wait, after the active
    # PATCH
    dhcp_outcomes = [o for o in outcomes if isinstance(o, (SetFTLConfig, WaitForDhcpBind))]
    assert isinstance(dhcp_outcomes[-1], WaitForDhcpBind)
    active_index = next(
        i
        for i, o in enumerate(dhcp_outcomes)
        if isinstance(o, SetFTLConfig) and any(k == "dhcp.active" for k, _ in o.config)
    )
    assert active_index < len(dhcp_outcomes) - 1


def test_dhcp_pool_drift_with_active_true_does_not_wait():
    """Pool drift with active already True → no bind wait.

    FTL already demonstrably holds 67 (the port gate's exemption
    requires it), so there is nothing to wait for.
    """
    # GIVEN a machine with a different pool but active already True
    old_pool = DhcpPool(
        start="10.0.0.10", end="10.0.0.50", router="10.0.0.1", netmask="255.255.255.0"
    )
    state = converged(
        dhcp_active=True,
        dhcp_pool=old_pool,
        port67_free=False,
        machine_ipv4_addresses=frozenset[str]({"10.0.0.5", "192.168.1.5"}),
    )

    # WHEN the plan is computed
    outcomes = compute(state, DHCP_INTENT)

    # THEN no WaitForDhcpBind is emitted
    assert not any(isinstance(o, WaitForDhcpBind) for o in outcomes)


def test_dhcp_disable_does_not_wait_for_a_bind():
    """Disabling DHCP never waits for a bind."""
    # GIVEN a machine with DHCP active
    state = converged(
        dhcp_active=True,
        dhcp_pool=DHCP_POOL,
        machine_ipv4_addresses=frozenset[str]({"192.168.1.5"}),
    )

    # WHEN the plan is computed with DHCP disabled
    outcomes = compute(state, INTENT)

    # THEN no WaitForDhcpBind is emitted
    assert not any(isinstance(o, WaitForDhcpBind) for o in outcomes)


def test_dhcp_disable_with_active_true_emits_active_false():
    """Disabling DHCP when active emits the active-false step."""
    # GIVEN a machine with DHCP active
    state = converged(
        dhcp_active=True,
        dhcp_pool=DHCP_POOL,
        machine_ipv4_addresses=frozenset[str]({"192.168.1.5"}),
    )

    # WHEN the plan is computed with DHCP disabled
    outcomes = compute(state, INTENT)

    # THEN the active-false step is emitted
    set_ftls = [o for o in outcomes if isinstance(o, SetFTLConfig)]
    assert len(set_ftls) == 1
    assert set_ftls[0].config == (("dhcp.active", False),)


def test_dhcp_disabled_with_active_none_emits_active_false():
    """Unknown as open: active None drifts to the active-false step."""
    # GIVEN a machine where dhcp_active is None (unreadable)
    state = converged(dhcp_active=None, dhcp_pool=None)

    # WHEN the plan is computed with DHCP disabled
    outcomes = compute(state, INTENT)

    # THEN the active-false step is emitted — unknown is not False
    set_ftls = [o for o in outcomes if isinstance(o, SetFTLConfig)]
    assert len(set_ftls) == 1
    assert set_ftls[0].config == (("dhcp.active", False),)


def test_dhcp_enabled_converged_yields_no_dhcp_steps():
    """Enabled + converged → no DHCP steps from _dhcp_steps."""
    # GIVEN a machine where DHCP is already enabled with the right pool
    state = converged(
        dhcp_active=True,
        dhcp_pool=DHCP_POOL,
        machine_ipv4_addresses=frozenset[str]({"192.168.1.5"}),
    )

    # WHEN the plan is computed
    outcomes = compute(state, DHCP_INTENT)

    # THEN no SetFTLConfig for DHCP is emitted
    dhcp_keys = {"dhcp.start", "dhcp.end", "dhcp.router", "dhcp.netmask", "dhcp.active"}
    for o in outcomes:
        if isinstance(o, SetFTLConfig):
            for k, _ in o.config:
                assert k not in dhcp_keys


def test_dhcp_unservable_skips_dhcp_steps():
    """Enabled + unservable → no DHCP steps even though pool drifted."""
    # GIVEN a machine with no IPv4 addresses in the pool's subnet
    state = converged(
        dhcp_active=False,
        dhcp_pool=None,
        machine_ipv4_addresses=frozenset({"10.0.0.1"}),
    )

    # WHEN the plan is computed with DHCP enabled
    outcomes = compute(state, DHCP_INTENT)

    # THEN no DHCP steps are emitted — the status handler re-derives
    # the Blocked message from the same state
    dhcp_keys = {"dhcp.start", "dhcp.end", "dhcp.router", "dhcp.netmask", "dhcp.active"}
    for o in outcomes:
        if isinstance(o, SetFTLConfig):
            for k, _ in o.config:
                assert k not in dhcp_keys


# -- plugs_for with DHCP. ----------------------------------------------


def test_plugs_for_with_dhcp_enabled_includes_dhcp_plugs():
    """plugs_for(enabled) includes network/firewall control plugs."""
    # GIVEN an intent with DHCP enabled
    # WHEN the required plugs are computed
    plugs = plugs_for(DHCP_INTENT)
    # THEN the DHCP plugs are included alongside the unconditional ones
    assert "network-control" in plugs
    assert "firewall-control" in plugs
    for plug in UNCONDITIONAL_PLUGS:
        assert plug in plugs


def test_plugs_for_with_dhcp_disabled_equals_unconditional():
    """plugs_for(disabled) equals UNCONDITIONAL_PLUGS."""
    # GIVEN an intent with DHCP disabled
    # WHEN the required plugs are computed
    plugs = plugs_for(INTENT)
    # THEN only the unconditional plugs are required
    assert plugs == UNCONDITIONAL_PLUGS


def test_first_dhcp_enable_with_missing_plugs_gates_restart_before_patch():
    """The plug-drift restart is gated before the DHCP PATCHes.

    The first DHCP enable on a machine whose DHCP plugs are missing
    emits ConnectPlugs + RestartFTL (plug drift) followed by the DHCP
    PATCHes. The restart leaves the API down, so AwaitAPI must sit
    between RestartFTL and the first SetFTLConfig — without it the
    first enable goes Blocked with an unreachable-API error (the NTP
    restart already had this gate; the plug-drift restart is the same
    class).
    """
    # GIVEN a machine where DHCP plugs are not connected and DHCP is
    # not yet enabled (the first-enable shape: pool and active both
    # drift, so the DHCP PATCHes follow the plug-drift restart)
    state = converged(
        connected_plugs=frozenset(UNCONDITIONAL_PLUGS),
        machine_ipv4_addresses=frozenset[str]({"192.168.1.5"}),
    )

    # WHEN the plan is computed with DHCP enabled
    outcomes = compute(state, DHCP_INTENT)

    # THEN ConnectPlugs carries the DHCP plugs, and RestartFTL follows
    kinds = [type(o) for o in outcomes]
    assert ConnectPlugs in kinds
    connect_idx = kinds.index(ConnectPlugs)
    connect = outcomes[connect_idx]
    assert isinstance(connect, ConnectPlugs)
    assert "network-control" in connect.plugs
    assert "firewall-control" in connect.plugs
    assert RestartFTL in kinds
    # The restart leaves the API down, so the DHCP PATCHes that follow
    # must be gated: AwaitAPI sits between RestartFTL and the first
    # SetFTLConfig, or the first enable goes Blocked with an
    # unreachable-API error (the NTP restart already had this gate; the
    # plug-drift restart is the same class).
    restart_idx = kinds.index(RestartFTL)
    await_idx = kinds.index(AwaitAPI)
    first_set_ftl = next(i for i, o in enumerate(outcomes) if isinstance(o, SetFTLConfig))
    assert restart_idx < await_idx < first_set_ftl


# -- open_ports with DHCP. --------------------------------------------


def test_open_ports_with_dhcp_enabled_includes_dhcp_ports():
    """open_ports(enabled) includes 67/udp — DHCPv6 is not managed."""
    # GIVEN an intent with DHCP enabled
    # WHEN the ports to open are computed
    ports = open_ports(DHCP_INTENT)
    # THEN 67/udp is opened and 547/udp (DHCPv6) is not
    assert ("udp", 67) in ports
    assert ("udp", 547) not in ports


def test_open_ports_with_dhcp_disabled_excludes_dhcp_ports():
    """open_ports(disabled) does not include DHCP ports."""
    # GIVEN an intent with DHCP disabled
    # WHEN the ports to open are computed
    ports = open_ports(INTENT)
    # THEN no DHCP port is opened
    assert ("udp", 67) not in ports
    assert ("udp", 547) not in ports


# -- dhcp_unservable (pure). ------------------------------------------


def test_dhcp_unservable_with_address_in_subnet_is_false():
    """An address inside the pool subnet → False."""
    # GIVEN a machine with an address inside the pool subnet
    state = converged(machine_ipv4_addresses=frozenset[str]({"192.168.1.5"}))
    # THEN the pool is servable
    assert dhcp_unservable(state, DHCP_INTENT) is False


def test_dhcp_unservable_with_only_addresses_outside_is_true():
    """Only addresses outside the pool subnet → True."""
    # GIVEN a machine with only addresses outside the pool subnet
    state = converged(machine_ipv4_addresses=frozenset[str]({"10.0.0.1", "172.16.0.1"}))
    # THEN the pool is unservable
    assert dhcp_unservable(state, DHCP_INTENT) is True


def test_dhcp_unservable_with_empty_addresses_is_true():
    """Empty address set -> True (unknown is unservable -- safe)."""
    # GIVEN a machine with no readable addresses
    state = converged(machine_ipv4_addresses=frozenset[str]())
    # THEN the pool is unservable
    assert dhcp_unservable(state, DHCP_INTENT) is True


def test_dhcp_unservable_with_unreadable_addresses_is_true():
    """Unreadable addresses (None) -> True (safe direction)."""
    # GIVEN a machine whose addresses could not be read
    state = converged(machine_ipv4_addresses=None)
    # THEN the pool is unservable
    assert dhcp_unservable(state, DHCP_INTENT) is True


def test_dhcp_unservable_disabled_is_false():
    """Disabled DHCP -> False regardless of addresses."""
    # GIVEN DHCP disabled with no readable addresses
    state = converged(machine_ipv4_addresses=frozenset[str]())
    # THEN the gate does not fire
    assert dhcp_unservable(state, INTENT) is False


def test_in_pool_subnet_inside():
    """An address inside the pool subnet returns True."""
    # GIVEN an address inside the pool subnet
    # THEN it is in the subnet
    assert in_pool_subnet("192.168.1.5", DHCP_POOL) is True


def test_in_pool_subnet_outside():
    """An address outside the pool subnet returns False."""
    # GIVEN an address outside the pool subnet
    # THEN it is not in the subnet
    assert in_pool_subnet("10.0.0.1", DHCP_POOL) is False


def test_in_pool_subnet_malformed_returns_false():
    """Malformed pool values return False (safety net)."""
    # GIVEN a malformed pool
    bad_pool = DhcpPool(start="bad", end="bad", router="bad", netmask="bad")
    # THEN no address is in it
    assert in_pool_subnet("192.168.1.5", bad_pool) is False


def test_dhcp_unservable_reason_names_the_pool():
    """The reason message names the pool range and netmask."""
    # GIVEN a machine with no address in the pool subnet
    state = converged(machine_ipv4_addresses=frozenset[str]({"10.0.0.1"}))
    # WHEN the reason is computed
    reason = dhcp_unservable_reason(state, DHCP_INTENT)
    # THEN it names the pool and points at snap-constraints
    assert "192.168.1.10-192.168.1.50/255.255.255.0" in reason
    assert "snap-constraints" in reason


def test_dhcp_unservable_reason_names_unreadable_addresses():
    """The reason names the failed read, not a missing match."""
    # GIVEN a machine whose addresses could not be read
    state = converged(machine_ipv4_addresses=None)
    # WHEN the reason is computed
    reason = dhcp_unservable_reason(state, DHCP_INTENT)
    # THEN it names the failed read
    assert "could not be read" in reason


def test_dhcp_does_not_appear_in_bootstrap():
    """DHCP not in bootstrap: deferred to first converge."""
    # GIVEN a machine with no snap and DHCP enabled in intent
    outcomes = compute(SnapAbsent(), DHCP_INTENT)
    # THEN no bootstrap step touches a DHCP key
    dhcp_keys = {"dhcp.start", "dhcp.end", "dhcp.router", "dhcp.netmask", "dhcp.active"}
    for o in outcomes:
        if isinstance(o, SetFTLConfig):
            for k, _ in o.config:
                assert k not in dhcp_keys


# -- dhcp_port_blocked (pure). -----------------------------------------


def test_dhcp_port_blocked_when_enabled_and_port_taken():
    """Enabled + not active + 67 taken → True."""
    # GIVEN DHCP enabled in intent, not yet active, and 67/udp held
    state = converged(dhcp_active=False, port67_free=False)
    # THEN the gate fires
    assert dhcp_port_blocked(state, DHCP_INTENT) is True


def test_dhcp_port_blocked_false_when_already_active():
    """Active + FTL up + 67 taken → False (FTL holds the port)."""
    # GIVEN DHCP already active with FTL up and 67/udp held
    state = converged(dhcp_active=True, ftl_active=True, port67_free=False)
    # THEN the gate does not fire — the listener is the daemon's own
    assert dhcp_port_blocked(state, DHCP_INTENT) is False


def test_dhcp_port_blocked_fires_when_active_but_ftl_down():
    """Active + FTL down + 67 taken → True (someone else holds it).

    The exemption keys on the daemon owning the listener, not on the
    config key: after a reboot where another service won 67,
    ``dhcp.active`` is still true but FTL is down, so the port holder
    is not FTL and the gate must fire with the port remedy.
    """
    # GIVEN DHCP configured active but FTL down, with 67/udp held
    state = converged(dhcp_active=True, ftl_active=False, port67_free=False)
    # THEN the gate fires — the config key alone is not evidence FTL
    # bound the port
    assert dhcp_port_blocked(state, DHCP_INTENT) is True


def test_dhcp_port_blocked_false_when_port_free():
    """Enabled + not active + 67 free → False."""
    # GIVEN DHCP enabled in intent, not yet active, and 67/udp free
    state = converged(dhcp_active=False, port67_free=True)
    # THEN the gate does not fire
    assert dhcp_port_blocked(state, DHCP_INTENT) is False


def test_dhcp_port_blocked_fires_when_ftl_up_but_port_free():
    """Active + FTL up + 67 free → True (FTL never bound the port).

    The inverse of the exemption: FTL being up is not evidence it
    serves DHCP — the port must be taken for the daemon to hold it.
    """
    # GIVEN DHCP active with FTL up but 67/udp free
    state = converged(dhcp_active=True, ftl_active=True, port67_free=True)
    # THEN the gate fires — FTL is not demonstrably serving
    assert dhcp_port_blocked(state, DHCP_INTENT) is True


def test_dhcp_port_blocked_false_when_ftl_down_and_port_free():
    """Active + FTL down + 67 free → False (no port conflict)."""
    # GIVEN DHCP active but FTL down with 67/udp free
    state = converged(dhcp_active=True, ftl_active=False, port67_free=True)
    # THEN the gate does not fire — StartFTL owns that state
    assert dhcp_port_blocked(state, DHCP_INTENT) is False


def test_dhcp_port_blocked_fires_when_ftl_down_and_not_active_and_port_taken():
    """Not active + FTL down + 67 taken → True (no daemon to hold it).

    The first-enable case with the daemon down: FTL cannot be the
    port holder, so enabling would crash-loop it, and the gate must
    fire with the port remedy rather than let StartFTL push first.
    """
    # GIVEN DHCP enabled in intent, not yet active, FTL down, 67 held
    state = converged(dhcp_active=False, ftl_active=False, port67_free=False)
    # THEN the gate fires — nothing demonstrably serves DHCP
    assert dhcp_port_blocked(state, DHCP_INTENT) is True


def test_dhcp_port_blocked_false_when_ftl_down_and_not_active_and_port_free():
    """Not active + FTL down + 67 free → False (StartFTL owns it)."""
    # GIVEN DHCP enabled in intent, not yet active, FTL down, 67 free
    state = converged(dhcp_active=False, ftl_active=False, port67_free=True)
    # THEN the gate does not fire — the daemon is down, not conflicted
    assert dhcp_port_blocked(state, DHCP_INTENT) is False


def test_dhcp_port_blocked_false_when_disabled():
    """Disabled DHCP → False regardless of the port."""
    # GIVEN DHCP disabled with 67/udp held
    state = converged(dhcp_active=False, port67_free=False)
    # THEN the gate does not fire
    assert dhcp_port_blocked(state, INTENT) is False


def test_dhcp_port_blocked_skips_dhcp_steps():
    """Enabled + port taken → no DHCP steps even though pool drifted."""
    # GIVEN DHCP enabled in intent, not yet active, and 67/udp held
    state = converged(
        dhcp_active=False,
        dhcp_pool=None,
        port67_free=False,
        machine_ipv4_addresses=frozenset[str]({"192.168.1.5"}),
    )

    # WHEN the plan is computed with DHCP enabled
    outcomes = compute(state, DHCP_INTENT)

    # THEN no DHCP step is emitted — enabling would crash-loop FTL
    dhcp_keys = {"dhcp.start", "dhcp.end", "dhcp.router", "dhcp.netmask", "dhcp.active"}
    for o in outcomes:
        if isinstance(o, SetFTLConfig):
            for k, _ in o.config:
                assert k not in dhcp_keys


def test_dhcp_port_blocked_reason_names_the_remedy():
    """The conflict reason names the port and the working remedy."""
    # GIVEN DHCP enabled in intent with 67/udp held by another service
    state = converged(dhcp_active=False, port67_free=False)
    # WHEN the reason is computed
    reason = dhcp_port_blocked_reason(state)
    # THEN it names the port and the remedy that works with FTL down
    assert "67/udp" in reason
    assert "stop the other service" in reason
    assert "dhcp-enabled=false" not in reason


def test_dhcp_port_blocked_reason_names_the_unbound_daemon():
    """The not-serving reason points at FTL's own logs."""
    # GIVEN FTL up with DHCP active but 67/udp free
    state = converged(dhcp_active=True, ftl_active=True, port67_free=True)
    # WHEN the reason is computed
    reason = dhcp_port_blocked_reason(state)
    # THEN it names the unbound daemon, not a port conflict
    assert "not holding 67/udp" in reason
    assert "snap logs pihole" in reason


# -- Status decisions. -------------------------------------------------


def test_no_intent_without_a_failure_waits_for_the_password():
    # GIVEN no intent and no pushed failure
    # WHEN the status is decided
    report = status_without_intent(None)

    # THEN the unit is Maintenance, and no diagnostic runs
    assert report == Report(statuses=(Maintenance("generating the admin password"),))


def test_no_intent_reports_the_pushed_failure():
    # GIVEN no intent and a pushed failure
    failure = Blocked("the secret still holds something else")

    # WHEN the status is decided
    report = status_without_intent(failure)

    # THEN the failure is the only status
    assert report == Report(statuses=(failure,))


def test_dhcp_gates_come_before_the_pushed_failure():
    # GIVEN DHCP enabled with both gates firing and a pushed failure
    state = converged(
        dhcp_active=False,
        dhcp_pool=None,
        port67_free=False,
        machine_ipv4_addresses=frozenset({"10.0.0.1"}),
    )
    failure = Blocked("pushed failure")

    # WHEN the status is decided
    report = status_plan(state, DHCP_INTENT, failure)

    # THEN both gates precede the failure, in gate order
    assert report == Report(
        statuses=(
            Blocked(dhcp_unservable_reason(state, DHCP_INTENT)),
            Blocked(dhcp_port_blocked_reason(state)),
            failure,
        )
    )


def test_a_pushed_failure_stops_the_plan():
    # GIVEN a converged machine and a pushed failure
    failure = Blocked("pushed failure")

    # WHEN the status is decided
    report = status_plan(converged(), INTENT, failure)

    # THEN no machine status follows, and no diagnostic runs
    assert report == Report(statuses=(failure,))


def test_a_config_write_in_this_hook_returns_report():
    # GIVEN a converged machine after a config write in this hook
    # WHEN the status is decided
    report = status_plan(converged(), INTENT, None, config_write_applied=True)

    # THEN snap-check is deferred rather than racing the restart
    assert report == Report(statuses=(Active(),))


def test_a_config_write_does_not_overrule_a_pushed_failure():
    # GIVEN a converged machine, a config write, and a pushed failure
    failure = Blocked("pushed failure")

    # WHEN the status is decided
    report = status_plan(converged(), INTENT, failure, config_write_applied=True)

    # THEN the pushed failure still wins
    assert report == Report(statuses=(failure,))


def test_an_absent_snap_is_maintenance_without_a_diagnostic():
    # GIVEN a machine with no snap
    # WHEN the status is decided
    report = status_plan(SnapAbsent(), INTENT, None)

    # THEN it is installing Maintenance, and snap-check is not run
    assert report == Report(statuses=(Maintenance(f"installing the {SNAP_NAME} snap"),))


def test_a_password_problem_while_ftl_is_active_blocks_then_diagnoses():
    # GIVEN a serving daemon with an empty pwhash
    state = converged(admin_password=PasswordUnset())
    problem = password_problem(PasswordUnset())
    assert problem is not None

    # WHEN the status is decided
    report = status_plan(state, INTENT, None)

    # THEN the password problem is Blocked, and snap-check still runs
    assert report == ReportThenDiagnose(statuses=(Blocked(problem),))


def test_a_stopped_daemon_is_maintenance_without_a_diagnostic():
    # GIVEN an installed machine whose daemon is down
    state = converged(ftl_enabled=False, ftl_active=False, api_ready=False)

    # WHEN the status is decided
    report = status_plan(state, INTENT, None)

    # THEN it is starting Maintenance, and snap-check is not run
    assert report == Report(statuses=(Maintenance("starting the Pi-hole FTL daemon"),))


def test_a_running_daemon_without_an_api_blocks_then_diagnoses():
    # GIVEN a daemon that is active while its API is not answering
    state = converged(api_ready=False)

    # WHEN the status is decided
    report = status_plan(state, INTENT, None)

    # THEN it is Blocked, and snap-check still runs
    assert report == ReportThenDiagnose(
        statuses=(
            Blocked(
                "FTL is running but its HTTP API on port 80 is not answering; "
                "check the webserver lines in FTL.log on the machine"
            ),
        )
    )


def test_a_converged_machine_is_active_then_diagnoses():
    # GIVEN a converged machine with no config write in this hook
    # WHEN the status is decided
    report = status_plan(converged(), INTENT, None, config_write_applied=False)

    # THEN it is Active, and snap-check runs
    assert report == ReportThenDiagnose(statuses=(Active(),))


# -- Stage 9 follow-up: unmanaged local domain status. -----------------

UNMANAGED_DOMAIN_NOTE = (
    'local DNS domain "pepito.lan" is set on the unit but not managed '
    "(local-domain is empty); set local-domain to manage this key, or "
    "local-domain=lan to restore FTL's default"
)

UNMANAGED_DISABLED_NOTE = (
    "local DNS domain is disabled on the unit but not managed "
    "(local-domain is empty); this option cannot disable a domain, and "
    "local-domain=lan restores FTL's default"
)


def test_unmanaged_non_default_local_domain_reports_active_message():
    # GIVEN an unmanaged intent and a non-default observed domain
    state = converged(local_domain="pepito.lan")

    # WHEN the status is decided
    report = status_plan(state, INTENT, None)

    # THEN the Active status carries the message naming both remedies
    assert report == ReportThenDiagnose(statuses=(Active(message=UNMANAGED_DOMAIN_NOTE),))


def test_unmanaged_disabled_local_domain_reports_active_message():
    # GIVEN an unmanaged intent and a disabled observed domain
    state = converged(local_domain="")

    # WHEN the status is decided
    report = status_plan(state, INTENT, None)

    # THEN the Active status says the option cannot disable a domain
    assert report == ReportThenDiagnose(statuses=(Active(message=UNMANAGED_DISABLED_NOTE),))


def test_unmanaged_default_local_domain_is_plain_active():
    # GIVEN an unmanaged intent and FTL's default domain observed
    state = converged(local_domain="lan")

    # WHEN the status is decided
    report = status_plan(state, INTENT, None)

    # THEN it is plain Active with no message
    assert report == ReportThenDiagnose(statuses=(Active(),))


def test_unmanaged_unknown_local_domain_is_plain_active():
    # GIVEN an unmanaged intent and an unreadable observed domain
    state = converged(local_domain=None)

    # WHEN the status is decided
    report = status_plan(state, INTENT, None)

    # THEN it is plain Active with no message
    assert report == ReportThenDiagnose(statuses=(Active(),))


def test_managed_local_domain_never_reports_the_note():
    # GIVEN an intent that manages a domain, even a different one
    intent = PiholeIntent(admin_password=PASSWORD, local_domain="home.arpa")
    state = converged(local_domain="pepito.lan")

    # WHEN the status is decided
    report = status_plan(state, intent, None)

    # THEN the note does not appear
    assert report == ReportThenDiagnose(statuses=(Active(),))


def test_unmanaged_local_domain_note_yields_to_pushed_failure():
    # GIVEN an unmanaged non-default domain and a pushed failure
    state = converged(local_domain="pepito.lan")
    failure = Blocked("pushed failure")

    # WHEN the status is decided
    report = status_plan(state, INTENT, failure)

    # THEN the plan carries only the Blocked failure
    assert report == Report(statuses=(failure,))


def test_unmanaged_local_domain_note_yields_to_maintenance():
    # GIVEN an unmanaged non-default domain while FTL is down
    state = converged(local_domain="pepito.lan", ftl_enabled=False, ftl_active=False)

    # WHEN the status is decided
    report = status_plan(state, INTENT, None)

    # THEN Maintenance wins over the note
    assert report == Report(statuses=(Maintenance("starting the Pi-hole FTL daemon"),))


def test_unmanaged_local_domain_note_yields_to_blocked_status():
    # GIVEN an unmanaged non-default domain while the API is down
    state = converged(local_domain="pepito.lan", api_ready=False)

    # WHEN the status is decided
    report = status_plan(state, INTENT, None)

    # THEN Blocked wins over the note
    assert report == ReportThenDiagnose(
        statuses=(
            Blocked(
                "FTL is running but its HTTP API on port 80 is not answering; "
                "check the webserver lines in FTL.log on the machine"
            ),
        )
    )


def test_unmanaged_local_domain_note_follows_dhcp_unservable_blocked():
    # GIVEN unmanaged non-default domain and an unservable DHCP pool
    state = converged(
        local_domain="pepito.lan",
        dhcp_active=False,
        dhcp_pool=None,
        machine_ipv4_addresses=frozenset({"10.0.0.1"}),
    )

    # WHEN the status is decided
    report = status_plan(state, DHCP_INTENT, None)

    # THEN the DHCP Blocked precedes the Active note
    assert report == ReportThenDiagnose(
        statuses=(
            Blocked(dhcp_unservable_reason(state, DHCP_INTENT)),
            Active(message=UNMANAGED_DOMAIN_NOTE),
        )
    )


def test_unmanaged_local_domain_note_follows_dhcp_port_blocked():
    # GIVEN unmanaged non-default domain and 67/udp taken, FTL up
    state = converged(
        local_domain="pepito.lan",
        dhcp_active=False,
        dhcp_pool=DHCP_POOL,
        port67_free=False,
        machine_ipv4_addresses=frozenset({"192.168.1.5"}),
    )

    # WHEN the status is decided
    report = status_plan(state, DHCP_INTENT, None)

    # THEN the DHCP port Blocked precedes the Active note
    assert report == ReportThenDiagnose(
        statuses=(
            Blocked(dhcp_port_blocked_reason(state)),
            Active(message=UNMANAGED_DOMAIN_NOTE),
        )
    )


def test_unmanaged_local_domain_note_follows_tls_provider_error():
    # GIVEN unmanaged non-default domain and a TLS provider error
    intent = PiholeIntent(
        admin_password=PASSWORD,
        tls=TLSPending(provider_error="provider denied"),
    )
    state = converged(local_domain="pepito.lan")

    # WHEN the status is decided
    report = status_plan(state, intent, None)

    # THEN the TLS Blocked precedes the Active note
    assert report == ReportThenDiagnose(
        statuses=(
            Blocked("provider denied"),
            Active(message=UNMANAGED_DOMAIN_NOTE),
        )
    )


def test_unmanaged_local_domain_note_follows_tls_maintenance():
    # GIVEN unmanaged non-default domain and a pending TLS certificate
    intent = PiholeIntent(admin_password=PASSWORD, tls=TLSPending())
    state = converged(local_domain="pepito.lan")

    # WHEN the status is decided
    report = status_plan(state, intent, None)

    # THEN the TLS Maintenance precedes the Active note
    assert report == ReportThenDiagnose(
        statuses=(
            Maintenance("waiting for a TLS certificate from the certificates provider"),
            Active(message=UNMANAGED_DOMAIN_NOTE),
        )
    )


def test_unmanaged_local_domain_note_keeps_diagnose_running():
    # GIVEN an unmanaged non-default domain on an otherwise active unit
    state = converged(local_domain="pepito.lan")

    # WHEN the status is decided
    report = status_plan(state, INTENT, None)

    # THEN the note decorates Active and snap-check still runs
    assert report == ReportThenDiagnose(statuses=(Active(message=UNMANAGED_DOMAIN_NOTE),))


# -- Stage 9: unmanaged local-dns-records status note. -----------------

UNMANAGED_RECORDS_NOTE = (
    "local DNS records are set on the unit but not managed "
    "(local-dns-records is empty); setting local-dns-records replaces all "
    "records on the unit; include any records you want to keep, or set "
    "local-dns-records=[] to remove them"
)


def test_unmanaged_local_dns_records_reports_active_message():
    # GIVEN an unmanaged intent and a unit holding records
    state = converged(dns_hosts=(RECORD,))

    # WHEN the status is decided
    report = status_plan(state, INTENT, None)

    # THEN the Active status carries the records note
    assert report == ReportThenDiagnose(statuses=(Active(message=UNMANAGED_RECORDS_NOTE),))


def test_unmanaged_empty_local_dns_records_is_plain_active():
    # GIVEN an unmanaged intent and a unit holding no records
    state = converged(dns_hosts=())

    # WHEN the status is decided
    report = status_plan(state, INTENT, None)

    # THEN it is plain Active with no note
    assert report == ReportThenDiagnose(statuses=(Active(),))


def test_unmanaged_unknown_local_dns_records_is_plain_active():
    # GIVEN an unmanaged intent and unreadable dns.hosts
    state = converged(dns_hosts=None)

    # WHEN the status is decided
    report = status_plan(state, INTENT, None)

    # THEN it is plain Active with no note
    assert report == ReportThenDiagnose(statuses=(Active(),))


def test_managed_local_dns_records_never_reports_the_note():
    # GIVEN an intent that manages records, even a different list
    intent = PiholeIntent(
        admin_password=PASSWORD,
        local_dns_records=(OTHER_RECORD,),
    )
    state = converged(dns_hosts=(RECORD,))

    # WHEN the status is decided
    report = status_plan(state, intent, None)

    # THEN the records note does not appear
    assert report == ReportThenDiagnose(statuses=(Active(),))


def test_managed_empty_local_dns_records_never_reports_the_note():
    # GIVEN an empty managed intent and records on the unit
    intent = PiholeIntent(admin_password=PASSWORD, local_dns_records=())
    state = converged(dns_hosts=(RECORD,))

    # WHEN the status is decided
    report = status_plan(state, intent, None)

    # THEN the unmanaged records note does not appear
    assert report == ReportThenDiagnose(statuses=(Active(),))


UNMANAGED_FORWARDING_NOTE = (
    "conditional forwarding entries are set on the unit but not managed "
    "(conditional-forwarding is empty); setting conditional-forwarding "
    "replaces them all, so include any you want to keep, or set "
    "conditional-forwarding=[] to remove them"
)


def test_unmanaged_conditional_forwarding_reports_active_message():
    # GIVEN an unmanaged intent and a unit holding forwarding entries
    state = converged(rev_servers=(FORWARDING_ENTRY,))

    # WHEN the status is decided
    report = status_plan(state, INTENT, None)

    # THEN the Active status carries the forwarding note
    assert report == ReportThenDiagnose(statuses=(Active(message=UNMANAGED_FORWARDING_NOTE),))


def test_unmanaged_empty_conditional_forwarding_is_plain_active():
    # GIVEN an unmanaged intent and a unit holding no forwarding entries
    state = converged(rev_servers=())

    # WHEN the status is decided
    report = status_plan(state, INTENT, None)

    # THEN it is plain Active with no note
    assert report == ReportThenDiagnose(statuses=(Active(),))


def test_unmanaged_unknown_conditional_forwarding_is_plain_active():
    # GIVEN an unmanaged intent and unreadable dns.revServers
    state = converged(rev_servers=None)

    # WHEN the status is decided
    report = status_plan(state, INTENT, None)

    # THEN it is plain Active with no note
    assert report == ReportThenDiagnose(statuses=(Active(),))


def test_managed_conditional_forwarding_never_reports_the_note():
    # GIVEN an intent that manages forwarding, even a different list
    intent = PiholeIntent(
        admin_password=PASSWORD,
        conditional_forwarding=(OTHER_FORWARDING_ENTRY,),
    )
    state = converged(rev_servers=(FORWARDING_ENTRY,))

    # WHEN the status is decided
    report = status_plan(state, intent, None)

    # THEN the forwarding note does not appear
    assert report == ReportThenDiagnose(statuses=(Active(),))


def test_managed_empty_conditional_forwarding_never_reports_the_note():
    # GIVEN an empty managed intent and entries on the unit
    intent = PiholeIntent(admin_password=PASSWORD, conditional_forwarding=())
    state = converged(rev_servers=(FORWARDING_ENTRY,))

    # WHEN the status is decided
    report = status_plan(state, intent, None)

    # THEN the unmanaged forwarding note does not appear
    assert report == ReportThenDiagnose(statuses=(Active(),))


def test_unmanaged_conditional_forwarding_note_yields_to_maintenance():
    # GIVEN unmanaged forwarding while FTL is down
    state = converged(rev_servers=(FORWARDING_ENTRY,), ftl_enabled=False, ftl_active=False)

    # WHEN the status is decided
    report = status_plan(state, INTENT, None)

    # THEN Maintenance wins over the note
    assert report == Report(statuses=(Maintenance("starting the Pi-hole FTL daemon"),))


def test_unmanaged_conditional_forwarding_note_yields_to_blocked():
    # GIVEN unmanaged forwarding while the API is down
    state = converged(rev_servers=(FORWARDING_ENTRY,), api_ready=False)

    # WHEN the status is decided
    report = status_plan(state, INTENT, None)

    # THEN Blocked wins over the note
    assert report == ReportThenDiagnose(
        statuses=(
            Blocked(
                "FTL is running but its HTTP API on port 80 is not answering; "
                "check the webserver lines in FTL.log on the machine"
            ),
        )
    )


UNMANAGED_RESERVATIONS_NOTE = (
    "DHCP reservations are set on the unit but not managed "
    "(dhcp-reservations is empty); setting dhcp-reservations replaces them all, "
    "so include any you want to keep, or set dhcp-reservations=[] to remove them"
)


def test_unmanaged_dhcp_reservations_reports_active_message():
    # GIVEN an unmanaged intent and a unit holding reservations
    state = converged(dhcp_hosts=(RESERVATION,))

    # WHEN the status is decided
    report = status_plan(state, INTENT, None)

    # THEN the Active status carries the reservations note
    assert report == ReportThenDiagnose(statuses=(Active(message=UNMANAGED_RESERVATIONS_NOTE),))


def test_unmanaged_empty_dhcp_reservations_is_plain_active():
    # GIVEN an unmanaged intent and a unit holding no reservations
    state = converged(dhcp_hosts=())

    # WHEN the status is decided
    report = status_plan(state, INTENT, None)

    # THEN it is plain Active with no note
    assert report == ReportThenDiagnose(statuses=(Active(),))


def test_unmanaged_unknown_dhcp_reservations_is_plain_active():
    # GIVEN an unmanaged intent and unreadable dhcp.hosts
    state = converged(dhcp_hosts=None)

    # WHEN the status is decided
    report = status_plan(state, INTENT, None)

    # THEN it is plain Active with no note
    assert report == ReportThenDiagnose(statuses=(Active(),))


def test_managed_dhcp_reservations_never_reports_the_note():
    # GIVEN an intent that manages reservations, even a different list
    intent = PiholeIntent(
        admin_password=PASSWORD,
        dhcp_reservations=(OTHER_RESERVATION,),
    )
    state = converged(dhcp_hosts=(RESERVATION,))

    # WHEN the status is decided
    report = status_plan(state, intent, None)

    # THEN the reservations note does not appear
    assert report == ReportThenDiagnose(statuses=(Active(),))


def test_managed_empty_dhcp_reservations_never_reports_the_note():
    # GIVEN an empty managed intent and reservations on the unit
    intent = PiholeIntent(admin_password=PASSWORD, dhcp_reservations=())
    state = converged(dhcp_hosts=(RESERVATION,))

    # WHEN the status is decided
    report = status_plan(state, intent, None)

    # THEN the unmanaged reservations note does not appear
    assert report == ReportThenDiagnose(statuses=(Active(),))


def test_unmanaged_dhcp_reservations_note_yields_to_maintenance():
    # GIVEN unmanaged reservations while FTL is down
    state = converged(dhcp_hosts=(RESERVATION,), ftl_enabled=False, ftl_active=False)

    # WHEN the status is decided
    report = status_plan(state, INTENT, None)

    # THEN Maintenance wins over the note
    assert report == Report(statuses=(Maintenance("starting the Pi-hole FTL daemon"),))


def test_unmanaged_dhcp_reservations_note_yields_to_blocked():
    # GIVEN unmanaged reservations while the API is down
    state = converged(dhcp_hosts=(RESERVATION,), api_ready=False)

    # WHEN the status is decided
    report = status_plan(state, INTENT, None)

    # THEN Blocked wins over the note
    assert report == ReportThenDiagnose(
        statuses=(
            Blocked(
                "FTL is running but its HTTP API on port 80 is not answering; "
                "check the webserver lines in FTL.log on the machine"
            ),
        )
    )


UNMANAGED_CNAMES_NOTE = (
    "local CNAME records are set on the unit but not managed "
    "(local-cnames is empty); setting local-cnames replaces them all, "
    "so include any you want to keep, or set local-cnames=[] to remove them"
)


def test_unmanaged_local_cnames_reports_active_message():
    # GIVEN an unmanaged intent and a unit holding CNAME records
    state = converged(cname_records=(CNAME,))

    # WHEN the status is decided
    report = status_plan(state, INTENT, None)

    # THEN the Active status carries the CNAME note
    assert report == ReportThenDiagnose(statuses=(Active(message=UNMANAGED_CNAMES_NOTE),))


def test_unmanaged_empty_local_cnames_is_plain_active():
    # GIVEN an unmanaged intent and a unit holding no CNAME records
    state = converged(cname_records=())

    # WHEN the status is decided
    report = status_plan(state, INTENT, None)

    # THEN it is plain Active with no note
    assert report == ReportThenDiagnose(statuses=(Active(),))


def test_unmanaged_unknown_local_cnames_is_plain_active():
    # GIVEN an unmanaged intent and unreadable dns.cnameRecords
    state = converged(cname_records=None)

    # WHEN the status is decided
    report = status_plan(state, INTENT, None)

    # THEN it is plain Active with no note
    assert report == ReportThenDiagnose(statuses=(Active(),))


def test_managed_local_cnames_never_reports_the_note():
    # GIVEN an intent that manages CNAME records, even a different list
    intent = PiholeIntent(
        admin_password=PASSWORD,
        local_cnames=(OTHER_CNAME,),
    )
    state = converged(cname_records=(CNAME,))

    # WHEN the status is decided
    report = status_plan(state, intent, None)

    # THEN the CNAME note does not appear
    assert report == ReportThenDiagnose(statuses=(Active(),))


def test_managed_empty_local_cnames_never_reports_the_note():
    # GIVEN an empty managed intent and CNAME records on the unit
    intent = PiholeIntent(admin_password=PASSWORD, local_cnames=())
    state = converged(cname_records=(CNAME,))

    # WHEN the status is decided
    report = status_plan(state, intent, None)

    # THEN the unmanaged CNAME note does not appear
    assert report == ReportThenDiagnose(statuses=(Active(),))


def test_unmanaged_local_cnames_note_yields_to_maintenance():
    # GIVEN unmanaged CNAME records while FTL is down
    state = converged(cname_records=(CNAME,), ftl_enabled=False, ftl_active=False)

    # WHEN the status is decided
    report = status_plan(state, INTENT, None)

    # THEN Maintenance wins over the note
    assert report == Report(statuses=(Maintenance("starting the Pi-hole FTL daemon"),))


def test_unmanaged_local_cnames_note_yields_to_blocked():
    # GIVEN unmanaged CNAME records while the API is down
    state = converged(cname_records=(CNAME,), api_ready=False)

    # WHEN the status is decided
    report = status_plan(state, INTENT, None)

    # THEN Blocked wins over the note
    assert report == ReportThenDiagnose(
        statuses=(
            Blocked(
                "FTL is running but its HTTP API on port 80 is not answering; "
                "check the webserver lines in FTL.log on the machine"
            ),
        )
    )


def test_unmanaged_notes_compose_deterministically():
    # GIVEN every unmanaged note present
    state = converged(
        local_domain="pepito.lan",
        dns_hosts=(RECORD,),
        rev_servers=(FORWARDING_ENTRY,),
        dhcp_hosts=(RESERVATION,),
        cname_records=(CNAME,),
    )

    # WHEN the status is decided
    report = status_plan(state, INTENT, None)

    # THEN the notes join with "; "
    assert report == ReportThenDiagnose(
        statuses=(
            Active(
                message=(
                    f"{UNMANAGED_DOMAIN_NOTE}; {UNMANAGED_RECORDS_NOTE}; "
                    f"{UNMANAGED_FORWARDING_NOTE}; {UNMANAGED_RESERVATIONS_NOTE}; "
                    f"{UNMANAGED_CNAMES_NOTE}"
                )
            ),
        )
    )


def test_unmanaged_local_dns_records_note_yields_to_maintenance():
    # GIVEN unmanaged records while FTL is down
    state = converged(dns_hosts=(RECORD,), ftl_enabled=False, ftl_active=False)

    # WHEN the status is decided
    report = status_plan(state, INTENT, None)

    # THEN Maintenance wins over the note
    assert report == Report(statuses=(Maintenance("starting the Pi-hole FTL daemon"),))


def test_unmanaged_local_dns_records_note_yields_to_blocked():
    # GIVEN unmanaged records while the API is down
    state = converged(dns_hosts=(RECORD,), api_ready=False)

    # WHEN the status is decided
    report = status_plan(state, INTENT, None)

    # THEN Blocked wins over the note
    assert report == ReportThenDiagnose(
        statuses=(
            Blocked(
                "FTL is running but its HTTP API on port 80 is not answering; "
                "check the webserver lines in FTL.log on the machine"
            ),
        )
    )


def test_snap_check_ok_adds_nothing():
    # GIVEN snap-check exit 0
    # WHEN it is mapped
    # THEN there is no status to add
    assert snap_check_status(SnapCheckOk()) is None


def test_snap_check_config_error_names_the_fail_lines():
    # GIVEN snap-check exit 1 with a banner and a [FAIL] line
    result = SnapCheckConfigError(
        output="Pi-hole System Diagnostics\n\n[FAIL] network-bind (Disconnected)\n"
    )

    # WHEN it is mapped
    # THEN the [FAIL] line is the message, never the banner
    assert snap_check_status(result) == Blocked(
        "[FAIL] network-bind (Disconnected); run the snap-check action for the full output"
    )


def test_snap_check_config_error_without_fail_lines_names_the_exit_code():
    # GIVEN snap-check exit 1 with no [FAIL] line
    result = SnapCheckConfigError(output="Pi-hole System Diagnostics\n")

    # WHEN it is mapped
    # THEN the message falls back to the exit code
    assert snap_check_status(result) == Blocked(
        "snap-check exit 1; run the snap-check action for the full output"
    )


def test_snap_check_runtime_error_names_the_free_port_action():
    # GIVEN snap-check exit 2
    result = SnapCheckRuntimeError(output="port 53 conflict")

    # WHEN it is mapped
    # THEN the message names the remedy and carries the output
    assert snap_check_status(result) == Blocked(
        "port conflict detected by snap-check: port 53 conflict; run the free-port-53 action"
    )


@pytest.mark.parametrize(
    ("password", "expected"),
    [
        (PasswordUnset(), "no admin password is set"),
        (PasswordRejected(), "Pi-hole rejects the password"),
        (PasswordAccepted(), None),
        (PasswordUnverified(), None),
    ],
    ids=["unset", "rejected", "accepted", "unverified"],
)
def test_password_problem_names_only_the_actionable_cases(
    password: AdminPasswordState, expected: str | None
):
    # GIVEN a measured password state
    # WHEN the problem is named
    problem = password_problem(password)

    # THEN only the actionable cases produce a message
    if expected is None:
        assert problem is None
    else:
        assert problem is not None
        assert expected in problem


# -- Stage 8: TLS certificates. ----------------------------------------

LEAF = "-----BEGIN CERTIFICATE-----\nleaf\n-----END CERTIFICATE-----"
CHAIN = "-----BEGIN CERTIFICATE-----\nchain\n-----END CERTIFICATE-----"
KEY = "-----BEGIN PRIVATE KEY-----\nkey\n-----END PRIVATE KEY-----"
TLS_PEM = assemble_tls_pem(LEAF, [CHAIN], KEY)
TLS_DIGEST = pem_digest(TLS_PEM)
CHARM_PATH = TLS_CHARM_PEM_SANDBOX


def test_tls_off_converged_yields_noop():
    """A converged machine with no TLS relation yields Noop."""
    # GIVEN a converged machine with the FTL default cert path and no
    # charm PEM
    state = converged(tls_cert_path=FTL_DEFAULT_TLS_CERT, tls_charm_pem_digest=None)
    intent = PiholeIntent(admin_password=PASSWORD, tls=TLSOff())

    # WHEN the outcome is computed
    outcomes = compute(state, intent)

    # THEN nothing happens
    assert outcomes == (Noop(),)


def test_tls_off_with_charm_path_configured_reverts():
    """TLSOff with the charm path configured reverts to default."""
    # GIVEN a machine where webserver.tls.cert still points at the charm
    # PEM and the file is still on disk
    state = converged(tls_cert_path=CHARM_PATH, tls_charm_pem_digest=TLS_DIGEST)
    intent = PiholeIntent(admin_password=PASSWORD, tls=TLSOff())

    # WHEN the outcome is computed
    outcomes = compute(state, intent)

    # THEN the config is reverted to the FTL default AND the file is
    # removed
    assert (
        SetFTLConfig(config=((TLS_CERT_KEY, FTL_DEFAULT_TLS_CERT),), password=PASSWORD) in outcomes
    )
    assert RemoveTLSCertificate() in outcomes


def test_tls_off_with_charm_path_but_no_file_just_reverts_config():
    """TLSOff with charm path configured but file already gone."""
    # GIVEN a machine where the path is still the charm's but the file
    # was already deleted
    state = converged(tls_cert_path=CHARM_PATH, tls_charm_pem_digest=None)
    intent = PiholeIntent(admin_password=PASSWORD, tls=TLSOff())

    # WHEN the outcome is computed
    outcomes = compute(state, intent)

    # THEN only the config is reverted; no file to remove
    assert (
        SetFTLConfig(config=((TLS_CERT_KEY, FTL_DEFAULT_TLS_CERT),), password=PASSWORD) in outcomes
    )
    assert RemoveTLSCertificate() not in outcomes


def test_tls_pending_yields_noop():
    """TLSPending yields no outcomes while waiting for the provider."""
    # GIVEN a converged machine with no TLS relation yet
    state = converged()
    intent = PiholeIntent(admin_password=PASSWORD, tls=TLSPending())

    # WHEN the outcome is computed
    outcomes = compute(state, intent)

    # THEN nothing happens — the charm is waiting
    assert outcomes == (Noop(),)


def test_tls_ready_first_apply_writes_file_before_patch():
    """The PEM file is written BEFORE the config PATCH.

    The PATCH auto-restarts FTL and must pick up the new file. See
    ADR-0011 §4.4.
    """
    # GIVEN a machine with no TLS configured
    state = converged(tls_cert_path=FTL_DEFAULT_TLS_CERT, tls_charm_pem_digest=None)
    intent = PiholeIntent(admin_password=PASSWORD, tls=TLSReady(pem=TLS_PEM))

    # WHEN the outcome is computed
    outcomes = compute(state, intent)

    # THEN WriteTLSCertificate comes before SetFTLConfig for the cert
    # path, and VerifyServedTLS comes after
    write_idx = _index_of(WriteTLSCertificate, outcomes)
    config_idx = _index_of(SetFTLConfig, outcomes)
    verify_idx = _index_of(VerifyServedTLS, outcomes)
    assert write_idx is not None
    assert config_idx is not None
    assert verify_idx is not None
    assert write_idx < config_idx < verify_idx
    # AND the SetFTLConfig carries the real admin password, not an
    # empty string — every config PATCH authenticates with it
    # (snap-constraints §7.2.8).
    config_outcome = outcomes[config_idx]
    assert isinstance(config_outcome, SetFTLConfig)
    assert config_outcome.password == PASSWORD


def test_tls_ready_converged_yields_noop():
    """A machine already serving the charm certificate yields Noop."""
    # GIVEN a machine where the cert path and file digest already match
    state = converged(tls_cert_path=CHARM_PATH, tls_charm_pem_digest=TLS_DIGEST)
    intent = PiholeIntent(admin_password=PASSWORD, tls=TLSReady(pem=TLS_PEM))

    # WHEN the outcome is computed
    outcomes = compute(state, intent)

    # THEN nothing happens
    assert outcomes == (Noop(),)


def test_tls_content_only_drift_emits_write_and_restart():
    """Content-only drift emits WriteTLSCertificate + RestartFTL.

    No config change, so no automatic restart — the explicit
    restart is needed because there is no hot reload
    (snap-constraints §5.3).
    """
    # GIVEN a machine where the cert path is correct but the file
    # content has changed (renewal)
    old_digest = pem_digest("old pem content\n")
    state = converged(tls_cert_path=CHARM_PATH, tls_charm_pem_digest=old_digest)
    intent = PiholeIntent(admin_password=PASSWORD, tls=TLSReady(pem=TLS_PEM))

    # WHEN the outcome is computed
    outcomes = compute(state, intent)

    # THEN the file is rewritten, FTL is restarted, and the served cert
    # is verified — but no config PATCH (path unchanged)
    assert WriteTLSCertificate(pem=TLS_PEM) in outcomes
    assert (
        RestartFTL(reason="the TLS certificate changed; FTL needs a restart to serve it")
        in outcomes
    )
    assert VerifyServedTLS() in outcomes
    # No SetFTLConfig for the cert path — it already matches
    configs = [o for o in outcomes if isinstance(o, SetFTLConfig)]
    assert not any(TLS_CERT_KEY in dict(c.config) for c in configs)


def test_tls_path_only_drift_emits_config_patch_and_verify():
    """Path drift emits SetFTLConfig + VerifyServedTLS."""
    # GIVEN a machine where the file is already written but the config
    # still points at the default
    state = converged(tls_cert_path=FTL_DEFAULT_TLS_CERT, tls_charm_pem_digest=TLS_DIGEST)
    intent = PiholeIntent(admin_password=PASSWORD, tls=TLSReady(pem=TLS_PEM))

    # WHEN the outcome is computed
    outcomes = compute(state, intent)

    # THEN the config is PATCHed and the served cert verified — no file
    # write needed
    assert WriteTLSCertificate(pem=TLS_PEM) not in outcomes
    assert SetFTLConfig(config=((TLS_CERT_KEY, CHARM_PATH),), password=PASSWORD) in outcomes
    assert VerifyServedTLS() in outcomes


def test_tls_pending_status_is_maintenance():
    """TLSPending produces Maintenance naming the provider."""
    # GIVEN a converged machine with a pending TLS relation
    state = converged()
    intent = PiholeIntent(admin_password=PASSWORD, tls=TLSPending())

    # WHEN the status is decided
    report = status_plan(state, intent, failure=None)

    # THEN the status is Maintenance, not Active
    statuses = report.statuses
    assert any(
        isinstance(s, Maintenance) and "waiting for a TLS certificate" in s.message
        for s in statuses
    )


def test_tls_pending_with_provider_error_is_blocked():
    """TLSPending with a provider error produces Blocked."""
    # GIVEN a converged machine with a denied TLS request
    state = converged()
    error_msg = (
        "TLS certificate request denied by provider 'self-signed-certificates': IP not allowed"
    )
    intent = PiholeIntent(admin_password=PASSWORD, tls=TLSPending(provider_error=error_msg))

    # WHEN the status is decided
    report = status_plan(state, intent, failure=None)

    # THEN the status is Blocked with the provider's message verbatim
    statuses = report.statuses
    assert any(isinstance(s, Blocked) and error_msg in s.message for s in statuses)


def test_tls_pending_without_error_is_maintenance():
    """TLSPending without a provider error produces Maintenance."""
    # GIVEN a converged machine with a pending (not denied) TLS request
    state = converged()
    intent = PiholeIntent(admin_password=PASSWORD, tls=TLSPending())

    # WHEN the status is decided
    report = status_plan(state, intent, failure=None)

    # THEN the status is Maintenance, not Blocked
    statuses = report.statuses
    assert not any(isinstance(s, Blocked) for s in statuses)
    assert any(
        isinstance(s, Maintenance) and "waiting for a TLS certificate" in s.message
        for s in statuses
    )


def test_assemble_tls_pem_order():
    """The PEM assembler puts leaf, chain, and key in that order."""
    pem = assemble_tls_pem(LEAF, [CHAIN], KEY)
    leaf_pos = pem.index("-----BEGIN CERTIFICATE-----")
    chain_pos = pem.index("-----BEGIN CERTIFICATE-----", leaf_pos + 1)
    key_pos = pem.index("-----BEGIN PRIVATE KEY-----")
    assert leaf_pos < chain_pos < key_pos


def test_pem_digest_is_deterministic():
    """The same PEM always produces the same digest."""
    assert pem_digest(TLS_PEM) == pem_digest(TLS_PEM)


def test_pem_digest_differs_for_different_content():
    """Different PEM content produces different digests."""
    other = assemble_tls_pem(
        "-----BEGIN CERTIFICATE-----\nother\n-----END CERTIFICATE-----", [], KEY
    )
    assert pem_digest(TLS_PEM) != pem_digest(other)


def _index_of(outcome_type: type[PiholeOutcome], outcomes: Sequence[PiholeOutcome]) -> int | None:
    """Return the index of the first outcome of the given type."""
    for i, o in enumerate(outcomes):
        if isinstance(o, outcome_type):
            return i
    return None


# -- Stage 6: exporter. See ADR-0008 §2.2. -----------------------------

EXPORTER_REV = EXPORTER_SNAP_REVISIONS["amd64"]


def test_exporter_not_needed_yields_no_exporter_steps():
    """Exporter not needed → no exporter outcomes."""
    # GIVEN a converged machine with exporter_needed=False
    state = converged()
    intent = PiholeIntent(admin_password=PASSWORD, exporter_needed=False)

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN no exporter outcomes are emitted
    exporter_types = frozenset(
        {
            InstallExporterSnap,
            RemoveExporterSnap,
            WriteExporterDropIn,
            RemoveExporterDropIn,
            StartExporter,
            RestartExporter,
            AwaitExporterMetrics,
        }
    )
    for o in outcomes:
        assert not any(isinstance(o, t) for t in exporter_types)


def test_exporter_not_needed_removes_installed_exporter():
    """Exporter installed but not needed → remove it."""
    # GIVEN a machine with the exporter installed and running
    state = converged(
        exporter=ExporterPresent(
            revision=EXPORTER_REV,
            pinned_revision=EXPORTER_REV,
            active=True,
            metrics_ready=True,
        )
    )
    intent = PiholeIntent(admin_password=PASSWORD, exporter_needed=False)

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN the exporter is removed
    assert RemoveExporterSnap() in outcomes
    assert RemoveExporterDropIn() in outcomes


def test_exporter_needed_but_absent_bootstraps():
    """Exporter needed but absent → full install sequence."""
    # GIVEN a machine with no exporter installed
    state = converged()
    intent = PiholeIntent(admin_password=PASSWORD, exporter_needed=True)

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN the full install sequence is emitted in order
    kinds = [type(o) for o in outcomes]
    install_idx = kinds.index(InstallExporterSnap)
    write_idx = kinds.index(WriteExporterDropIn)
    start_idx = kinds.index(StartExporter)
    await_idx = kinds.index(AwaitExporterMetrics)
    assert install_idx < write_idx < start_idx < await_idx


def test_exporter_needed_ftl_not_active_skips():
    """Exporter needed but FTL not active → no exporter steps.

    The exporter connects to the Pi-hole API, so it cannot start
    before FTL is serving.
    """
    # GIVEN a machine with FTL down
    state = converged(ftl_enabled=False, ftl_active=False, api_ready=False)
    intent = PiholeIntent(admin_password=PASSWORD, exporter_needed=True)

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN no exporter outcomes are emitted
    assert InstallExporterSnap() not in outcomes
    assert StartExporter() not in outcomes


def test_exporter_installed_but_not_active_starts():
    """Exporter installed but daemon not active → rewrite + start."""
    # GIVEN a machine with the exporter installed but daemon not running
    state = converged(
        exporter=ExporterPresent(
            revision=EXPORTER_REV,
            pinned_revision=EXPORTER_REV,
            active=False,
            metrics_ready=False,
        )
    )
    intent = PiholeIntent(admin_password=PASSWORD, exporter_needed=True)

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN the drop-in is written and the daemon started
    assert WriteExporterDropIn(password=PASSWORD) in outcomes
    assert StartExporter() in outcomes
    assert AwaitExporterMetrics() in outcomes


def test_exporter_active_but_metrics_not_ready_awaits():
    """Daemon running but metrics not ready → await only."""
    # GIVEN a machine with the exporter running but /metrics not serving
    state = converged(
        exporter=ExporterPresent(
            revision=EXPORTER_REV,
            pinned_revision=EXPORTER_REV,
            active=True,
            metrics_ready=False,
        )
    )
    intent = PiholeIntent(admin_password=PASSWORD, exporter_needed=True)

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN the drop-in is written and AwaitExporterMetrics is emitted
    assert WriteExporterDropIn(password=PASSWORD) in outcomes
    assert AwaitExporterMetrics() in outcomes
    assert StartExporter() not in outcomes


def test_exporter_converged_always_emits_drop_in():
    """Converged exporter always emits WriteExporterDropIn.

    On every reconcile while the exporter is running, the drop-in is
    rewritten — the workload module's write_drop_in is idempotent, so
    only a password rotation actually changes the file. When the
    drop-in matches, no restart is needed (B1).
    """
    # GIVEN a fully converged exporter with drop-in matching
    state = converged(
        exporter=ExporterPresent(
            revision=EXPORTER_REV,
            pinned_revision=EXPORTER_REV,
            active=True,
            metrics_ready=True,
            drop_in_matches=True,
        )
    )
    intent = PiholeIntent(admin_password=PASSWORD, exporter_needed=True)

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN the drop-in is emitted (idempotent), but no
    # install/start/restart/await
    assert WriteExporterDropIn(password=PASSWORD) in outcomes
    assert InstallExporterSnap() not in outcomes
    assert StartExporter() not in outcomes
    assert RestartExporter() not in outcomes
    assert AwaitExporterMetrics() not in outcomes


def test_fetch_reads_exporter_facts_when_installed():
    """When the exporter is installed, all exporter facts are read."""
    # GIVEN a machine with the exporter installed
    facts = FactsStub(
        exporter_rev=EXPORTER_REV,
        exporter_pinned=EXPORTER_REV,
        exporter_active_value=True,
        exporter_metrics=True,
    )

    # WHEN the world is read
    state = fetch(facts, PASSWORD)

    # THEN the exporter state is Present with all facts read
    assert state == converged(
        exporter=ExporterPresent(
            revision=EXPORTER_REV,
            pinned_revision=EXPORTER_REV,
            active=True,
            metrics_ready=True,
            drop_in_matches=True,
        )
    )
    for fact in (
        "exporter_active",
        "exporter_drop_in_matches",
        "exporter_metrics_ready",
        "exporter_pinned_revision",
        "exporter_revision",
    ):
        assert fact in facts.reads


def test_fetch_reads_exporter_absent():
    """When the exporter is absent, only revision is read."""
    # GIVEN a machine with no exporter
    facts = FactsStub(exporter_rev=None)

    # WHEN the world is read
    state = fetch(facts, PASSWORD)

    # THEN the exporter state is Absent, and only revision was probed
    assert state == converged(exporter=ExporterAbsent())
    assert "exporter_revision" in facts.reads
    assert "exporter_active" not in facts.reads
    assert "exporter_metrics_ready" not in facts.reads
    assert "exporter_pinned_revision" not in facts.reads
    assert "exporter_drop_in_matches" not in facts.reads


def test_exporter_revision_is_pinned_per_architecture():
    """The exporter revision map mirrors the Pi-hole snap's."""
    assert exporter_revision_for("x86_64") == EXPORTER_SNAP_REVISIONS["amd64"]
    assert exporter_revision_for("aarch64") == EXPORTER_SNAP_REVISIONS["arm64"]
    assert exporter_revision_for("armv7l") is None


# -- B1: rotation restart regression. ----------------------------------


def test_drop_in_drift_triggers_restart():
    """When the drop-in drifted after a password rotation, a restart.

    This is the B1 fix: the old code emitted only WriteExporterDropIn,
    which left the daemon serving with the stale password because the
    Environment= drop-in is read at process start. Now the pure core
    detects drift via ``drop_in_matches`` and emits a restart.
    """
    # GIVEN a converged exporter whose drop-in no longer matches
    state = converged(
        exporter=ExporterPresent(
            revision=EXPORTER_REV,
            pinned_revision=EXPORTER_REV,
            active=True,
            metrics_ready=True,
            drop_in_matches=False,  # password was rotated
        )
    )
    intent = PiholeIntent(admin_password=PASSWORD, exporter_needed=True)

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN the drop-in is rewritten AND the daemon is restarted
    assert WriteExporterDropIn(password=PASSWORD) in outcomes
    assert RestartExporter() in outcomes
    assert AwaitExporterMetrics() in outcomes
    assert StartExporter() not in outcomes  # not a cold start


# -- S4: exporter revision drift. -------------------------------------


def test_exporter_revision_drift_reinstalls():
    """A mismatched revision emits InstallExporterSnap (S4).

    ADR-0010 applies to every snap the charm owns. When the installed
    revision drifts from the pinned one, the exporter must be
    re-pinned just like the Pi-hole snap.
    """
    # GIVEN an exporter at the wrong revision
    state = converged(
        exporter=ExporterPresent(
            revision="999",  # wrong revision
            pinned_revision=EXPORTER_REV,
            active=True,
            metrics_ready=True,
        )
    )
    intent = PiholeIntent(admin_password=PASSWORD, exporter_needed=True)

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN a re-install is triggered
    assert InstallExporterSnap() in outcomes


def test_exporter_revision_matches_no_reinstall():
    """A matching revision emits no install."""
    # GIVEN the exporter at the correct revision
    state = converged(
        exporter=ExporterPresent(
            revision=EXPORTER_REV,
            pinned_revision=EXPORTER_REV,
            active=True,
            metrics_ready=True,
        )
    )
    intent = PiholeIntent(admin_password=PASSWORD, exporter_needed=True)

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN no re-install is triggered
    assert InstallExporterSnap() not in outcomes


def test_exporter_no_pinned_revision_no_drift():
    """An unpinned architecture is not mistaken for revision drift."""
    # GIVEN an exporter whose architecture has no pin
    state = converged(
        exporter=ExporterPresent(
            revision="7",
            pinned_revision=None,
            active=True,
            metrics_ready=True,
        )
    )
    intent = PiholeIntent(admin_password=PASSWORD, exporter_needed=True)

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN no re-install: None means "not pinned", not "wrong"
    assert InstallExporterSnap() not in outcomes


# -- S9d: drop-in drift + not active → start, not restart. ------------


def test_drop_in_drift_and_not_active_starts_not_restarts():
    """Drop-in drifted but daemon not active → StartExporter.

    When the exporter is down, there is no running process to restart.
    A cold start is correct; the new drop-in will be read on launch.
    """
    # GIVEN an inactive exporter with a drifted drop-in
    state = converged(
        exporter=ExporterPresent(
            revision=EXPORTER_REV,
            pinned_revision=EXPORTER_REV,
            active=False,
            metrics_ready=False,
            drop_in_matches=False,
        )
    )
    intent = PiholeIntent(admin_password=PASSWORD, exporter_needed=True)

    # WHEN the plan is computed
    outcomes = compute(state, intent)

    # THEN a cold start is emitted, not a restart
    assert StartExporter() in outcomes
    assert RestartExporter() not in outcomes


# -- expected_exporter_drop_in helper. ---------------------------------


def test_expected_exporter_drop_in_includes_password():
    """The expected content carries the password as PIHOLE_PASSWORD."""
    content = expected_exporter_drop_in("my-secret")
    assert "PIHOLE_PASSWORD=my-secret" in content
    assert "[Service]" in content
    assert "PIHOLE_HOSTNAME=127.0.0.1" in content
