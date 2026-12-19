#!/usr/bin/env python3

"""Charmed operator for Pi-hole v6 on Ubuntu machines.

See ADR-0003 for the reconcile pattern, ADR-0005 for the
install order, and ADR-0011 for TLS certificates.
"""

import logging
import secrets
from typing import assert_never

import ops
from charmlibs.interfaces import tls_certificates
from charms.grafana_agent.v0.cos_agent import (  # pyright: ignore[reportMissingTypeStubs]
    COSAgentProvider,
)

import pihole
import pihole_config
import pihole_exporter
import pihole_state
import resolved

logger = logging.getLogger(__name__)

ADMIN_PASSWORD_LABEL = "pihole-admin-password"
"""Retrieved by label, so nothing has to be remembered across hooks."""

ADMIN_PASSWORD_FIELD = "password"
ADMIN_PASSWORD_BYTES = 24

WORKLOAD_ERRORS = (pihole.PiholeError, resolved.ResolvedError, pihole_exporter.PiholeExporterError)
"""Failures a human can act on, rather than bugs in our own code."""

CERTIFICATES_RELATION = "certificates"
"""The requires endpoint declared in charmcraft.yaml.
See ADR-0011 §4.1."""

COS_AGENT_RELATION = "cos-agent"
"""The provides endpoint declared in charmcraft.yaml.
See ADR-0008 §2.3."""


