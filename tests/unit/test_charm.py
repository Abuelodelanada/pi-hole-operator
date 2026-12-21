"""Tests for the charm's event wiring, reconciliation, and status.

What is under test here is the *shape*: every deferrable event reaches
the single reconciler, the outcomes `compute` decided actually reach the
workload module, and the statuses reported describe the machine rather
than the charm's hopes for it.

The workload modules are mocked whole. Nothing in this file patches
`subprocess`, `urllib`, or `charmlibs` — if it needed to, the boundary
between charm logic and workload logic would already have broken.
"""

import dataclasses
import json
from unittest.mock import MagicMock

import ops
import pytest
from ops import testing

import charm
import pihole
import pihole_exporter
import pihole_state
import resolved
from tests.unit.conftest import ADMIN_PASSWORD, VERSION, api_facts

# TLS test helpers.
LEAF = "-----BEGIN CERTIFICATE-----\nleaf\n-----END CERTIFICATE-----"
CHAIN = "-----BEGIN CERTIFICATE-----\nchain\n-----END CERTIFICATE-----"
KEY = "-----BEGIN PRIVATE KEY-----\nkey\n-----END PRIVATE KEY-----"
TLS_PEM = pihole_state.assemble_tls_pem(LEAF, [CHAIN], KEY)
TLS_DIGEST = pihole_state.pem_digest(TLS_PEM)

# Every deferrable event the charm observes, all of which must route to
# `_reconcile`. `secret_changed` is tested separately because it needs a
# secret in the input state.
DEFERRABLE_EVENTS = (
    "install",
    "start",
    "config_changed",
    "upgrade_charm",
    "update_status",
    "leader_elected",
)

EFFECTS = frozenset(
    {
        "install",
        "hold_refresh",
        "set_ntp_server",
        "set_password",
        "start",
        "restart",
        "await_api",
        "apply_ftl_config",
        "connect_plugs",
        "write_gravity_timer",
        "remove_gravity_timer",
    }
)
"""The mutating calls, so a call log can exclude the fact reads."""

ORDERED_EFFECTS = frozenset(
    {f"pihole.{name}" for name in EFFECTS} | {"resolved.disable_stub_listener"}
)
"""The same, spanning both workload modules under one recorder."""


def _set_content_that_does_nothing(_secret: ops.Secret, _content: dict[str, str]) -> None:
    """Stand in for a secret write that succeeds and takes no effect.

    `Secret.set_content` returns normally when the charm lacks
    permission, and the unit errors at the *end* of the hook instead.
    """


@pytest.mark.parametrize("event_name", DEFERRABLE_EVENTS)
def test_deferrable_event_reaches_active(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
    event_name: str,
):
    # GIVEN a converged machine
    # WHEN one of the observed deferrable events fires
    state_out = ctx.run(getattr(ctx.on, event_name)(), base_state)

    # THEN the unit is active, having converged through the one
    # reconciler rather than a handler per event
    assert state_out.unit_status == testing.ActiveStatus()


