"""Local DNS records integration tests (Stage 9, ADR-0006 §2.13).

The parsed TOML value is not enough: the records must resolve, a change
must not restart FTL, and clearing must stop answering. These tests
read the unit's real state rather than trusting an exit code.
"""

import time

import jubilant

from tests.integration.conftest import (
    APP_NAME,
    APPLIED,
    DEPLOY_TIMEOUT,
    NOOP,
    cli_password,
    ftl_pid,
    logged,
    restart_lines,
    set_dns_hosts_out_of_band,
    settled,
    toml_value,
)

LOCAL_DOMAIN = "home.arpa"
DNS_TIMEOUT = 60


def apply_records(deployed: jubilant.Juju, records: str) -> None:
    """Set the managed domain and records, then settle."""
    deployed.config(
        APP_NAME,
        {"local-domain": LOCAL_DOMAIN, "local-dns-records": records},
    )
    deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)


def wait_for_dns(
    deployed: jubilant.Juju,
    qtype: str,
    name: str,
    expected: str,
    timeout: int = DNS_TIMEOUT,
) -> None:
    """Wait until dig returns the expected address."""
    deadline = time.monotonic() + timeout
    answer = ""
    while time.monotonic() < deadline:
        result = deployed.exec(
            f"dig +short @127.0.0.1 {qtype} {name}",
            unit=f"{APP_NAME}/0",
        )
        answer = result.stdout.strip()
        if answer == expected:
            return
        time.sleep(1)
    assert answer == expected, f"expected {expected!r} for {qtype} {name}, got {answer!r}"


def wait_for_no_dns(
    deployed: jubilant.Juju,
    qtype: str,
    name: str,
    timeout: int = DNS_TIMEOUT,
) -> None:
    """Wait until dig returns no address."""
    deadline = time.monotonic() + timeout
    answer = ""
    while time.monotonic() < deadline:
        result = deployed.exec(
            f"dig +short @127.0.0.1 {qtype} {name}",
            unit=f"{APP_NAME}/0",
        )
        answer = result.stdout.strip()
        if not answer:
            return
        time.sleep(1)
    assert not answer, f"expected no answer for {qtype} {name}, got {answer!r}"


def test_default_local_dns_records_is_untouched(deployed: jubilant.Juju):
    # GIVEN local-dns-records unset and one record written out of band
    deployed.config(
        APP_NAME,
        {"local-domain": LOCAL_DOMAIN, "local-dns-records": ""},
    )
    deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)
    out_of_band = ["192.0.2.50 out-of-band.home.arpa"]
    set_dns_hosts_out_of_band(deployed, out_of_band)
    assert toml_value(deployed, "dns", "hosts") == out_of_band

    # WHEN a real reconcile is driven
    applies_before = logged(deployed, APPLIED)
    noops_before = logged(deployed, NOOP)
    hosts_writes_before = logged(deployed, "dns.hosts")
    deployed.model_config({"update-status-hook-interval": "10s"})
    try:
        time.sleep(35)
        status = deployed.wait(
            settled,
            error=jubilant.any_blocked,
            timeout=DEPLOY_TIMEOUT,
        )
    finally:
        deployed.model_config({"update-status-hook-interval": "5m"})

    # THEN reconciles ran, applied nothing, and left the record alone
    assert logged(deployed, NOOP) > noops_before
    assert logged(deployed, APPLIED) == applies_before
    assert logged(deployed, "dns.hosts") == hosts_writes_before
    assert toml_value(deployed, "dns", "hosts") == out_of_band

    # AND the status message reports the records as not managed
    unit = status.apps[APP_NAME].units[f"{APP_NAME}/0"]
    assert unit.workload_status.current == "active"
    assert "not managed" in unit.workload_status.message


def test_local_dns_records_are_applied_and_resolve(deployed: jubilant.Juju):
    # GIVEN an IPv4 record, an IPv6 record, and a short name
    records = [
        "192.0.2.10 alpha.home.arpa",
        "2001:db8::10 beta.home.arpa",
        "192.0.2.11 gamma.home.arpa",
    ]
    apply_records(
        deployed,
        "\n".join(
            (
                "192.0.2.10 alpha.home.arpa",
                "2001:db8::10 beta.home.arpa",
                "192.0.2.11 gamma",
            )
        ),
    )

    # THEN they land in order with the short name expanded
    assert toml_value(deployed, "dns", "hosts") == records

    # AND the addresses resolve through the daemon
    wait_for_dns(deployed, "A", "alpha.home.arpa", "192.0.2.10")
    wait_for_dns(deployed, "AAAA", "beta.home.arpa", "2001:db8::10")
    wait_for_dns(deployed, "A", "gamma.home.arpa", "192.0.2.11")