class PiholeCharm(ops.CharmBase):
    """Deploy and operate Pi-hole v6 via its unofficial snap."""

    def __init__(self, framework: ops.Framework) -> None:
        super().__init__(framework)

        self._exporter = pihole_exporter.PiholeExporter()
        self._pihole = pihole.Pihole(exporter=self._exporter)

        # Push-status channel: lives for one hook, not cross-hook
        # state. See ADR-0005 section 2.4.
        self._reconcile_failure: pihole_state.Blocked | None = None

        # Hook-scoped fact for `status_plan`: a config write here may
        # start an in-place FTL restart, so snap-check is deferred for
        # this hook. See ADR-0004 §5.7.
        self._config_write_applied = False

        self._cos_agent = COSAgentProvider(
            self,
            relation_name=COS_AGENT_RELATION,
            log_slots=[f"{pihole_state.SNAP_NAME}:logs"],
            metrics_endpoints=[{"path": "/metrics", "port": pihole_state.EXPORTER_SCRAPE_PORT}],
            refresh_events=[self.on.config_changed, self.on.upgrade_charm],
        )

        # TLS certificates requirer. See ADR-0011 §4.2-4.3.
        self._tls = tls_certificates.TLSCertificatesRequiresV4(
            self,
            relationship_name=CERTIFICATES_RELATION,
            certificate_requests=self._tls_certificate_requests(),
            mode=tls_certificates.Mode.UNIT,
        )

        # Every deferrable event converges the same way, so they all
        # land in the same handler — the charm's lifecycle events
        # (ADR-0003 section 2.1), the certificates relation events,
        # and the requirer library's events (rule 1).
        for event in (
            self.on.install,
            self.on.start,
            self.on.config_changed,
            self.on.upgrade_charm,
            self.on.update_status,
            self.on.leader_elected,
            self.on.secret_changed,
            self.on[CERTIFICATES_RELATION].relation_created,
            self.on[CERTIFICATES_RELATION].relation_changed,
            self.on[CERTIFICATES_RELATION].relation_broken,
            self._tls.on.certificate_available,
            self._tls.on.certificate_denied,
            self.on[COS_AGENT_RELATION].relation_joined,
            self.on[COS_AGENT_RELATION].relation_changed,
            self.on[COS_AGENT_RELATION].relation_broken,
            self.on[COS_AGENT_RELATION].relation_departed,
        ):
            framework.observe(event, self._reconcile)

        # These cannot be deferred, which is the objective test for
        # deserving a handler of their own.
        non_reconcile = {
            self.on.collect_unit_status: self._on_collect_status,
            self.on.remove: self._on_remove,
            self.on["get-admin-password"].action: self._on_get_admin_password,
            self.on["rotate-admin-password"].action: self._on_rotate_admin_password,
            self.on["snap-check"].action: self._on_snap_check,
            self.on["update-gravity"].action: self._on_update_gravity,
            self.on["free-port-53"].action: self._on_free_port_53,
        }

        for event, handler in non_reconcile.items():
            framework.observe(event, handler)

    def _reconcile(self, _: ops.EventBase) -> None:
        """Converge the machine toward the declared intent.

        Every step must be safe to run twice or never. See
        ADR-0003 §2.5.
        """
        # errors="blocked" aborts on invalid values; catching
        # broadly would swallow that abort and converge on
        # unvalidated config.
        config = self.load_config(pihole_config.PiholeConfig, errors="blocked")

        # Error state needs `--force`, which skips the `remove`
        # handler. See ADR-0005 §2.9.
        try:
            match _intent_from(
                config=config,
                secrets=self._ensure_password(),
                relations=self._tls_intent(),
                exporter_needed=bool(self.model.relations.get(COS_AGENT_RELATION)),
            ):
                case pihole_state.NoIntentYet():
                    logger.info("no admin password available yet; waiting for the leader")
                    return
                case pihole_state.PiholeIntent() as intent:
                    self._advertise_ports(intent)
                    state = pihole_state.fetch(self._pihole, intent.admin_password)
                    for outcome in pihole_state.compute(state, intent):
                        self._apply(outcome)

                    self._report_version(state)

                case _ as unreachable:
                    assert_never(unreachable)
        except WORKLOAD_ERRORS as err:
            # A push status: the daemon may be healthy while one
            # operation silently failed. See ADR-0005 §2.4.
            logger.error("reconcile failed: %s", err)
            self._reconcile_failure = pihole_state.Blocked(str(err))

    def _apply(self, outcome: pihole_state.PiholeOutcome) -> None:
        """Perform one decided outcome.

        Exhaustive by construction: `tox -e static` fails if a new
        member has no branch here. See ADR-0003 §2.5.
        """
        logger.info("applying %s.", outcome)
        match outcome:
            case pihole_state.ReleasePort53():
                resolved.disable_stub_listener()
            case pihole_state.InstallSnap():
                self._pihole.install()
            case pihole_state.HoldSnapRefresh():
                self._pihole.hold_refresh()
            case pihole_state.ConnectPlugs(plugs=plugs):
                self._pihole.connect_plugs(plugs)
            case pihole_state.SetNtpServer(active=active):
                self._pihole.set_ntp_server(active=active)
            case pihole_state.SetAdminPassword(password=password):
                self._pihole.set_password(password)
            case pihole_state.StartFTL():
                self._pihole.start(enable=True)
            case pihole_state.RestartFTL():
                self._pihole.restart()
            case pihole_state.AwaitAPI(timeout=timeout):
                self._pihole.await_api(timeout)
            case pihole_state.SetFTLConfig(config=config, password=password):
                self._pihole.apply_ftl_config(password=password, config=dict(config))
                self._config_write_applied = True
            case pihole_state.WaitForDhcpBind(timeout=timeout):
                self._pihole.wait_for_dhcp_bind(timeout)
            case pihole_state.WriteGravityTimer(schedule=schedule):
                self._pihole.write_gravity_timer(schedule)
            case pihole_state.RemoveGravityTimer():
                self._pihole.remove_gravity_timer()
            case pihole_state.WriteTLSCertificate(pem=pem):
                self._pihole.write_tls_certificate(pem)
            case pihole_state.RemoveTLSCertificate():
                self._pihole.remove_tls_certificate()
            case pihole_state.VerifyServedTLS(timeout=timeout):
                self._pihole.verify_served_tls(timeout)
            case pihole_state.InstallExporterSnap():
                self._exporter.install()
            case pihole_state.RemoveExporterSnap():
                self._exporter.remove()
            case pihole_state.WriteExporterDropIn(password=password):
                self._exporter.write_drop_in(password=password)
            case pihole_state.RemoveExporterDropIn():
                self._exporter.remove_drop_in()
            case pihole_state.StartExporter():
                self._exporter.start()
            case pihole_state.RestartExporter():
                self._exporter.restart()
            case pihole_state.AwaitExporterMetrics(timeout=timeout):
                self._exporter.await_metrics(timeout)
            case pihole_state.Noop():
                logger.debug("converged: nothing to do.")
            case _ as unreachable:
                assert_never(unreachable)

    def _advertise_ports(self, intent: pihole_state.PiholeIntent) -> None:
        """Tell Juju which ports this intent serves.

        NTP and DHCP only when enabled. See ADR-0006 §2.8.
        """
        self.unit.set_ports(
            *(ops.Port(proto, num) for proto, num in pihole_state.open_ports(intent))
        )

    def _report_version(self, state: pihole_state.PiholeState) -> None:
        """Show the Pi-hole version, not the charm's, in the status."""
        match state:
            case pihole_state.SnapPresent(version=str() as version):
                self.unit.set_workload_version(version)
            case pihole_state.SnapAbsent() | pihole_state.SnapPresent():
                pass
            case _ as unreachable:
                assert_never(unreachable)

    def _on_collect_status(self, event: ops.CollectStatusEvent) -> None:
        """Report the unit's status.

        Must not mutate. The decision is pure; this only fetches,
        converts, and adds. See ADR-0005 §2.4 and ADR-0006 §2.9.
        """
        config = self.load_config(pihole_config.PiholeConfig, errors="blocked")
        match _intent_from(
            config=config,
            secrets=self._read_password(),
            relations=self._tls_intent(),
            exporter_needed=bool(self.model.relations.get(COS_AGENT_RELATION)),
        ):
            case pihole_state.NoIntentYet():
                report = pihole_state.status_without_intent(self._reconcile_failure)
            case pihole_state.PiholeIntent() as intent:
                state = pihole_state.fetch_settled(self._pihole, intent.admin_password)
                report = pihole_state.status_plan(
                    state,
                    intent,
                    self._reconcile_failure,
                    config_write_applied=self._config_write_applied,
                )
            case _ as unreachable:
                assert_never(unreachable)

        for status in report.statuses:
            event.add_status(_to_ops(status))

        match report:
            case pihole_state.Report():
                return
            case pihole_state.ReportThenDiagnose():
                pass
            case _ as unreachable:
                assert_never(unreachable)

        # snap-check exit codes: 0 healthy, 1 config error, 2 runtime
        # error. See snap-constraints §7.3.
        try:
            result = self._pihole.snap_check()
        except pihole.PiholeError as err:
            event.add_status(ops.BlockedStatus(str(err)))
            return
        diagnostic = pihole_state.snap_check_status(result)
        if diagnostic is not None:
            event.add_status(_to_ops(diagnostic))

    def _on_remove(self, _: ops.RemoveEvent) -> None:
        """Return the machine to a usable state before the unit goes.

        A failure is re-raised: nothing left to converge afterwards.
        See ADR-0005 §2.9. The exporter drop-in carries the admin
        password — it must be cleaned up the same way the resolved
        drop-in is (B2).
        """
        logger.info("Removing: cleaning up the exporter and restoring DNS.")
        try:
            self._exporter.remove_drop_in()
        except pihole_exporter.PiholeExporterError as err:
            logger.error(
                "Could not remove the exporter drop-in: %s. Remove it by hand: rm -f %s",
                err,
                pihole_state.EXPORTER_DROP_IN,
            )
        try:
            self._exporter.remove()
        except pihole_exporter.PiholeExporterError as err:
            logger.error(
                "Could not remove the exporter snap: %s. Remove it by hand: snap remove %s",
                err,
                pihole_state.EXPORTER_SNAP_NAME,
            )
        try:
            resolved.restore()
        except resolved.ResolvedError as err:
            logger.error("Could not restore host DNS: %s", err)
            raise

    def _on_get_admin_password(self, event: ops.ActionEvent) -> None:
        """Return the admin UI password from the charm-owned secret."""
        password = self._read_password()
        if password is None:
            event.fail(
                "no admin password has been generated yet; "
                "wait for the unit to reach active/idle and try again"
            )
            return
        event.set_results({ADMIN_PASSWORD_FIELD: password})

    def _on_rotate_admin_password(self, event: ops.ActionEvent) -> None:
        """Generate a new admin password, store it, and apply it.

        Takes no parameters. See ADR-0007 §4.4.
        """
        if not self.unit.is_leader():
            event.fail("only the leader can rotate the admin password; run it on the leader unit")
            return

        password = secrets.token_urlsafe(ADMIN_PASSWORD_BYTES)
        try:
            # A fresh random value is the entire point of rotating.
            self._store_password(password)  # databag-order: ignore
            self._pihole.set_password(password)
        except (ops.SecretNotFoundError, *WORKLOAD_ERRORS) as err:
            event.fail(f"the password was not rotated: {err}")
            return

        # If the exporter is installed, the new password must reach its
        # drop-in before the next scrape — a stale password wedges it
        # (rejected SID → failed re-auth). See ADR-0008 §2.2.
        if self._exporter.revision() is not None:
            try:
                self._exporter.write_drop_in(password=password)
                # Restart, not start: the Environment= drop-in is read
                # at process start, and snap start is a no-op on an
                # active service (B1).
                self._exporter.restart()
            except pihole_exporter.PiholeExporterError as err:
                logger.warning("could not update the exporter after password rotation: %s", err)
                # Non-fatal: the next reconcile will detect the drop-in
                # drift and emit RestartExporter to recover (B1).

        problem = pihole_state.password_problem(self._pihole.admin_password_state(password))
        if problem is not None:
            event.fail(f"the new password was written but not confirmed: {problem}")
            return
        event.set_results({"result": "the admin UI password has been rotated"})

    def _on_snap_check(self, event: ops.ActionEvent) -> None:
        """Run snap-check and return its outcome verbatim."""
        try:
            result = self._pihole.snap_check()
        except pihole.PiholeError as err:
            event.fail(str(err))
            return
        match result:
            case pihole_state.SnapCheckOk():
                event.set_results({"exit-code": "0", "output": "all checks passed"})
            case pihole_state.SnapCheckConfigError(output=output):
                event.set_results({"exit-code": "1", "output": output})
            case pihole_state.SnapCheckRuntimeError(output=output):
                event.set_results({"exit-code": "2", "output": output})
            case _ as unreachable:
                assert_never(unreachable)

    def _on_update_gravity(self, event: ops.ActionEvent) -> None:
        """Refresh blocklists now instead of waiting for the timer.

        ``force`` (default false) passes ``--force`` to ``pihole -g``
        for a full rebuild.
        """
        params = event.load_params(pihole_config.UpdateGravityParams, errors="fail")
        try:
            self._pihole.update_gravity(force=params.force)
        except pihole.PiholeError as err:
            event.fail(f"gravity update failed: {err}")
            return
        event.set_results({"result": "gravity update completed"})

    def _on_free_port_53(self, event: ops.ActionEvent) -> None:
        """Re-run the port-53 freeing procedure and verify it worked.

        Idempotent. Runs snap-check afterwards: code 2 means the port
        is still occupied.
        """
        try:
            resolved.disable_stub_listener()
        except resolved.ResolvedError as err:
            event.fail(str(err))
            return
        try:
            result = self._pihole.snap_check()
        except pihole.PiholeError as err:
            event.fail(str(err))
            return
        match result:
            case pihole_state.SnapCheckRuntimeError(output=output):
                event.fail(
                    f"port 53 is still not free after writing the resolved drop-in; "
                    f"snap-check says: {output}"
                )
            case pihole_state.SnapCheckOk() | pihole_state.SnapCheckConfigError():
                event.set_results({"result": "port 53 has been freed for Pi-hole"})
            case _ as unreachable:
                assert_never(unreachable)

    def _ensure_password(self) -> str | None:
        """Return the admin password, minting one if none exists yet.

        Minted once; a follower returns the leader's or None.
        """
        existing = self._read_password()
        if existing is not None:
            return existing
        if not self.unit.is_leader():
            return None

        password = secrets.token_urlsafe(ADMIN_PASSWORD_BYTES)
        self._store_password(password)  # databag-order: ignore
        return password

    def _read_password(self) -> str | None:
        """Read the charm-owned secret by label, never by stored ID."""
        try:
            secret = self.model.get_secret(label=ADMIN_PASSWORD_LABEL)
            # peek_content always returns the latest revision.
            return secret.peek_content().get(ADMIN_PASSWORD_FIELD)
        except ops.SecretNotFoundError:
            return None

    def _store_password(self, password: str) -> None:
        """Write the password to an app-owned secret, and read it back.

        Raises:
            pihole.PiholeError: The password is not readable back
                afterwards.
        """
        content = {ADMIN_PASSWORD_FIELD: password}
        try:
            self.model.get_secret(label=ADMIN_PASSWORD_LABEL).set_content(content)
        except ops.SecretNotFoundError:
            # App-owned, so every unit can read it and it survives unit
            # replacement. Only the leader may create it.
            self.app.add_secret(content, label=ADMIN_PASSWORD_LABEL)

        if self._read_password() != password:
            raise pihole.PiholeError(
                operation="storing the admin password in a Juju secret",
                expected="the new password to be readable",
                actual="the secret still holds something else",
                remedy="check `juju secrets` and that this unit is the leader",
            )

    def _tls_certificate_requests(
        self,
    ) -> list[tls_certificates.CertificateRequestAttributes]:
        """Build the CSR identity from this unit's address.

        The ``certificates`` binding provides the address; when the
        relation does not exist yet the binding is absent and the SANs
        are empty — the library publishes nothing with zero relations.
        See ADR-0011 §4.3.
        """
        sans_ip: set[str] = set()
        try:
            binding = self.model.get_binding(CERTIFICATES_RELATION)
            addr = str(binding.network.bind_address)
            if addr:
                sans_ip.add(addr)
        except ops.ModelError:
            pass

        return [
            tls_certificates.CertificateRequestAttributes(
                common_name=next(iter(sans_ip), ""),
                sans_ip=sans_ip,
                sans_dns={"pi.hole"},
            )
        ]

    def _tls_intent(self) -> pihole_state.TLSIntent:
        """Build the TLS slice of intent from relation state.

        Read-only: safe to call from ``collect_unit_status``. See
        ADR-0011 §4.4.
        """
        if not self.model.relations.get(CERTIFICATES_RELATION):
            return pihole_state.TLSOff()

        # Provider-side request errors surface as Blocked naming the
        # provider and carrying its message verbatim. They self-clear:
        # if the provider later succeeds the cert arrives and the unit
        # returns to Active. See ADR-0011 §4.4.

        if errors := self._tls.get_request_errors():
            provider_error = errors[0].error
            provider_name = provider_error.provider or CERTIFICATES_RELATION
            message = (
                f"TLS certificate request denied by provider "
                f"'{provider_name}': {provider_error.message}"
            )
            return pihole_state.TLSPending(provider_error=message)

        assigned, _key = self._tls.get_assigned_certificates(mode=tls_certificates.Mode.UNIT)
        if not assigned:
            return pihole_state.TLSPending()

        # The first assigned certificate wins. See ADR-0011 §4.4.
        provider_cert = assigned[0]
        pem = pihole_state.assemble_tls_pem(
            leaf=str(provider_cert.certificate),
            chain=[str(cert) for cert in provider_cert.chain],
            key=str(_key) if _key is not None else "",
        )
        return pihole_state.TLSReady(pem=pem)