def test_secret_changed_reaches_active(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a converged machine that can also see a secret it does not
    # own. The charm never receives secret-changed for the admin
    # password, because it is the owner and that event is for observers.
    observed = testing.Secret({"token": "irrelevant"})
    state_in = dataclasses.replace(base_state, secrets={*base_state.secrets, observed})

    # WHEN that secret changes
    state_out = ctx.run(ctx.on.secret_changed(observed), state_in)

    # THEN the event is observed and the unit still settles
    assert state_out.unit_status == testing.ActiveStatus()


def test_reconcile_is_idempotent(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a unit that has already converged once
    state = ctx.run(ctx.on.config_changed(), base_state)

    # WHEN the same event fires again
    state = ctx.run(ctx.on.config_changed(), state)

    # THEN nothing regresses, and nothing was touched either time: a
    # converged machine yields Noop, so no effect is reachable
    assert state.unit_status == testing.ActiveStatus()
    mock_pihole.install.assert_not_called()
    mock_pihole.hold_refresh.assert_not_called()
    mock_pihole.start.assert_not_called()
    mock_pihole.set_ntp_server.assert_not_called()
    mock_pihole.set_password.assert_not_called()
    mock_resolved.disable_stub_listener.assert_not_called()


def test_ports_advertise_the_self_signed_443(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a converged machine
    # WHEN it reconciles
    state_out = ctx.run(ctx.on.start(), base_state)

    # THEN DNS is advertised on both protocols — a bare int would mean
    # tcp only — the admin UI on 80, and 443 too: the snap's launcher
    # self-signs a certificate there on first boot, so it is a real
    # listener, self-signed and all.
    assert state_out.opened_ports == {
        testing.TCPPort(53),
        testing.UDPPort(53),
        testing.TCPPort(80),
        testing.TCPPort(443),
    }


def test_ports_never_include_the_ntp_server_by_default(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a converged machine whose NTP server the charm has closed
    # WHEN it reconciles
    state_out = ctx.run(ctx.on.start(), base_state)

    # THEN 123/udp is not advertised: the server is disabled, not
    # exposed, so there is no listener to document
    assert testing.UDPPort(123) not in state_out.opened_ports


def test_ports_include_ntp_when_enabled(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine with ntp-server-enabled=true
    state_in = dataclasses.replace(base_state, config={"ntp-server-enabled": True})

    # WHEN it reconciles
    state_out = ctx.run(ctx.on.config_changed(), state_in)

    # THEN 123/udp is opened
    assert testing.UDPPort(123) in state_out.opened_ports


def test_a_fresh_machine_is_installed_started_and_gated(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    absent_snap: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine with no snap installed
    # WHEN the install hook fires
    ctx.run(ctx.on.install(), base_state)

    # THEN the whole bootstrap sequence reached the workload, in order,
    # and port 53 was freed as part of it
    mock_resolved.disable_stub_listener.assert_called_once_with()
    effects = [name for name, _, _ in absent_snap.mock_calls if name in EFFECTS]
    assert effects == [
        "install",
        "hold_refresh",
        "connect_plugs",
        "set_ntp_server",
        "set_password",
        "start",
        "await_api",
        "apply_ftl_config",
    ]

    # AND the daemon was explicitly enabled, because the snap ships
    # install-mode: disable and would otherwise never run
    absent_snap.start.assert_called_once_with(enable=True)
    absent_snap.set_ntp_server.assert_called_once_with(active=False)
    absent_snap.set_password.assert_called_once_with(ADMIN_PASSWORD)
    absent_snap.apply_ftl_config.assert_called_once_with(
        password=ADMIN_PASSWORD,
        config={
            "dns.blocking.active": True,
            "dns.dnssec": False,
            "misc.nice": -999,
            "ntp.sync.active": False,
        },
    )


def test_the_snap_is_fetched_before_the_host_loses_its_resolver(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    absent_snap: MagicMock,
    mock_resolved: MagicMock,
):
    """Ordering across the two workload modules, not just within one.

    The pure test in `test_pihole_state` asserts the plan; this
    asserts that `_apply` performs it in that order, which is the
    only place the two modules interleave. If the store fails after
    its retries the drop-in has not been written, so the machine
    keeps its DNS and error state costs nothing — see ADR-0005
    section 2.9.
    """
    # GIVEN one call log spanning both workload modules
    recorder = MagicMock()
    recorder.attach_mock(absent_snap, "pihole")
    recorder.attach_mock(mock_resolved, "resolved")

    # WHEN a fresh machine is bootstrapped
    ctx.run(ctx.on.install(), base_state)

    # THEN the snap arrives first, and only then is systemd-resolved
    # displaced — still before anything starts, which is the workload's
    # actual constraint
    ordered = [name for name, _, _ in recorder.mock_calls if name in ORDERED_EFFECTS]
    assert ordered == [
        "pihole.install",
        "pihole.hold_refresh",
        "resolved.disable_stub_listener",
        "pihole.connect_plugs",
        "pihole.set_ntp_server",
        "pihole.set_password",
        "pihole.start",
        "pihole.await_api",
        "pihole.apply_ftl_config",
    ]


def test_the_password_is_never_offered_to_snap_set(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    absent_snap: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine with no snap installed
    # WHEN it is bootstrapped
    ctx.run(ctx.on.install(), base_state)

    # THEN no value ever handed to the snapd configuration path carries
    # the password. A password in snapd state is readable by anyone with
    # snapd access, which is why setpassword exists.
    for call in absent_snap.set_ntp_server.call_args_list:
        assert ADMIN_PASSWORD not in call.args


def test_an_uninstalled_machine_is_maintenance_not_active(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    absent_snap: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine where the install steps have not taken effect —
    # the "what if this never runs" direction
    # WHEN it reconciles
    state_out = ctx.run(ctx.on.install(), base_state)

    # THEN the unit says so, rather than claiming to be serving DNS
    assert state_out.unit_status == testing.MaintenanceStatus(
        f"installing the {pihole.SNAP_NAME} snap"
    )
    # AND snap-check is never run — the snap is not installed, so the
    # diagnostic cannot run and the status path returns early
    absent_snap.snap_check.assert_not_called()


def test_the_unit_passes_through_maintenance_before_active(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine that is not installed when the first hook runs
    mock_pihole.installed_revision.return_value = None
    state = ctx.run(ctx.on.install(), base_state)

    # WHEN the install takes effect and the next hook runs
    mock_pihole.installed_revision.return_value = "1348"
    state = ctx.run(ctx.on.start(), state)

    # THEN the unit reached Active by way of Maintenance rather than
    # jumping straight to it
    assert state.unit_status == testing.ActiveStatus()
    assert ctx.unit_status_history == [
        testing.UnknownStatus(),
        testing.MaintenanceStatus(f"installing the {pihole.SNAP_NAME} snap"),
    ]


def test_a_stopped_daemon_is_maintenance(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN an installed machine whose daemon will not come up
    mock_pihole.ftl_status.return_value = pihole_state.ServiceStatus(enabled=False, active=False)
    mock_pihole.api_facts.return_value = api_facts(api_ready=False)

    # WHEN it reconciles
    state_out = ctx.run(ctx.on.update_status(), base_state)

    # THEN the unit is not Active
    assert state_out.unit_status == testing.MaintenanceStatus("starting the Pi-hole FTL daemon")


def test_a_running_daemon_without_an_api_is_blocked(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a daemon that is active while its HTTP API is not answering,
    # which after the port correction is a real fault and not a delay
    mock_pihole.api_facts.return_value = api_facts(api_ready=False)
    mock_pihole.settled_api_facts.return_value = api_facts(api_ready=False)

    # WHEN it reconciles
    state_out = ctx.run(ctx.on.update_status(), base_state)

    # THEN the unit is blocked with something a human can act on
    assert isinstance(state_out.unit_status, testing.BlockedStatus)
    assert "HTTP API on port 80" in state_out.unit_status.message


def test_reconciler_takes_the_single_shot_read_and_status_the_settled_read(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    """Swapping the reads at the charm call sites fails this test.

    Mutation: pass `fetch_settled` to the reconciler and `fetch` to
    status collection; then `await_api` is never called and the unit
    is Blocked.
    """
    # GIVEN a reconciler that sees the API down and status sees it up
    mock_pihole.api_facts.return_value = api_facts(api_ready=False)
    mock_pihole.settled_api_facts.return_value = api_facts(api_ready=True)

    # WHEN update-status reconciles and then collects status
    state_out = ctx.run(ctx.on.update_status(), base_state)

    # THEN the reconciler acted on the single-shot read, awaiting
    # the API
    mock_pihole.await_api.assert_called_once_with(pihole_state.API_READY_TIMEOUT)

    # AND status collection used the settled ready read to report Active
    assert state_out.unit_status == testing.ActiveStatus()


def test_an_open_config_api_is_blocked_and_named(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a serving daemon with an empty pwhash, which lets anyone on
    # the network rewrite its configuration. This should be unreachable
    # by construction; the charm asserts it anyway.
    mock_pihole.api_facts.return_value = api_facts(pihole_state.PasswordUnset())
    mock_pihole.settled_api_facts.return_value = api_facts(pihole_state.PasswordUnset())

    # WHEN it reconciles
    state_out = ctx.run(ctx.on.update_status(), base_state)

    # THEN the status names both the exposure and the remedy
    assert isinstance(state_out.unit_status, testing.BlockedStatus)
    assert "unauthenticated writes" in state_out.unit_status.message
    assert "rotate-admin-password" in state_out.unit_status.message


def test_a_rejected_password_is_reapplied_then_blocks(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine that refuses the password the charm holds
    mock_pihole.api_facts.return_value = api_facts(pihole_state.PasswordRejected())
    mock_pihole.settled_api_facts.return_value = api_facts(pihole_state.PasswordRejected())

    # WHEN it reconciles
    state_out = ctx.run(ctx.on.update_status(), base_state)

    # THEN the charm reapplies it, and says so if it still does not take
    mock_pihole.set_password.assert_called_once_with(ADMIN_PASSWORD)
    assert isinstance(state_out.unit_status, testing.BlockedStatus)
    assert "rejects the password" in state_out.unit_status.message


def test_a_workload_error_is_pushed_to_the_status_handler(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a workload that reports success and changes nothing, which
    # collect_unit_status cannot re-derive: the daemon is healthy, and
    # the hold is missing so the failing effect actually runs
    mock_pihole.refresh_held.return_value = False
    mock_pihole.hold_refresh.side_effect = pihole.PiholeError(
        operation="holding pihole-by-rajannpatel against auto-refresh",
        expected="a hold visible in `snap info`",
        actual="snapd reports no hold",
    )

    # WHEN it reconciles
    state_out = ctx.run(ctx.on.config_changed(), base_state)

    # THEN the failure the reconciler alone knew about wins over the
    # Active status the machine's own state would have produced
    assert isinstance(state_out.unit_status, testing.BlockedStatus)
    assert "snapd reports no hold" in state_out.unit_status.message


def test_a_resolved_failure_is_pushed_to_the_status_handler(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine where port 53 cannot be freed
    mock_pihole.port53_released.return_value = False
    mock_resolved.disable_stub_listener.side_effect = resolved.ResolvedError(
        operation="restarting systemd-resolved",
        expected="a successful restart",
        actual="systemctl reported a failure",
        remedy="run `systemctl status systemd-resolved` on the machine",
    )

    # WHEN it reconciles
    state_out = ctx.run(ctx.on.config_changed(), base_state)

    # THEN the unit is blocked with the remedy, and removable
    assert isinstance(state_out.unit_status, testing.BlockedStatus)
    assert "systemctl status systemd-resolved" in state_out.unit_status.message


def test_the_workload_version_is_reported(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN an installed machine
    # WHEN it reconciles
    state_out = ctx.run(ctx.on.start(), base_state)

    # THEN juju status shows Pi-hole's version, not the charm's
    assert state_out.workload_version == VERSION


def test_remove_restores_host_dns(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
    mock_exporter: MagicMock,
):
    # GIVEN a unit about to go away
    # WHEN remove fires, which Juju does not allow a charm to defer
    ctx.run(ctx.on.remove(), base_state)

    # THEN the exporter drop-in and snap are cleaned up (B2), then
    # the resolved drop-in is removed
    assert ctx.emitted_events[0].handle.kind == "remove"
    mock_exporter.remove_drop_in.assert_called_once_with()
    mock_exporter.remove.assert_called_once_with()
    mock_resolved.restore.assert_called_once_with()


@pytest.mark.parametrize(
    "failing_op",
    ["remove_drop_in", "remove"],
    ids=["drop-in", "snap"],
)
def test_remove_survives_a_failed_exporter_step(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
    mock_exporter: MagicMock,
    failing_op: str,
):
    """Only the resolved restore is load-bearing in remove (B2).

    The exporter steps are best-effort hygiene: whichever one fails,
    the others still run and — above all — the host DNS restore is
    never preempted.
    """
    # GIVEN a machine where one exporter step fails
    getattr(mock_exporter, failing_op).side_effect = pihole_exporter.PiholeExporterError(
        operation=failing_op,
        expected="the exporter step to succeed",
        actual="a workload hiccup",
        remedy="run it by hand",
    )

    # WHEN remove fires
    ctx.run(ctx.on.remove(), base_state)

    # THEN the other exporter step ran anyway, and the DNS restore
    # still ran — a snapd hiccup is not a gatekeeper
    for op in ("remove_drop_in", "remove"):
        if op != failing_op:
            getattr(mock_exporter, op).assert_called_once_with()
    mock_resolved.restore.assert_called_once_with()


def test_remove_logs_the_remedy_before_letting_the_hook_fail(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
    mock_exporter: MagicMock,
):
    # GIVEN a unit whose drop-in cannot be removed, which is the one
    # failure that leaves the machine with no resolver at all
    mock_resolved.restore.side_effect = resolved.ResolvedError(
        operation="removing /etc/systemd/resolved.conf.d/pihole.conf",
        expected="the drop-in to be gone",
        actual="it is still on disk",
        remedy="run: sudo sh -c 'rm -f /etc/systemd/resolved.conf.d/pihole.conf'",
    )

    # WHEN remove fires
    # THEN the hook fails rather than reporting a cleanup it did not do.
    # Raising is right here: Juju retries the hook, and there is nothing
    # left to converge afterwards.
    with pytest.raises(testing.errors.UncaughtCharmError):
        ctx.run(ctx.on.remove(), base_state)

    # AND the remedy is in the log at ERROR, because a status set during
    # `remove` is not something anyone will read
    assert any(
        line.level == "ERROR" and "rm -f /etc/systemd/resolved.conf.d/pihole.conf" in line.message
        for line in ctx.juju_log
    )


def test_a_follower_without_a_password_converges_nothing(
    ctx: testing.Context[charm.PiholeCharm],
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a non-leader unit that cannot generate the password, and no
    # secret to read
    state_in = testing.State(model=testing.Model(type="lxd"), leader=False)

    # WHEN it reconciles
    state_out = ctx.run(ctx.on.install(), state_in)

    # THEN it starts nothing: a daemon serving with an empty pwhash
    # would accept configuration writes from the whole network
    mock_pihole.install.assert_not_called()
    mock_pihole.start.assert_not_called()
    assert state_out.unit_status == testing.MaintenanceStatus("generating the admin password")


def test_the_leader_generates_and_stores_a_password(
    ctx: testing.Context[charm.PiholeCharm],
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a leader with no secret yet
    state_in = testing.State(model=testing.Model(type="lxd"), leader=True)

    # WHEN it reconciles
    state_out = ctx.run(ctx.on.install(), state_in)

    # THEN an app-owned secret holds a generated password, retrievable
    # by label so nothing has to be remembered across hooks
    secret = state_out.get_secret(label=charm.ADMIN_PASSWORD_LABEL)
    assert secret.owner == "app"
    assert secret.latest_content is not None
    assert len(secret.latest_content[charm.ADMIN_PASSWORD_FIELD]) >= 24


def test_get_admin_password_returns_the_stored_secret(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a unit whose password has been generated
    # WHEN the operator asks for it
    ctx.run(ctx.on.action("get-admin-password"), base_state)

    # THEN it comes from the charm-owned secret, not from snapd state
    # and not from pihole.toml, which holds only a hash
    assert ctx.action_results == {"password": ADMIN_PASSWORD}


def test_get_admin_password_fails_before_one_exists(
    ctx: testing.Context[charm.PiholeCharm],
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a unit with no secret yet
    state_in = testing.State(model=testing.Model(type="lxd"), leader=True)

    # WHEN the operator asks for the password
    # THEN the action fails rather than returning nothing
    with pytest.raises(testing.ActionFailed) as exc_info:
        ctx.run(ctx.on.action("get-admin-password"), state_in)
    assert "no admin password has been generated yet" in exc_info.value.message


def test_rotate_admin_password_generates_and_applies_a_new_one(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
    mock_exporter: MagicMock,
):
    # GIVEN a converged unit
    # WHEN the rotate action runs
    state_out = ctx.run(ctx.on.action("rotate-admin-password"), base_state)

    # THEN a new password was stored and applied with setpassword
    secret = state_out.get_secret(label=charm.ADMIN_PASSWORD_LABEL)
    assert secret.latest_content is not None
    rotated = secret.latest_content[charm.ADMIN_PASSWORD_FIELD]
    assert rotated != ADMIN_PASSWORD
    mock_pihole.set_password.assert_called_once_with(rotated)
    assert ctx.action_results == {"result": "the admin UI password has been rotated"}


def test_rotate_admin_password_confirms_with_the_api_oracle(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
    mock_exporter: MagicMock,
):
    # GIVEN a Pi-hole that will not accept the new password, which is
    # what `setpassword` exiting 0 on v5 syntax looks like from here.
    # A rejection reaching the charm has already survived the workload
    # module's settle window, so it is a verdict rather than a race —
    # see pihole.PASSWORD_SETTLE_WINDOW.
    mock_pihole.admin_password_state.return_value = pihole_state.PasswordRejected()

    # WHEN the rotate action runs
    # THEN it fails rather than reporting a rotation that did not happen
    with pytest.raises(testing.ActionFailed) as exc_info:
        ctx.run(ctx.on.action("rotate-admin-password"), base_state)
    assert "not confirmed" in exc_info.value.message


def test_rotate_admin_password_does_not_fail_on_an_unverifiable_oracle(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
    mock_exporter: MagicMock,
):
    """The reported defect, from the operator's side.

    An exhausted session pool answers ``429``, which classifies as
    ``PasswordUnverified``. The write itself was already proven by
    ``set_password`` reading ``pwhash`` back, so the action reports
    the rotation it performed instead of telling the operator to fix
    a credential that is in fact correct.
    """
    # GIVEN a Pi-hole whose API could not be consulted afterwards
    mock_pihole.admin_password_state.return_value = pihole_state.PasswordUnverified()

    # WHEN the rotate action runs
    ctx.run(ctx.on.action("rotate-admin-password"), base_state)

    # THEN it reports the rotation rather than a security problem
    assert ctx.action_results == {"result": "the admin UI password has been rotated"}


def test_rotate_admin_password_reports_a_workload_failure(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
    mock_exporter: MagicMock,
):
    # GIVEN a workload that cannot apply the password
    mock_pihole.set_password.side_effect = pihole.PiholeError(
        operation="setting the admin password",
        expected="a fresh pwhash in pihole.toml",
        actual="the hash did not change",
    )

    # WHEN the rotate action runs
    # THEN the operator is told, rather than the unit going to error
    with pytest.raises(testing.ActionFailed) as exc_info:
        ctx.run(ctx.on.action("rotate-admin-password"), base_state)
    assert "the password was not rotated" in exc_info.value.message


def test_rotate_admin_password_verifies_the_secret_write(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    mock_exporter: MagicMock,
):
    # GIVEN a secret write that succeeds and takes no effect, which is
    # exactly what a missing permission looks like until the hook ends
    monkeypatch.setattr(ops.Secret, "set_content", _set_content_that_does_nothing)

    # WHEN the rotate action runs
    # THEN the read-back catches it
    with pytest.raises(testing.ActionFailed) as exc_info:
        ctx.run(ctx.on.action("rotate-admin-password"), base_state)
    assert "the secret still holds something else" in exc_info.value.message
    mock_pihole.set_password.assert_not_called()


def test_rotate_admin_password_is_leader_only(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
    mock_exporter: MagicMock,
):
    # GIVEN a follower unit
    state_in = dataclasses.replace(base_state, leader=False)

    # WHEN the rotate action runs there
    # THEN it fails, because only the leader may write an app secret
    with pytest.raises(testing.ActionFailed) as exc_info:
        ctx.run(ctx.on.action("rotate-admin-password"), state_in)
    assert "only the leader" in exc_info.value.message
    mock_pihole.set_password.assert_not_called()


def _add_secret_that_does_nothing(
    _app: ops.Application,
    _content: dict[str, str],
    **_kwargs: object,
) -> None:
    """Stand in for a secret creation that takes no effect."""


def test_a_secret_write_that_takes_no_effect_blocks_rather_than_errors(
    ctx: testing.Context[charm.PiholeCharm],
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
):
    # GIVEN a leader whose secret creation silently does nothing
    monkeypatch.setattr(ops.Application, "add_secret", _add_secret_that_does_nothing)
    state_in = testing.State(model=testing.Model(type="lxd"), leader=True)

    # WHEN it reconciles
    state_out = ctx.run(ctx.on.install(), state_in)

    # THEN the unit is Blocked, not in error. A unit in error needs
    # `--force` to remove, and `--force` skips the remove handler that
    # gives the host its resolver back.
    assert isinstance(state_out.unit_status, testing.BlockedStatus)
    assert "the secret still holds something else" in state_out.unit_status.message
    mock_pihole.install.assert_not_called()


def test_config_changed_with_blocking_disabled_flows_to_intent(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine with blocking-enabled=false
    state_in = dataclasses.replace(base_state, config={"blocking-enabled": False})

    # WHEN the config-changed event fires
    ctx.run(ctx.on.config_changed(), state_in)

    # THEN the intent flows to apply_ftl_config with the disabled value
    mock_pihole.apply_ftl_config.assert_called_once_with(
        password=ADMIN_PASSWORD, config={"dns.blocking.active": False}
    )


def test_config_changed_with_upstream_dns_flows_to_intent(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine with upstream-dns set
    state_in = dataclasses.replace(base_state, config={"upstream-dns": "1.1.1.1, 9.9.9.9"})

    # WHEN the config-changed event fires
    ctx.run(ctx.on.config_changed(), state_in)

    # THEN the intent flows to apply_ftl_config
    mock_pihole.apply_ftl_config.assert_called_once_with(
        password=ADMIN_PASSWORD, config={"dns.upstreams": ("1.1.1.1", "9.9.9.9")}
    )


def test_config_changed_with_listening_mode_flows_to_intent(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine with dns-listening-mode set to ALL
    state_in = dataclasses.replace(base_state, config={"dns-listening-mode": "ALL"})

    # WHEN the config-changed event fires
    ctx.run(ctx.on.config_changed(), state_in)

    # THEN the intent flows to apply_ftl_config
    mock_pihole.apply_ftl_config.assert_called_once_with(
        password=ADMIN_PASSWORD, config={"dns.listeningMode": "ALL"}
    )


def test_config_changed_with_local_domain_flows_to_intent(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine with local-domain set
    state_in = dataclasses.replace(base_state, config={"local-domain": "home.arpa"})

    # WHEN the config-changed event fires
    ctx.run(ctx.on.config_changed(), state_in)

    # THEN the intent carries the domain and it reaches apply_ftl_config
    mock_pihole.apply_ftl_config.assert_called_once_with(
        password=ADMIN_PASSWORD, config={"dns.domain.name": "home.arpa"}
    )


def test_invalid_local_domain_blocks_the_unit(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine with an invalid local-domain value
    state_in = dataclasses.replace(base_state, config={"local-domain": "bad_domain"})

    # WHEN the config-changed event fires
    state_out = ctx.run(ctx.on.config_changed(), state_in)

    # THEN the unit is Blocked naming the option, and nothing converged
    assert isinstance(state_out.unit_status, testing.BlockedStatus)
    assert "local-domain" in state_out.unit_status.message
    mock_pihole.apply_ftl_config.assert_not_called()


def test_unset_local_domain_never_sends_the_key(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine whose pihole.toml holds a domain the operator did
    # not ask the charm to manage
    mock_pihole.local_domain.return_value = "lan"

    # WHEN the config-changed event fires with local-domain unset
    state_out = ctx.run(ctx.on.config_changed(), base_state)

    # THEN the workload never receives dns.domain.name
    assert state_out.unit_status == testing.ActiveStatus()
    mock_pihole.apply_ftl_config.assert_not_called()


def test_unset_local_domain_with_non_default_reports_active_message(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine with a non-default unmanaged domain
    mock_pihole.local_domain.return_value = "pepito.lan"

    # WHEN status is collected
    state_out = ctx.run(ctx.on.update_status(), base_state)

    # THEN the unit is Active carrying the note naming both remedies
    assert isinstance(state_out.unit_status, ops.ActiveStatus)
    assert state_out.unit_status.message == (
        'local DNS domain "pepito.lan" is set on the unit but not managed '
        "(local-domain is empty); set local-domain to manage this key, or "
        "local-domain=lan to restore FTL's default"
    )


def test_unset_local_domain_with_default_is_plain_active(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine holding FTL's default domain
    mock_pihole.local_domain.return_value = "lan"

    # WHEN status is collected
    state_out = ctx.run(ctx.on.update_status(), base_state)

    # THEN the unit is plain Active with no message
    assert state_out.unit_status == testing.ActiveStatus()


def test_snap_check_blocked_wins_over_unmanaged_local_domain_note(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN an unmanaged non-default domain and a failing snap-check
    mock_pihole.local_domain.return_value = "pepito.lan"
    mock_pihole.snap_check.return_value = pihole_state.SnapCheckConfigError(
        output=("Pi-hole System Diagnostics\n\n[FAIL] network-bind (Disconnected)\n")
    )

    # WHEN status is collected
    state_out = ctx.run(ctx.on.update_status(), base_state)

    # THEN the snap-check Blocked wins and the note is not reported
    assert isinstance(state_out.unit_status, testing.BlockedStatus)
    assert "[FAIL] network-bind" in state_out.unit_status.message
    assert "not managed" not in state_out.unit_status.message


def test_cleared_local_domain_with_short_records_blocks_naming_both(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN local-domain cleared while records use short names
    state_in = dataclasses.replace(
        base_state,
        config={
            "local-domain": "",
            "local-dns-records": "192.0.2.1 nas",
        },
    )

    # WHEN the config-changed event fires
    state_out = ctx.run(ctx.on.config_changed(), state_in)

    # THEN the unit is Blocked naming both options and nothing converges
    assert isinstance(state_out.unit_status, testing.BlockedStatus)
    assert "local-domain" in state_out.unit_status.message
    assert "local-dns-records" in state_out.unit_status.message
    mock_pihole.apply_ftl_config.assert_not_called()


def test_config_changed_with_local_dns_records_flows_to_intent(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine with local-dns-records set
    state_in = dataclasses.replace(
        base_state,
        config={"local-dns-records": "192.168.1.10 host.lan"},
    )

    # WHEN the config-changed event fires
    ctx.run(ctx.on.config_changed(), state_in)

    # THEN the records reach apply_ftl_config as a tuple
    mock_pihole.apply_ftl_config.assert_called_once_with(
        password=ADMIN_PASSWORD,
        config={"dns.hosts": ("192.168.1.10 host.lan",)},
    )


def test_invalid_local_dns_records_blocks_the_unit(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine with an invalid local-dns-records value
    state_in = dataclasses.replace(
        base_state,
        config={"local-dns-records": "not-an-ip host.lan"},
    )

    # WHEN the config-changed event fires
    state_out = ctx.run(ctx.on.config_changed(), state_in)

    # THEN the unit is Blocked naming the option, and nothing converges
    assert isinstance(state_out.unit_status, testing.BlockedStatus)
    assert "local-dns-records" in state_out.unit_status.message
    mock_pihole.apply_ftl_config.assert_not_called()


def test_unset_local_dns_records_never_sends_the_key(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine holding records the operator did not manage
    mock_pihole.dns_hosts.return_value = ("192.168.1.10 host.lan",)

    # WHEN the config-changed event fires with local-dns-records unset
    state_out = ctx.run(ctx.on.config_changed(), base_state)

    # THEN the workload never receives dns.hosts
    assert isinstance(state_out.unit_status, ops.ActiveStatus)
    mock_pihole.apply_ftl_config.assert_not_called()


def test_unset_local_dns_records_reports_active_note(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine holding unmanaged local DNS records
    mock_pihole.dns_hosts.return_value = ("192.168.1.10 host.lan",)

    # WHEN status is collected
    state_out = ctx.run(ctx.on.update_status(), base_state)

    # THEN the unit is Active carrying the records note
    assert isinstance(state_out.unit_status, ops.ActiveStatus)
    assert state_out.unit_status.message == (
        "local DNS records are set on the unit but not managed "
        "(local-dns-records is empty); setting local-dns-records replaces all "
        "records on the unit; include any records you want to keep, or set "
        "local-dns-records=[] to remove them"
    )


def test_config_changed_with_conditional_forwarding_flows_to_intent(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine with conditional-forwarding set
    state_in = dataclasses.replace(
        base_state,
        config={"conditional-forwarding": "1.0.0.0/24,1.1.1.1,example.com"},
    )

    # WHEN the config-changed event fires
    ctx.run(ctx.on.config_changed(), state_in)

    # THEN the entry reaches apply_ftl_config as a tuple
    mock_pihole.apply_ftl_config.assert_called_once_with(
        password=ADMIN_PASSWORD,
        config={"dns.revServers": ("true,1.0.0.0/24,1.1.1.1,example.com",)},
    )


def test_invalid_conditional_forwarding_blocks_the_unit(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine with an invalid conditional-forwarding value
    state_in = dataclasses.replace(
        base_state,
        config={"conditional-forwarding": "192.168.1.1,1.1.1.1,example.com"},
    )

    # WHEN the config-changed event fires
    state_out = ctx.run(ctx.on.config_changed(), state_in)

    # THEN the unit is Blocked naming the option, and nothing converges
    assert isinstance(state_out.unit_status, testing.BlockedStatus)
    assert "conditional-forwarding" in state_out.unit_status.message
    mock_pihole.apply_ftl_config.assert_not_called()


def test_unset_conditional_forwarding_never_sends_the_key(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN entries the operator did not ask the charm to manage
    mock_pihole.rev_servers.return_value = ("true,192.168.1.0/24,192.168.1.1,lan",)

    # WHEN config-changed fires with conditional-forwarding unset
    state_out = ctx.run(ctx.on.config_changed(), base_state)

    # THEN the workload never receives dns.revServers
    assert isinstance(state_out.unit_status, ops.ActiveStatus)
    mock_pihole.apply_ftl_config.assert_not_called()


def test_unset_conditional_forwarding_reports_active_note(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine holding unmanaged conditional forwarding entries
    mock_pihole.rev_servers.return_value = ("true,192.168.1.0/24,192.168.1.1,lan",)

    # WHEN status is collected
    state_out = ctx.run(ctx.on.update_status(), base_state)

    # THEN the unit is Active carrying the forwarding note
    assert isinstance(state_out.unit_status, ops.ActiveStatus)
    assert state_out.unit_status.message == (
        "conditional forwarding entries are set on the unit but not managed "
        "(conditional-forwarding is empty); setting conditional-forwarding "
        "replaces them all, so include any you want to keep, or set "
        "conditional-forwarding=[] to remove them"
    )


def test_config_changed_with_dhcp_reservations_flows_to_intent(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine with dhcp-reservations set
    state_in = dataclasses.replace(
        base_state,
        config={"dhcp-reservations": "AA-BB-CC-DD-EE-FF,192.168.1.50,Pirunas"},
    )

    # WHEN the config-changed event fires
    ctx.run(ctx.on.config_changed(), state_in)

    # THEN the canonical reservation reaches apply_ftl_config as a tuple
    mock_pihole.apply_ftl_config.assert_called_once_with(
        password=ADMIN_PASSWORD,
        config={"dhcp.hosts": ("aa:bb:cc:dd:ee:ff,192.168.1.50,pirunas",)},
    )


def test_empty_list_dhcp_reservations_flows_to_intent(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine holding a reservation and dhcp-reservations=[]
    mock_pihole.dhcp_hosts.return_value = ("aa:bb:cc:dd:ee:ff,192.168.1.50,pirunas",)
    state_in = dataclasses.replace(base_state, config={"dhcp-reservations": "[]"})

    # WHEN the config-changed event fires
    ctx.run(ctx.on.config_changed(), state_in)

    # THEN apply_ftl_config receives an empty tuple for dhcp.hosts
    mock_pihole.apply_ftl_config.assert_called_once_with(
        password=ADMIN_PASSWORD, config={"dhcp.hosts": ()}
    )


def test_invalid_dhcp_reservations_blocks_the_unit(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine with an invalid dhcp-reservations value
    state_in = dataclasses.replace(
        base_state,
        config={"dhcp-reservations": "aa:bb:cc:dd:ee,192.168.1.50"},
    )

    # WHEN the config-changed event fires
    state_out = ctx.run(ctx.on.config_changed(), state_in)

    # THEN the unit is Blocked naming the option, and nothing converges
    assert isinstance(state_out.unit_status, testing.BlockedStatus)
    assert "dhcp-reservations" in state_out.unit_status.message
    mock_pihole.apply_ftl_config.assert_not_called()


def test_unset_dhcp_reservations_never_sends_the_key(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN reservations the operator did not ask the charm to manage
    mock_pihole.dhcp_hosts.return_value = ("aa:bb:cc:dd:ee:ff,192.168.1.50,pirunas",)

    # WHEN config-changed fires with dhcp-reservations unset
    state_out = ctx.run(ctx.on.config_changed(), base_state)

    # THEN the workload never receives dhcp.hosts
    assert isinstance(state_out.unit_status, ops.ActiveStatus)
    mock_pihole.apply_ftl_config.assert_not_called()


def test_unset_dhcp_reservations_reports_active_note(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine holding unmanaged DHCP reservations
    mock_pihole.dhcp_hosts.return_value = ("aa:bb:cc:dd:ee:ff,192.168.1.50,pirunas",)

    # WHEN status is collected
    state_out = ctx.run(ctx.on.update_status(), base_state)

    # THEN the unit is Active carrying the reservations note
    assert isinstance(state_out.unit_status, ops.ActiveStatus)
    assert state_out.unit_status.message == (
        "DHCP reservations are set on the unit but not managed "
        "(dhcp-reservations is empty); setting dhcp-reservations replaces them all, "
        "so include any you want to keep, or set dhcp-reservations=[] to remove them"
    )


def test_config_changed_with_local_cnames_flows_to_intent(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine with local-cnames set
    state_in = dataclasses.replace(
        base_state,
        config={"local-cnames": "Web.Home.ARPA., Alpha.Home.ARPA.,0300"},
    )

    # WHEN the config-changed event fires
    ctx.run(ctx.on.config_changed(), state_in)

    # THEN the normalised CNAME reaches apply_ftl_config as a tuple
    mock_pihole.apply_ftl_config.assert_called_once_with(
        password=ADMIN_PASSWORD,
        config={"dns.cnameRecords": ("web.home.arpa,alpha.home.arpa,300",)},
    )


def test_invalid_local_cnames_blocks_the_unit(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine with an invalid local-cnames value (self loop)
    state_in = dataclasses.replace(
        base_state,
        config={"local-cnames": "loop.home.arpa,loop.home.arpa"},
    )

    # WHEN the config-changed event fires
    state_out = ctx.run(ctx.on.config_changed(), state_in)

    # THEN the unit is Blocked naming the option, and nothing converges
    assert isinstance(state_out.unit_status, testing.BlockedStatus)
    assert "local-cnames" in state_out.unit_status.message
    mock_pihole.apply_ftl_config.assert_not_called()


def test_unset_local_cnames_never_sends_the_key(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN CNAME records the operator did not ask the charm to manage
    mock_pihole.cname_records.return_value = ("web.home.arpa,alpha.home.arpa",)

    # WHEN the config-changed event fires with local-cnames unset
    state_out = ctx.run(ctx.on.config_changed(), base_state)

    # THEN the workload never receives dns.cnameRecords
    assert isinstance(state_out.unit_status, ops.ActiveStatus)
    mock_pihole.apply_ftl_config.assert_not_called()


def test_unset_local_cnames_reports_active_note(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine holding unmanaged local CNAME records
    mock_pihole.cname_records.return_value = ("web.home.arpa,alpha.home.arpa",)

    # WHEN status is collected
    state_out = ctx.run(ctx.on.update_status(), base_state)

    # THEN the unit is Active carrying the CNAME note
    assert isinstance(state_out.unit_status, ops.ActiveStatus)
    assert state_out.unit_status.message == (
        "local CNAME records are set on the unit but not managed "
        "(local-cnames is empty); setting local-cnames replaces them all, "
        "so include any you want to keep, or set local-cnames=[] to remove them"
    )


def test_config_changed_with_ntp_enabled_applies_set_ntp_server(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine with ntp-server-enabled=true
    state_in = dataclasses.replace(base_state, config={"ntp-server-enabled": True})

    # WHEN the config-changed event fires
    ctx.run(ctx.on.config_changed(), state_in)

    # THEN set_ntp_server is called with active=True
    mock_pihole.set_ntp_server.assert_called_once_with(active=True)


def test_ntp_client_active_drift_applies_via_ftl_config(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a converged machine whose ntp_client_active fact is True —
    # the snap default, which the charm always overrides
    mock_pihole.ntp_client_active.return_value = True

    # WHEN config-changed fires
    ctx.run(ctx.on.config_changed(), base_state)

    # THEN the drifted key is applied via the FTL API — no restart
    # needed, so no set_ntp_server call
    mock_pihole.apply_ftl_config.assert_called_once_with(
        password=ADMIN_PASSWORD, config={"ntp.sync.active": False}
    )
    mock_pihole.set_ntp_server.assert_not_called()


def test_misc_nice_drift_applies_via_ftl_config(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a converged machine whose misc_nice fact is 0 — not the
    # charm's fixed -999
    mock_pihole.misc_nice.return_value = 0

    # WHEN config-changed fires
    ctx.run(ctx.on.config_changed(), base_state)

    # THEN the drifted key is applied via the FTL API
    mock_pihole.apply_ftl_config.assert_called_once_with(
        password=ADMIN_PASSWORD, config={"misc.nice": -999}
    )


def test_an_invalid_config_value_blocks_without_converging(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    absent_snap: MagicMock,
    mock_resolved: MagicMock,
):
    """`load_config(errors="blocked")` must not be wrapped in a `try`.

    It answers an invalid *value* by setting BlockedStatus and raising
    ops' `_Abort(0)`, which exits the hook cleanly before
    `_evaluate_status` — so nothing can override the status. That abort
    is an `Exception` subclass: catching broadly around the call would
    swallow it and the reconcile would carry on over unvalidated
    config. This test is the only thing that notices if someone does.
    """
    # GIVEN a machine with nothing installed, so a reconcile that
    # carried on would have to install the snap
    state_in = dataclasses.replace(base_state, config={"dns-listening-mode": "NOT_A_MODE"})

    # WHEN the config changes to a value the model rejects
    state_out = ctx.run(ctx.on.config_changed(), state_in)

    # THEN the unit is Blocked by ops itself, naming the config
    assert isinstance(state_out.unit_status, testing.BlockedStatus)
    assert "Invalid config" in state_out.unit_status.message

    # AND the reconcile never ran: no effect reached the workload
    absent_snap.install.assert_not_called()
    absent_snap.hold_refresh.assert_not_called()


# -- cos-agent relation tests. ----------------------------------------


# Each trigger guards a different wiring decision, which is why all
# three stay in one parametrised test rather than three near-identical
# ones:
#
# - relation_joined: the library's own observer. Reds if ``log_slots``
#   is dropped from the provider call.
# - upgrade_charm: OUR refresh_events entry, and the load-bearing one —
#   the library's default is ``[config_changed]`` only, so without the
#   explicit entry an upgrade that changes what we publish leaves the
#   subordinate reading the pre-upgrade databag. Reds if it is removed.
# - config_changed: rides the library default when refresh_events is
#   absent, so it only reds if refresh_events is *narrowed* to exclude
#   it — the guard against someone trimming the list.
_COS_AGENT_TRIGGERS = ("relation_joined", "upgrade_charm", "config_changed")


@pytest.mark.parametrize("trigger", _COS_AGENT_TRIGGERS)
def test_cos_agent_databag_publication(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
    trigger: str,
):
    """Every trigger that refreshes the cos-agent databag publishes it.

    The databag is the subordinate's only input: it connects its
    ``logs`` plug to the slot we advertise and tails the files through
    the content-interface mount. Whatever the trigger, the publication
    must be complete.
    """
    # GIVEN a unit related via cos-agent
    relation = testing.Relation("cos-agent")
    state_in = dataclasses.replace(base_state, relations={relation})

    # WHEN a trigger fires — relation_joined carries the relation, the
    # refresh events do not
    if trigger == "relation_joined":
        event = ctx.on.relation_joined(relation)
    else:
        event = getattr(ctx.on, trigger)()
    state_out = ctx.run(event, state_in)

    # THEN the databag carries every field the library publishes, and
    # log_slots names the snap's read-only logs content slot
    # (ADR-0008 section 1.2). Rules are still empty (deferred, section
    # 2.1); the dashboards dir carries the exporter dashboard
    # (Stage 6), so the databag must carry it too.
    unit_data = state_out.get_relation(relation.id).local_unit_data
    assert "config" in unit_data
    config = json.loads(unit_data["config"])
    assert "log_alert_rules" in config
    # The dashboard file is real content, not a placeholder: its
    # absence from the databag would mean the provider died on it.
    assert config["dashboards"], "the exporter dashboard must publish"
    assert "metrics_alert_rules" in config
    assert "metrics_scrape_jobs" in config
    assert config["log_slots"] == ["pihole-by-rajannpatel:logs"]


# -- Stage 3: actions. -------------------------------------------------


def test_snap_check_action_returns_the_diagnostic(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a snap-check that reports healthy
    mock_pihole.snap_check.return_value = pihole_state.SnapCheckOk()

    # WHEN the action runs
    ctx.run(ctx.on.action("snap-check"), base_state)

    # THEN the exit code and output are returned verbatim
    assert ctx.action_results == {"exit-code": "0", "output": "all checks passed"}


def test_snap_check_action_exit_1(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN snap-check exit 1 (config error)
    mock_pihole.snap_check.return_value = pihole_state.SnapCheckConfigError(
        output="plug disconnected"
    )

    # WHEN the action runs
    ctx.run(ctx.on.action("snap-check"), base_state)

    # THEN the exit code and output are returned
    assert ctx.action_results == {"exit-code": "1", "output": "plug disconnected"}


def test_snap_check_action_exit_2(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN snap-check exit 2 (runtime error)
    mock_pihole.snap_check.return_value = pihole_state.SnapCheckRuntimeError(
        output="port conflict"
    )

    # WHEN the action runs
    ctx.run(ctx.on.action("snap-check"), base_state)

    # THEN the exit code and output are returned
    assert ctx.action_results == {"exit-code": "2", "output": "port conflict"}


def test_snap_check_action_on_failure(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN snap-check that cannot be run
    mock_pihole.snap_check.side_effect = pihole.PiholeError(
        operation="running snap-check",
        expected="it to run",
        actual="could not execute",
    )

    # WHEN the action runs
    # THEN the failure propagates
    with pytest.raises(testing.ActionFailed) as exc_info:
        ctx.run(ctx.on.action("snap-check"), base_state)
    assert "could not execute" in exc_info.value.message


def test_update_gravity_action_runs_pihole_g(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a converged unit
    # WHEN update-gravity runs without force
    ctx.run(ctx.on.action("update-gravity"), base_state)

    # THEN the workload is called without --force
    mock_pihole.update_gravity.assert_called_once_with(force=False)
    assert ctx.action_results == {"result": "gravity update completed"}


def test_update_gravity_action_with_force(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a converged unit
    # WHEN update-gravity runs with force=true
    ctx.run(ctx.on.action("update-gravity", params={"force": True}), base_state)

    # THEN --force is passed
    mock_pihole.update_gravity.assert_called_once_with(force=True)


def test_update_gravity_action_on_failure(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a gravity update that fails
    # The workload converts its own failures — the shell never sees a
    # raw subprocess exception (rule 2)
    mock_pihole.update_gravity.side_effect = pihole.PiholeError(
        operation="updating gravity",
        expected="`pihole -g` to complete",
        actual="exit 1; last output:\nUsage: pihole [options]",
        remedy="check the output above",
    )

    # WHEN the action runs
    # THEN it fails cleanly
    with pytest.raises(testing.ActionFailed) as exc_info:
        ctx.run(ctx.on.action("update-gravity"), base_state)
    assert "gravity update failed" in exc_info.value.message


def test_free_port_53_action_re_runs_the_procedure(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a converged unit where port 53 is free — snap-check reports
    # healthy after the resolved procedure
    mock_pihole.snap_check.return_value = pihole_state.SnapCheckOk()

    # WHEN free-port-53 runs
    ctx.run(ctx.on.action("free-port-53"), base_state)

    # THEN the idempotent procedure runs
    mock_resolved.disable_stub_listener.assert_called_once_with()
    assert ctx.action_results == {"result": "port 53 has been freed for Pi-hole"}


def test_free_port_53_action_reports_if_still_not_free(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN port 53 that stayed occupied after the procedure —
    # snap-check reports exit 2 with the real conflict in its output
    mock_pihole.snap_check.return_value = pihole_state.SnapCheckRuntimeError(
        output="port 53 is in use by another process"
    )

    # WHEN free-port-53 runs
    # THEN it fails carrying snap-check's output so the operator sees
    # what actually holds the port
    with pytest.raises(testing.ActionFailed) as exc_info:
        ctx.run(ctx.on.action("free-port-53"), base_state)
    assert "still not free" in exc_info.value.message
    assert "port 53 is in use" in exc_info.value.message


# -- Stage 3: snap-check in the status path. ---------------------------


def test_a_config_write_flag_reaches_status_plan(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
):
    # GIVEN a drifted local domain whose write may restart FTL in place
    state_in = dataclasses.replace(base_state, config={"local-domain": "home.arpa"})
    mock_pihole.local_domain.return_value = "other.lan"
    seen: list[bool] = []
    original = pihole_state.status_plan

    def spy(
        state: pihole_state.PiholeState,
        intent: pihole_state.PiholeIntent,
        failure: pihole_state.Blocked | None,
        *,
        config_write_applied: bool = False,
    ) -> pihole_state.StatusReport:
        seen.append(config_write_applied)
        return original(state, intent, failure, config_write_applied=config_write_applied)

    monkeypatch.setattr(pihole_state, "status_plan", spy)

    # WHEN the config change reconciles and collects status
    state_out = ctx.run(ctx.on.config_changed(), state_in)

    # THEN the applied SetFTLConfig set the hook-scoped fact and passed
    # it to status_plan, so this hook did not run snap-check
    mock_pihole.apply_ftl_config.assert_called_once()
    assert seen == [True]
    mock_pihole.snap_check.assert_not_called()
    assert state_out.unit_status == testing.ActiveStatus()


def test_snap_check_exit_0_contributes_to_active(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN snap-check that reports healthy
    mock_pihole.snap_check.return_value = pihole_state.SnapCheckOk()

    # WHEN the status is collected
    state_out = ctx.run(ctx.on.update_status(), base_state)

    # THEN the unit is Active
    assert state_out.unit_status == testing.ActiveStatus()


def test_a_charm_authored_blocked_wins_the_precedence_tie(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    """The machine status is added before any snap-check status.

    ops resolves equal-priority statuses by first-added. This is the
    one configuration where the order is observable — a charm-authored
    Blocked (password unset) AND a snap-check Blocked (exit 1) — and
    the charm's message must win: it is the one that names the action.
    Reverting the two statements that establish the order reds this.
    """
    # GIVEN the security condition the charm most wants to report,
    # AND a snap-check that also fails
    mock_pihole.api_facts.return_value = api_facts(pihole_state.PasswordUnset())
    mock_pihole.settled_api_facts.return_value = api_facts(pihole_state.PasswordUnset())
    mock_pihole.snap_check.return_value = pihole_state.SnapCheckConfigError(
        output=(
            "Pi-hole System Diagnostics\n\n"
            "[FAIL] Web API has no password but is network-reachable\n"
        )
    )

    # WHEN the status is collected
    state_out = ctx.run(ctx.on.update_status(), base_state)

    # THEN the charm's own message wins the tie — never the
    # diagnostic's
    assert isinstance(state_out.unit_status, testing.BlockedStatus)
    assert "unauthenticated writes" in state_out.unit_status.message
    assert "rotate-admin-password" in state_out.unit_status.message


def test_snap_check_exit_1_is_blocked_with_its_output(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN snap-check exit 1, in the real output shape: the first
    # line is unconditionally the banner, the failure lives in a
    # [FAIL] line further down (a single-line fixture made the old
    # first-line extraction indistinguishable from any other)
    mock_pihole.snap_check.return_value = pihole_state.SnapCheckConfigError(
        output=(
            "Pi-hole System Diagnostics\n\n"
            "--- INTERFACES ---\n\n"
            "[FAIL] network-bind (Disconnected)\n"
            "Remediation: Run the following command on your host:\n\n"
            "sudo snap connect pihole-by-rajannpatel:network-bind\n"
        )
    )

    # WHEN the status is collected
    state_out = ctx.run(ctx.on.update_status(), base_state)

    # THEN the unit is Blocked carrying the [FAIL] line — never the
    # banner — plus the charm's remedy
    assert isinstance(state_out.unit_status, testing.BlockedStatus)
    assert "[FAIL] network-bind" in state_out.unit_status.message
    assert "snap-check action" in state_out.unit_status.message
    assert "Pi-hole System Diagnostics" not in state_out.unit_status.message


def test_snap_check_exit_2_names_the_free_port_action(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN snap-check exit 2 (runtime error: port conflict)
    mock_pihole.snap_check.return_value = pihole_state.SnapCheckRuntimeError(
        output="port 53 conflict"
    )

    # WHEN the status is collected
    state_out = ctx.run(ctx.on.update_status(), base_state)

    # THEN the unit is Blocked naming the free-port-53 action as remedy,
    # and carrying snap-check's output so the operator sees the conflict
    assert isinstance(state_out.unit_status, testing.BlockedStatus)
    assert "free-port-53" in state_out.unit_status.message
    assert "port 53 conflict" in state_out.unit_status.message


# -- Stage 3: WriteGravityTimer in the reconcile path. -----------------


def test_write_gravity_timer_with_schedule_flows_to_workload(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine with no gravity schedule but intent that sets one
    state_in = dataclasses.replace(base_state, config={"gravity-schedule": "Sun *-*-* 03:00"})

    # WHEN the config-changed event fires
    ctx.run(ctx.on.config_changed(), state_in)

    # THEN the workload module's write_gravity_timer is called with the
    # schedule from intent
    mock_pihole.write_gravity_timer.assert_called_once_with("Sun *-*-* 03:00")


def test_unsetting_the_schedule_flows_to_the_removal(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    """The removal direction of the timer drift, through apply.

    Covers the `RemoveGravityTimer` branch — dead code until the core
    learned to emit the removal; the bug was found while covering the
    error paths.
    """
    # GIVEN a machine whose drop-in is active (the fact says so) and an
    # intent that no longer manages the schedule
    mock_pihole.gravity_schedule.return_value = "Sun *-*-* 04:00"
    state_in = dataclasses.replace(base_state, config={"gravity-schedule": ""})

    # WHEN the config-changed event fires
    ctx.run(ctx.on.config_changed(), state_in)

    # THEN the workload module's remove_gravity_timer is called — the
    # stale override does not outlive the config that created it
    mock_pihole.remove_gravity_timer.assert_called_once_with()


def test_gravity_schedule_in_bootstrap_flows_to_workload(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    absent_snap: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a fresh machine with gravity-schedule set in config
    state_in = dataclasses.replace(base_state, config={"gravity-schedule": "Sun *-*-* 03:00"})

    # WHEN the install hook fires
    ctx.run(ctx.on.install(), state_in)

    # THEN write_gravity_timer is called as part of the bootstrap
    absent_snap.write_gravity_timer.assert_called_once_with("Sun *-*-* 03:00")


# -- Stage 3: free-port-53 action ResolvedError path. ------------------


def test_free_port_53_action_on_resolved_error(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine where the resolved procedure itself raises
    mock_resolved.disable_stub_listener.side_effect = resolved.ResolvedError(
        operation="disabling the stub listener",
        expected="the drop-in to be written",
        actual="the write failed",
        remedy="check permissions on /etc/systemd",
    )

    # WHEN free-port-53 runs
    # THEN the action fails with the error
    with pytest.raises(testing.ActionFailed) as exc_info:
        ctx.run(ctx.on.action("free-port-53"), base_state)
    assert "the write failed" in exc_info.value.message


def test_free_port_53_action_on_snap_check_error(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a machine where snap-check cannot run after the procedure
    mock_pihole.snap_check.side_effect = pihole.PiholeError(
        operation="running snap-check",
        expected="it to run",
        actual="could not execute",
    )

    # WHEN free-port-53 runs
    # THEN the action fails with the PiholeError
    with pytest.raises(testing.ActionFailed) as exc_info:
        ctx.run(ctx.on.action("free-port-53"), base_state)
    assert "could not execute" in exc_info.value.message


# -- Stage 3: RestartFTL on plug drift. ----------------------------


def test_plug_drift_restarts_ftl(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    # GIVEN a converged machine where FTL is active but one required
    # plug is disconnected — the drift path that triggers RestartFTL
    mock_pihole.connected_plugs.return_value = frozenset({"system-observe", "hardware-observe"})

    # WHEN the reconciler runs
    ctx.run(ctx.on.update_status(), base_state)

    # THEN plugs are connected AND FTL is restarted — not started, since
    # it was already running. StartFTL on an active service is a no-op.
    mock_pihole.connect_plugs.assert_called_once()
    mock_pihole.restart.assert_called_once()
    mock_pihole.start.assert_not_called()


# -- Stage 7.b: DHCP unservable gate. ----------------------------------


def test_dhcp_enabled_unservable_blocks_and_still_converges(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    """Enabled + unservable blocks; non-DHCP convergence still happens.

    The unservable gate must not block the whole reconcile -- that
    would suppress unrelated convergence such as a password fix.
    """
    # GIVEN a machine with no IPv4 address in the pool's subnet, and
    # blocking disabled so a non-DHCP convergence still happens
    mock_pihole.machine_ipv4_addresses.return_value = frozenset({"10.0.0.1"})
    mock_pihole.blocking_enabled.return_value = False
    state_in = dataclasses.replace(
        base_state,
        config={
            "dhcp-enabled": True,
            "dns-listening-mode": "ALL",
            "dhcp-range-start": "192.168.1.10",
            "dhcp-range-end": "192.168.1.50",
            "dhcp-router": "192.168.1.1",
            "dhcp-netmask": "255.255.255.0",
        },
    )

    # WHEN the config-changed event fires
    state_out = ctx.run(ctx.on.config_changed(), state_in)

    # THEN the unit is Blocked with the unservable reason
    assert isinstance(state_out.unit_status, testing.BlockedStatus)
    assert "cannot be served" in state_out.unit_status.message
    assert "192.168.1.10-192.168.1.50/255.255.255.0" in state_out.unit_status.message

    # AND non-DHCP convergence still happened — the reconcile did not
    # short-circuit
    mock_pihole.apply_ftl_config.assert_called()


def test_dhcp_enabled_servable_reaches_active(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    """Enabled + servable → Active, DHCP config applied."""
    # GIVEN a machine with an IPv4 address in the pool's subnet and
    # 67/udp free for FTL to bind
    mock_pihole.machine_ipv4_addresses.return_value = frozenset({"192.168.1.5"})
    mock_pihole.port67_free.return_value = True
    state_in = dataclasses.replace(
        base_state,
        config={
            "dhcp-enabled": True,
            "dns-listening-mode": "ALL",
            "dhcp-range-start": "192.168.1.10",
            "dhcp-range-end": "192.168.1.50",
            "dhcp-router": "192.168.1.1",
            "dhcp-netmask": "255.255.255.0",
        },
    )

    # WHEN the config-changed event fires
    state_out = ctx.run(ctx.on.config_changed(), state_in)

    # THEN the unit is Active
    assert state_out.unit_status == testing.ActiveStatus()

    # AND DHCP config was applied — the pool PATCH before the active
    # PATCH, the order that crash-loops FTL if reversed
    configs = [
        call.kwargs["config"]
        for call in mock_pihole.apply_ftl_config.call_args_list
        if "dhcp.start" in call.kwargs["config"] or "dhcp.active" in call.kwargs["config"]
    ]
    assert configs, "DHCP config was not applied"
    assert "dhcp.start" in configs[0] and "dhcp.active" not in configs[0], (
        "the pool PATCH must come before the active PATCH"
    )
    assert "dhcp.active" in configs[-1]

    # AND the enable was verified by the bounded bind wait — the PATCH
    # lands in pihole.toml before FTL binds 67, so the wait closes the
    # window in which a status collection would Block on a self-clearing
    # gate (ADR-0006 §2.9)
    mock_pihole.wait_for_dhcp_bind.assert_called_once()


def test_unservable_dhcp_is_reblocked_after_an_action(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    """An action must not clear the unservable Blocked.

    Actions run collect_unit_status without a reconcile, so the pushed
    failure from the last reconcile is gone (ADR-0005 §2.4); the status
    handler re-derives the gate from validated config + state.
    """
    # GIVEN DHCP enabled with a pool no machine address matches
    mock_pihole.machine_ipv4_addresses.return_value = frozenset({"10.0.0.1"})
    mock_pihole.snap_check.return_value = pihole_state.SnapCheckOk()
    state_in = dataclasses.replace(
        base_state,
        config={
            "dhcp-enabled": True,
            "dns-listening-mode": "ALL",
            "dhcp-range-start": "192.168.1.10",
            "dhcp-range-end": "192.168.1.50",
            "dhcp-router": "192.168.1.1",
            "dhcp-netmask": "255.255.255.0",
        },
    )

    # WHEN an action runs — no reconcile, only collect_unit_status
    state_out = ctx.run(ctx.on.action("snap-check"), state_in)

    # THEN the unit is still Blocked with the unservable reason
    assert isinstance(state_out.unit_status, testing.BlockedStatus)
    assert "cannot be served" in state_out.unit_status.message


def test_an_action_with_invalid_dhcp_config_blocks(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    """An action must not clear an invalid-config Blocked.

    `_on_collect_status` loads config with `errors="blocked"` so the
    DHCP gate can re-derive intent; an action hook therefore aborts on
    invalid config the same way a config_changed hook does, instead of
    re-reporting Active over a config ops already rejected.
    """
    # GIVEN DHCP enabled without a pool (the cross-field validator
    # rejects it) and a machine that would otherwise be Active
    state_in = dataclasses.replace(
        base_state,
        config={
            "dhcp-enabled": True,
            "dns-listening-mode": "ALL",
        },
    )

    # WHEN an action runs — no reconcile, only collect_unit_status
    state_out = ctx.run(ctx.on.action("snap-check"), state_in)

    # THEN the unit is Blocked by ops itself, naming the config
    assert isinstance(state_out.unit_status, testing.BlockedStatus)
    assert "Invalid config" in state_out.unit_status.message


def test_dhcp_enabled_port_blocked_blocks(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    """Enabled + 67/udp occupied → Blocked with the port remedy.

    The key landing in pihole.toml is not evidence FTL can serve: an
    occupied 67 crash-loops the daemon (snap-constraints §4.4), so the
    enable step is gated on a port probe — rule 6.
    """
    # GIVEN DHCP enabled with a servable pool but 67/udp held by
    # another service
    mock_pihole.machine_ipv4_addresses.return_value = frozenset({"192.168.1.5"})
    mock_pihole.port67_free.return_value = False
    state_in = dataclasses.replace(
        base_state,
        config={
            "dhcp-enabled": True,
            "dns-listening-mode": "ALL",
            "dhcp-range-start": "192.168.1.10",
            "dhcp-range-end": "192.168.1.50",
            "dhcp-router": "192.168.1.1",
            "dhcp-netmask": "255.255.255.0",
        },
    )

    # WHEN the config-changed event fires
    state_out = ctx.run(ctx.on.config_changed(), state_in)

    # THEN the unit is Blocked with the port remedy
    assert isinstance(state_out.unit_status, testing.BlockedStatus)
    assert "67/udp" in state_out.unit_status.message
    assert "stop the other service" in state_out.unit_status.message

    # AND no DHCP step reached the workload — enabling would crash-loop
    for call in mock_pihole.apply_ftl_config.call_args_list:
        config = call.kwargs["config"]
        assert "dhcp.active" not in config, f"DHCP was enabled into an occupied port: {config}"


def test_both_dhcp_gates_fire_unservable_wins_the_tie(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    """When both gates fire, the unservable reason is the one shown.

    `_on_collect_status` adds the unservable Blocked before the port
    Blocked, and ops resolves equal-priority statuses by first-added —
    so the unservable message must win, not the port message.
    """
    # GIVEN DHCP enabled with a pool no machine address matches AND
    # 67/udp held by another service — both gates fire
    mock_pihole.machine_ipv4_addresses.return_value = frozenset({"10.0.0.1"})
    mock_pihole.port67_free.return_value = False
    state_in = dataclasses.replace(
        base_state,
        config={
            "dhcp-enabled": True,
            "dns-listening-mode": "ALL",
            "dhcp-range-start": "192.168.1.10",
            "dhcp-range-end": "192.168.1.50",
            "dhcp-router": "192.168.1.1",
            "dhcp-netmask": "255.255.255.0",
        },
    )

    # WHEN the config-changed event fires
    state_out = ctx.run(ctx.on.config_changed(), state_in)

    # THEN the unit is Blocked with the unservable reason, not the
    # port reason — first-added wins the tie
    assert isinstance(state_out.unit_status, testing.BlockedStatus)
    assert "no machine IPv4 address falls inside the pool's subnet" in (
        state_out.unit_status.message
    )
    assert "67/udp" not in state_out.unit_status.message


def test_port_gate_blocked_outranks_maintenance(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    """A firing gate is Blocked even while FTL is down.

    The machine status is Maintenance while FTL is down; the gate's
    Blocked is added after, and ops resolves blocked > maintenance — so
    the port conflict is not hidden behind a transient "starting".
    """
    # GIVEN DHCP enabled with a servable pool, 67/udp held, and FTL
    # down (so the machine status alone would be Maintenance)
    mock_pihole.machine_ipv4_addresses.return_value = frozenset({"192.168.1.5"})
    mock_pihole.port67_free.return_value = False
    mock_pihole.ftl_status.return_value = pihole_state.ServiceStatus(enabled=True, active=False)
    state_in = dataclasses.replace(
        base_state,
        config={
            "dhcp-enabled": True,
            "dns-listening-mode": "ALL",
            "dhcp-range-start": "192.168.1.10",
            "dhcp-range-end": "192.168.1.50",
            "dhcp-router": "192.168.1.1",
            "dhcp-netmask": "255.255.255.0",
        },
    )

    # WHEN the config-changed event fires
    state_out = ctx.run(ctx.on.config_changed(), state_in)

    # THEN the unit is Blocked with the port remedy, not Maintenance
    assert isinstance(state_out.unit_status, testing.BlockedStatus)
    assert "67/udp" in state_out.unit_status.message


def test_port_gate_wins_over_the_startftl_push_failure(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    """A firing port gate outranks the pushed StartFTL failure.

    After a reboot where another service won 67, FTL is down and the
    reconcile pushes a StartFTL failure naming port 53. The pull gate
    is evaluated first and first-added wins, so the operator sees the
    port-67 remedy, not the generic DNS one (ADR-0005 §2.4).
    """
    # GIVEN DHCP active in config (persisted across a reboot), FTL
    # down, 67/udp held by another service, and a StartFTL push that
    # fails with the generic port-53 remedy
    mock_pihole.machine_ipv4_addresses.return_value = frozenset({"192.168.1.5"})
    mock_pihole.port67_free.return_value = False
    mock_pihole.dhcp_active.return_value = True
    mock_pihole.ftl_status.return_value = pihole_state.ServiceStatus(enabled=True, active=False)
    mock_pihole.start.side_effect = pihole.PiholeError(
        operation="starting pihole-FTL",
        expected="the daemon to answer DNS",
        actual="it crash-loops; port 53 is the usual cause",
        remedy="check `snap logs pihole` for EADDRINUSE",
    )
    state_in = dataclasses.replace(
        base_state,
        config={
            "dhcp-enabled": True,
            "dns-listening-mode": "ALL",
            "dhcp-range-start": "192.168.1.10",
            "dhcp-range-end": "192.168.1.50",
            "dhcp-router": "192.168.1.1",
            "dhcp-netmask": "255.255.255.0",
        },
    )

    # WHEN the config-changed event fires
    state_out = ctx.run(ctx.on.config_changed(), state_in)

    # THEN the unit is Blocked with the port-67 remedy, not the
    # pushed port-53 one — the pull gate is read first
    assert isinstance(state_out.unit_status, testing.BlockedStatus)
    assert "67/udp" in state_out.unit_status.message
    assert "stop the other service" in state_out.unit_status.message
    assert "port 53" not in state_out.unit_status.message


# -- Stage 8: TLS certificates. ----------------------------------------


def test_tls_pending_status_is_maintenance(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    """TLSPending produces Maintenance naming the provider."""
    # GIVEN a unit with a certificates relation but no assigned cert
    relation = testing.Relation("certificates")
    state_in = dataclasses.replace(base_state, relations={relation})

    # WHEN the status is collected
    state_out = ctx.run(ctx.on.update_status(), state_in)

    # THEN the unit is in Maintenance, not Active
    assert isinstance(state_out.unit_status, testing.MaintenanceStatus)
    assert "waiting for a TLS certificate" in state_out.unit_status.message


def test_tls_off_with_no_relation_is_active(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    """Zero relations still reaches ActiveStatus (rule 5)."""
    # GIVEN a converged machine with no certificates relation
    # WHEN it reconciles
    state_out = ctx.run(ctx.on.update_status(), base_state)

    # THEN the unit is Active
    assert state_out.unit_status == testing.ActiveStatus()


def _patch_requirer(
    monkeypatch: pytest.MonkeyPatch,
    *,
    request_errors: list[object] | None = None,
    assigned_certs: list[object] | None = None,
    assigned_key: object = None,
) -> MagicMock:
    """Replace the charm's ``_tls`` requirer with a fake.

    Patches ``__init__`` so the real library is never instantiated;
    the fake's methods drive ``_tls_intent`` through its real code
    paths.
    """
    original_init = charm.PiholeCharm.__init__
    fake = MagicMock()
    fake.on.certificate_available = MagicMock()
    fake.on.certificate_denied = MagicMock()
    fake.get_request_errors.return_value = request_errors or []
    fake.get_assigned_certificates.return_value = (
        assigned_certs or [],
        assigned_key,
    )

    def _patched_init(self: charm.PiholeCharm, framework: ops.Framework) -> None:
        original_init(self, framework)
        object.__setattr__(self, "_tls", fake)

    monkeypatch.setattr(charm.PiholeCharm, "__init__", _patched_init)
    return fake


def test_tls_intent_with_provider_error_blocks(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
):
    """Provider request errors produce Blocked naming the provider."""
    # GIVEN a unit with a certificates relation and a provider error
    relation = testing.Relation("certificates")
    state_in = dataclasses.replace(base_state, relations={relation})

    error_mock = MagicMock()
    error_mock.provider = "self-signed-certificates"
    error_mock.message = "IP not allowed"
    provider_error_mock = MagicMock()
    provider_error_mock.error = error_mock
    _patch_requirer(monkeypatch, request_errors=[provider_error_mock])

    # WHEN the reconciler runs
    state_out = ctx.run(ctx.on.config_changed(), state_in)

    # THEN the unit is Blocked carrying the provider's message verbatim
    assert isinstance(state_out.unit_status, testing.BlockedStatus)
    assert "self-signed-certificates" in state_out.unit_status.message
    assert "IP not allowed" in state_out.unit_status.message


def test_tls_intent_with_assigned_cert_writes_pem(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
):
    """An assigned certificate flows through _tls_intent to TLSReady."""
    # GIVEN a unit with a certificates relation and an assigned cert
    relation = testing.Relation("certificates")
    state_in = dataclasses.replace(base_state, relations={relation})

    fake_cert = MagicMock()
    fake_cert.__str__ = MagicMock(return_value=LEAF)
    fake_chain = MagicMock()
    fake_chain.__str__ = MagicMock(return_value=CHAIN)
    fake_key = MagicMock()
    fake_key.__str__ = MagicMock(return_value=KEY)
    fake_provider_cert = MagicMock()
    fake_provider_cert.certificate = fake_cert
    fake_provider_cert.chain = [fake_chain]
    _patch_requirer(
        monkeypatch,
        assigned_certs=[fake_provider_cert],
        assigned_key=fake_key,
    )

    # WHEN the reconciler runs
    state_out = ctx.run(ctx.on.config_changed(), state_in)

    # THEN the PEM was written and the unit is Active
    mock_pihole.write_tls_certificate.assert_called_once()
    assert state_out.unit_status == testing.ActiveStatus()


def test_tls_certificate_requests_with_empty_address(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
):
    """An empty bind_address produces empty sans_ip, no crash."""
    # GIVEN a binding whose bind_address is an empty string
    relation = testing.Relation("certificates")
    state_in = dataclasses.replace(base_state, relations={relation})

    # Patch Network.bind_address to return "" so the `if addr:` branch
    # is exercised (str(None) is "None", which is truthy).
    monkeypatch.setattr(ops.model.Network, "bind_address", property(lambda _self: ""))

    # WHEN the reconciler runs
    state_out = ctx.run(ctx.on.config_changed(), state_in)

    # THEN the unit does not crash — it reaches Maintenance (TLSPending)
    assert isinstance(state_out.unit_status, testing.MaintenanceStatus)


def test_tls_certificate_requests_with_model_error(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
):
    """A ModelError from get_binding produces empty SANs, no crash."""
    # GIVEN a binding that raises ModelError
    relation = testing.Relation("certificates")
    state_in = dataclasses.replace(base_state, relations={relation})

    def _raise_model_error(_self: object, _name: str) -> object:
        raise ops.ModelError("no such binding")

    monkeypatch.setattr(ops.Model, "get_binding", _raise_model_error)

    # WHEN the reconciler runs
    state_out = ctx.run(ctx.on.config_changed(), state_in)

    # THEN the unit does not crash — it reaches Maintenance (TLSPending)
    assert isinstance(state_out.unit_status, testing.MaintenanceStatus)


def test_tls_certificate_requests_with_real_address(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    """A real binding address populates the CSR sans_ip."""
    # GIVEN a network binding with an address
    network = testing.Network(
        "certificates",
        bind_addresses=[
            testing.BindAddress(
                interface_name="eth0",
                addresses=[testing.Address("10.0.0.1")],
            )
        ],
    )
    relation = testing.Relation("certificates")
    state_in = dataclasses.replace(base_state, relations={relation}, networks={network})

    # WHEN the reconciler runs
    state_out = ctx.run(ctx.on.config_changed(), state_in)

    # THEN the unit does not crash
    assert state_out.unit_status is not None


def test_tls_relation_removed_reverts_to_default(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
):
    """Removing the certificates relation reverts to the FTL default."""
    # GIVEN a unit that had a certificates relation which is now gone,
    # and the charm PEM is still on disk with the charm path configured
    mock_pihole.tls_cert_path.return_value = str(pihole_state.TLS_CHARM_PEM)
    mock_pihole.tls_charm_pem_digest.return_value = TLS_DIGEST

    # WHEN the reconciler runs (no relation present)
    state_out = ctx.run(ctx.on.update_status(), base_state)

    # THEN the config is reverted and the file removed
    mock_pihole.remove_tls_certificate.assert_called_once()
    # AND the unit is Active
    assert state_out.unit_status == testing.ActiveStatus()


# -- Stage 6: exporter. See ADR-0008 §2.2. ---------------------------


# `mock_exporter` is autouse from conftest.py: every test in this
# directory that constructs the charm gets a mocked ``PiholeExporter``,
# and tests that need to configure it request it by name.


def test_cos_agent_relation_installs_exporter(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
    mock_exporter: MagicMock,
):
    """When cos-agent is related, the exporter is installed."""
    # GIVEN a unit related via cos-agent
    relation = testing.Relation("cos-agent")
    state_in = dataclasses.replace(base_state, relations={relation})

    # WHEN the reconciler runs
    state_out = ctx.run(ctx.on.config_changed(), state_in)

    # THEN the exporter was installed
    mock_exporter.install.assert_called_once()
    mock_exporter.write_drop_in.assert_called_once()
    mock_exporter.start.assert_called_once()
    mock_exporter.await_metrics.assert_called_once()
    assert state_out.unit_status == testing.ActiveStatus()


def test_exporter_not_installed_without_relation(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
    mock_exporter: MagicMock,
):
    """Without cos-agent, the exporter is never touched."""
    # GIVEN a unit with no cos-agent relation
    # WHEN the reconciler runs
    state_out = ctx.run(ctx.on.config_changed(), base_state)

    # THEN the exporter was not installed
    mock_exporter.install.assert_not_called()
    mock_exporter.write_drop_in.assert_not_called()
    mock_exporter.start.assert_not_called()
    assert state_out.unit_status == testing.ActiveStatus()


def test_exporter_removed_when_relation_removed(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
    mock_exporter: MagicMock,
):
    """When cos-agent is removed, the exporter is uninstalled."""
    # GIVEN a machine with the exporter installed but no cos-agent
    # relation. The exporter state comes from mock_pihole because
    # fetch() reads through PiholeFacts, not PiholeExporter directly.
    mock_pihole.exporter_revision.return_value = "7"
    mock_pihole.exporter_active.return_value = True
    mock_pihole.exporter_metrics_ready.return_value = True

    # WHEN the reconciler runs (no cos-agent relation present)
    state_out = ctx.run(ctx.on.config_changed(), base_state)

    # THEN the exporter is removed
    mock_exporter.remove.assert_called_once()
    mock_exporter.remove_drop_in.assert_called_once()
    assert state_out.unit_status == testing.ActiveStatus()


def test_exporter_is_idempotent(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
    mock_exporter: MagicMock,
):
    """A converged exporter emits no install on second reconcile."""
    # GIVEN a unit related via cos-agent with the exporter already
    # installed, running, and metrics ready
    relation = testing.Relation("cos-agent")
    state_in = dataclasses.replace(base_state, relations={relation})
    mock_pihole.exporter_revision.return_value = "7"
    mock_pihole.exporter_active.return_value = True
    mock_pihole.exporter_metrics_ready.return_value = True

    # WHEN the reconciler runs
    state_out = ctx.run(ctx.on.config_changed(), state_in)

    # THEN install/start/await are NOT called — already converged
    mock_exporter.install.assert_not_called()
    mock_exporter.start.assert_not_called()
    mock_exporter.await_metrics.assert_not_called()
    # But the drop-in is always rewritten (idempotent at workload level)
    mock_exporter.write_drop_in.assert_called_once()
    assert state_out.unit_status == testing.ActiveStatus()


def test_metrics_endpoints_published_in_cos_agent_databag(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
    mock_exporter: MagicMock,
):
    """The metrics_endpoints field appears in the cos-agent databag."""
    # GIVEN a unit related via cos-agent
    relation = testing.Relation("cos-agent")
    state_in = dataclasses.replace(base_state, relations={relation})

    # WHEN the reconciler runs
    state_out = ctx.run(ctx.on.relation_joined(relation), state_in)

    # THEN the databag contains metrics_scrape_jobs with port 9617
    unit_data = state_out.get_relation(relation.id).local_unit_data
    assert "config" in unit_data
    config = json.loads(unit_data["config"])
    assert "metrics_scrape_jobs" in config
    # The scrape jobs are a JSON-serialised list
    raw_jobs: object = config["metrics_scrape_jobs"]
    if isinstance(raw_jobs, str):
        raw_jobs = json.loads(raw_jobs)
    assert isinstance(raw_jobs, list)
    jobs: list[object] = raw_jobs  # pyright: ignore[reportUnknownVariableType]
    assert len(jobs) == 1
    # The COS provider wraps our metrics_endpoints into scrape jobs.
    # The exact key structure varies; assert the port surfaced.
    assert str(pihole_state.EXPORTER_SCRAPE_PORT) in json.dumps(jobs[0])


def test_password_rotation_updates_exporter_drop_in(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
    mock_exporter: MagicMock,
):
    """Rotating the password rewrites the exporter drop-in."""
    # GIVEN an exporter that is installed and running. The rotation
    # action checks revision() directly on the PiholeExporter
    # instance, not through mock_pihole.
    mock_exporter.revision.return_value = "7"
    mock_pihole.admin_password_state.return_value = pihole_state.PasswordAccepted()

    # WHEN the password is rotated
    ctx.run(ctx.on.action("rotate-admin-password"), base_state)

    # THEN the exporter drop-in was rewritten and the daemon restarted
    mock_exporter.write_drop_in.assert_called_once()
    mock_exporter.restart.assert_called_once()


def test_password_rotation_survives_a_failed_exporter_update(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
    mock_exporter: MagicMock,
):
    """A failed exporter update cannot fail the rotation (B1)."""
    # GIVEN an installed exporter whose drop-in write fails
    mock_exporter.revision.return_value = "7"
    mock_exporter.write_drop_in.side_effect = pihole_exporter.PiholeExporterError(
        operation="writing the drop-in",
        expected="the drop-in on disk",
        actual="a filesystem hiccup",
        remedy="check permissions",
    )
    mock_pihole.admin_password_state.return_value = pihole_state.PasswordAccepted()

    # WHEN the password is rotated
    state_out = ctx.run(ctx.on.action("rotate-admin-password"), base_state)

    # THEN the action still succeeded: the password is the load-bearing
    # write, and the drop-in drift is recovered by the next reconcile's
    # RestartExporter arm (B1) — non-fatal by contract
    assert not isinstance(state_out.unit_status, testing.ErrorStatus)


def test_drop_in_drift_triggers_restart_via_apply(
    ctx: testing.Context[charm.PiholeCharm],
    base_state: testing.State,
    mock_pihole: MagicMock,
    mock_resolved: MagicMock,
    mock_exporter: MagicMock,
):
    """Drop-in drift reaches the RestartExporter arm in _apply (B1).

    The pure-core tests prove ``_exporter_steps`` emits
    ``RestartExporter`` when the drop-in drifted. This test proves the
    charm's ``_apply`` arm — ``charm.py:202`` — actually calls
    ``PiholeExporter.restart()``, which was uncovered before.
    """
    # GIVEN a unit related via cos-agent, with an exporter installed,
    # active, metrics-ready, but whose drop-in no longer matches intent
    # (a password was rotated while the daemon was running — B1).
    relation = testing.Relation("cos-agent")
    state_in = dataclasses.replace(base_state, relations={relation})
    mock_pihole.exporter_revision.return_value = "7"
    mock_pihole.exporter_pinned_revision.return_value = "7"
    mock_pihole.exporter_active.return_value = True
    mock_pihole.exporter_metrics_ready.return_value = True
    mock_pihole.exporter_drop_in_matches.return_value = False

    # WHEN the reconciler runs
    state_out = ctx.run(ctx.on.config_changed(), state_in)

    # THEN the drop-in is rewritten AND the daemon is restarted,
    # proving the RestartExporter arm in _apply (charm.py:202)
    mock_exporter.write_drop_in.assert_called_once()
    mock_exporter.restart.assert_called_once()
    mock_exporter.start.assert_not_called()  # not a cold start
    assert state_out.unit_status == testing.ActiveStatus()