def test_changing_local_dns_records_does_not_restart_ftl(
    deployed: jubilant.Juju,
):
    # GIVEN a unit serving one managed record
    apply_records(deployed, "192.0.2.20 one.home.arpa")
    pid_before = ftl_pid(deployed)
    cli_before = cli_password(deployed)
    restarts_before = restart_lines(deployed)

    # WHEN the records change
    records = "192.0.2.20 one.home.arpa\n192.0.2.21 two.home.arpa"
    deployed.config(APP_NAME, {"local-dns-records": records})
    deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)

    # THEN the new list landed in pihole.toml
    assert toml_value(deployed, "dns", "hosts") == [
        "192.0.2.20 one.home.arpa",
        "192.0.2.21 two.home.arpa",
    ]

    # AND the newly added record resolves
    wait_for_dns(deployed, "A", "two.home.arpa", "192.0.2.21")

    # AND FTL did not restart in place: cli_pw unchanged and no new line
    assert cli_password(deployed) == cli_before
    assert restart_lines(deployed) == restarts_before

    # Service-level guard only; in-place restarts keep MainPID.
    assert ftl_pid(deployed) == pid_before


def test_empty_list_clears_local_dns_records(deployed: jubilant.Juju):
    # GIVEN a record that resolves
    apply_records(deployed, "192.0.2.30 gone.home.arpa")
    wait_for_dns(deployed, "A", "gone.home.arpa", "192.0.2.30")

    # WHEN the literal [] is configured
    deployed.config(APP_NAME, {"local-dns-records": "[]"})
    deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)

    # THEN the list is empty and the name no longer resolves
    assert toml_value(deployed, "dns", "hosts") == []
    wait_for_no_dns(deployed, "A", "gone.home.arpa")


def test_invalid_local_dns_records_blocks_and_preserves_value(
    deployed: jubilant.Juju,
):
    # GIVEN a unit holding one valid managed record
    apply_records(deployed, "192.0.2.40 keep.home.arpa")
    previous = toml_value(deployed, "dns", "hosts")

    # WHEN an invalid value is configured
    deployed.config(
        APP_NAME,
        {"local-dns-records": "not-an-ip bad.home.arpa"},
    )
    status = deployed.wait(
        lambda status: any(
            unit.workload_status.current == "blocked"
            and "local-dns-records" in unit.workload_status.message
            for unit in status.apps[APP_NAME].units.values()
        ),
        timeout=DEPLOY_TIMEOUT,
    )

    # THEN the unit is blocked naming the option
    unit = status.apps[APP_NAME].units[f"{APP_NAME}/0"]
    assert unit.workload_status.current == "blocked"
    assert "local-dns-records" in unit.workload_status.message

    # AND the previous records are intact
    assert toml_value(deployed, "dns", "hosts") == previous

    # WHEN a valid value is restored
    # (the starting Blocked is expected, so it is not an error)
    deployed.config(
        APP_NAME,
        {"local-dns-records": "192.0.2.40 keep.home.arpa"},
    )
    status = deployed.wait(settled, timeout=DEPLOY_TIMEOUT)

    # THEN the unit returns to active with the records intact
    unit = status.apps[APP_NAME].units[f"{APP_NAME}/0"]
    assert unit.workload_status.current == "active"
    assert toml_value(deployed, "dns", "hosts") == previous


def test_converged_local_dns_records_reconcile_applies_nothing(
    deployed: jubilant.Juju,
):
    # GIVEN a unit whose records are already applied
    apply_records(deployed, "192.0.2.60 steady.home.arpa")
    applies_before = logged(deployed, APPLIED)
    noops_before = logged(deployed, NOOP)

    # WHEN another reconcile is driven
    deployed.config(
        APP_NAME,
        {"local-dns-records": "192.0.2.60 steady.home.arpa"},
    )
    deployed.model_config({"update-status-hook-interval": "10s"})
    try:
        time.sleep(35)
        deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)
    finally:
        deployed.model_config({"update-status-hook-interval": "5m"})

    # THEN reconciles ran and the charm applied nothing
    assert logged(deployed, NOOP) > noops_before
    assert logged(deployed, APPLIED) == applies_before
    assert toml_value(deployed, "dns", "hosts") == ["192.0.2.60 steady.home.arpa"]