def _intent_from(
    config: pihole_config.PiholeConfig,
    secrets: str | None,
    relations: pihole_state.TLSIntent,
    *,
    exporter_needed: bool = False,
) -> pihole_state.DeclaredIntent:
    """Assemble the intent from Juju sources.

    Each parameter is its source's contribution: `config` is the
    validated model, `secrets` is the admin-password secret's
    content (read or ensured by the caller — the rule-7 split),
    `relations` is the certificates relation's slice, parsed by the
    requirer library, and `exporter_needed` is whether the cos-agent
    relation is present (ADR-0008 §2.2). `NoIntentYet` without a
    password — a follower waiting for the leader. See ADR-0005 §2.6
    and docs/pattern.md.
    """
    if secrets is None:
        return pihole_state.NoIntentYet()
    return pihole_state.PiholeIntent(
        admin_password=secrets,
        tls=relations,
        exporter_needed=exporter_needed,
        **config.intent_fields(),
    )


def _to_ops(status: pihole_state.UnitStatus) -> ops.StatusBase:
    """Convert a core status value into the ops status it reports."""
    match status:
        case pihole_state.Active(message=message):
            return ops.ActiveStatus(message)
        case pihole_state.Maintenance(message=message):
            return ops.MaintenanceStatus(message)
        case pihole_state.Blocked(message=message):
            return ops.BlockedStatus(message)
        case _ as unreachable:
            assert_never(unreachable)


if __name__ == "__main__":  # pragma: nocover
    ops.main(PiholeCharm)
