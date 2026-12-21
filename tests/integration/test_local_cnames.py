"""Local CNAME integration tests (Stage 9, ADR-0006 §2.16).

The parsed TOML value is not enough: the alias must resolve to the
target's address, a change must restart FTL in place, and clearing must
stop answering. These tests read the unit's real state rather than
trusting an exit code.
"""

import time

import jubilant
import pytest

from tests.integration.conftest import (
    APP_NAME,
    APPLIED,
    DEPLOY_TIMEOUT,
    DNS_TIMEOUT,
    FTL_LOG,
    NOOP,
    cli_password,
    ftl_pid,
    logged,
    restart_lines,
    set_cname_records_out_of_band,
    settled,
    toml_value,
    wait_for_answer,
    wait_for_no_dns,
)

LOCAL_DOMAIN = "home.arpa"
IPV4_RECORD = "192.0.2.10 alpha.home.arpa"
IPV6_RECORD = "2001:db8::10 beta.home.arpa"
RECORDS = "\n".join((IPV4_RECORD, IPV6_RECORD))
CNAME_V4 = "web.home.arpa,alpha.home.arpa"
CNAME_V6 = "web6.home.arpa,beta.home.arpa"
CNAME_TTL = "ttl.home.arpa,alpha.home.arpa,300"
CNAME_TTL_SECONDS = "300"
RESTART_REASON = "dnsmasq config changed"
RESTART_TIMEOUT = 30


@pytest.fixture(autouse=True)
def restore_workable_configuration(deployed: jubilant.Juju):
    """Restore a clean configuration after each test."""
    yield
    deployed.config(
        APP_NAME,
        {
            "local-domain": LOCAL_DOMAIN,
            "local-dns-records": "[]",
            "local-cnames": "[]",
        },
    )
    deployed.wait(settled, timeout=DEPLOY_TIMEOUT)


def apply_cnames(
    deployed: jubilant.Juju,
    cnames: str,
    *,
    records: str = RECORDS,
) -> None:
    """Set the managed domain, records and CNAMEs, then settle."""
    deployed.config(
        APP_NAME,
        {
            "local-domain": LOCAL_DOMAIN,
            "local-dns-records": records,
            "local-cnames": cnames,
        },
    )
    deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)


def wait_for_cname_address(
    deployed: jubilant.Juju,
    qtype: str,
    alias: str,
    expected: str,
    timeout: int = DNS_TIMEOUT,
) -> None:
    """Wait until a query for the alias returns the target's address."""
    query = f"dig +time=2 +tries=1 +short @127.0.0.1 {qtype} {alias} || true"
    deadline = time.monotonic() + timeout
    answer = ""
    while time.monotonic() < deadline:
        result = deployed.exec(query, unit=f"{APP_NAME}/0")
        answer = result.stdout.strip()
        lines = [line.strip() for line in answer.splitlines() if line.strip()]
        if expected in lines:
            return
        time.sleep(1)
    log = deployed.exec(
        f"grep -Ei 'cname|dnsmasq|error|fail' {FTL_LOG} | tail -n 80 || true",
        unit=f"{APP_NAME}/0",
    ).stdout
    raise AssertionError(
        f"query {query!r} for {alias!r} did not return {expected!r}; "
        f"answer was {answer!r}; relevant FTL.log lines:\n{log}"
    )


def wait_for_served_cname_ttl(
    deployed: jubilant.Juju,
    alias: str,
    stored_ttl: str,
    timeout: int = DNS_TIMEOUT,
) -> None:
    """Wait until a CNAME answer serves the stored TTL, or name both."""
    query = f"dig +time=2 +tries=1 +noall +answer @127.0.0.1 CNAME {alias} || true"
    deadline = time.monotonic() + timeout
    answer = ""
    served: str | None = None
    while time.monotonic() < deadline:
        result = deployed.exec(query, unit=f"{APP_NAME}/0")
        answer = result.stdout.strip()
        for line in answer.splitlines():
            fields = line.split()
            if (
                len(fields) >= 5
                and fields[0].rstrip(".") == alias.rstrip(".")
                and fields[2] == "IN"
                and fields[3] == "CNAME"
            ):
                served = fields[1]
                break
        if served is not None:
            break
        time.sleep(1)
    assert served is not None, (
        f"query {query!r} for {alias!r} returned no CNAME answer; answer was {answer!r}"
    )
    assert served == stored_ttl, (
        f"query {query!r} for {alias!r} served TTL {served!r}, "
        f"but pihole.toml stores {stored_ttl!r}"
    )


def test_local_cname_alias_resolves_to_ipv4_and_ipv6_targets(
    deployed: jubilant.Juju,
):
    # GIVEN IPv4 and IPv6 local records and an alias for each
    apply_cnames(deployed, "\n".join((CNAME_V4, CNAME_V6)))

    # THEN the aliases land in pihole.toml in written order
    assert toml_value(deployed, "dns", "cnameRecords") == [CNAME_V4, CNAME_V6]

    # AND each alias query returns the target's address
    wait_for_cname_address(deployed, "A", "web.home.arpa", "192.0.2.10")
    wait_for_cname_address(deployed, "AAAA", "web6.home.arpa", "2001:db8::10")


def test_local_cname_ttl_is_read_back(deployed: jubilant.Juju):
    # GIVEN a CNAME entry carrying a TTL
    apply_cnames(deployed, CNAME_TTL)

    # THEN the TTL is stored with the entry
    assert toml_value(deployed, "dns", "cnameRecords") == [CNAME_TTL]

    # AND the unit serves that TTL on the CNAME answer
    wait_for_cname_address(deployed, "A", "ttl.home.arpa", "192.0.2.10")
    wait_for_served_cname_ttl(deployed, "ttl.home.arpa", CNAME_TTL_SECONDS)


def test_changing_local_cnames_restarts_ftl_in_place(
    deployed: jubilant.Juju,
):
    # GIVEN a unit serving one managed CNAME
    apply_cnames(deployed, CNAME_V4)
    wait_for_cname_address(deployed, "A", "web.home.arpa", "192.0.2.10")
    pid_before = ftl_pid(deployed)
    cli_before = cli_password(deployed)
    restarts_before = restart_lines(deployed)

    # WHEN the CNAME entry changes
    deployed.config(APP_NAME, {"local-cnames": CNAME_TTL})
    deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)

    # THEN the new entry landed in pihole.toml
    assert toml_value(deployed, "dns", "cnameRecords") == [CNAME_TTL]

    # AND FTL reports restarting in place for that reason
    deadline = time.monotonic() + RESTART_TIMEOUT
    new_restarts: list[str] = []
    while time.monotonic() < deadline:
        lines = restart_lines(deployed)
        if len(lines) > len(restarts_before):
            new_restarts = lines[len(restarts_before) :]
            if any(RESTART_REASON in line for line in new_restarts):
                break
        time.sleep(1)
    assert any(RESTART_REASON in line for line in new_restarts), (
        f"no new restart line with {RESTART_REASON!r}: {new_restarts}"
    )

    # AND cli_pw rotated, the verified restart indicator
    deadline = time.monotonic() + RESTART_TIMEOUT
    cli_after = cli_before
    while time.monotonic() < deadline:
        cli_after = cli_password(deployed)
        if cli_after != cli_before:
            break
        time.sleep(1)
    assert cli_after != cli_before

    # AND the service-level MainPID stayed put
    assert ftl_pid(deployed) == pid_before

    # AND DNS answers afterwards
    wait_for_cname_address(deployed, "A", "ttl.home.arpa", "192.0.2.10")


def test_default_local_cnames_leaves_key_untouched_and_reports_note(
    deployed: jubilant.Juju,
):
    # GIVEN local-cnames unset and one alias written out of band
    deployed.config(
        APP_NAME,
        {
            "local-domain": LOCAL_DOMAIN,
            "local-dns-records": RECORDS,
            "local-cnames": "",
        },
    )
    deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)
    out_of_band = [CNAME_V4]
    set_cname_records_out_of_band(deployed, out_of_band)
    assert toml_value(deployed, "dns", "cnameRecords") == out_of_band
    wait_for_cname_address(deployed, "A", "web.home.arpa", "192.0.2.10")

    # WHEN a real reconcile is driven
    applies_before = logged(deployed, APPLIED)
    noops_before = logged(deployed, NOOP)
    key_writes_before = logged(deployed, "dns.cnameRecords")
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

    # THEN reconciles ran, applied nothing, and left the alias alone
    assert logged(deployed, NOOP) > noops_before
    assert logged(deployed, APPLIED) == applies_before
    assert logged(deployed, "dns.cnameRecords") == key_writes_before
    assert toml_value(deployed, "dns", "cnameRecords") == out_of_band

    # AND the status message reports the aliases as not managed
    unit = status.apps[APP_NAME].units[f"{APP_NAME}/0"]
    assert unit.workload_status.current == "active"
    assert "not managed" in unit.workload_status.message
    assert "local-cnames" in unit.workload_status.message


def test_empty_list_clears_local_cnames(deployed: jubilant.Juju):
    # GIVEN an alias that resolves
    apply_cnames(deployed, CNAME_V4)
    wait_for_cname_address(deployed, "A", "web.home.arpa", "192.0.2.10")

    # WHEN the literal [] is configured
    deployed.config(APP_NAME, {"local-cnames": "[]"})
    deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)

    # THEN the list is empty and the alias no longer resolves
    assert toml_value(deployed, "dns", "cnameRecords") == []
    wait_for_no_dns(deployed, "A", "web.home.arpa", expect_rcode="NXDOMAIN")

    # AND FTL is still answering for another name at that moment
    assert wait_for_answer(deployed, "A", "pi.hole")


def test_invalid_local_cnames_blocks_and_preserves_value(
    deployed: jubilant.Juju,
):
    # GIVEN a unit holding one valid managed alias
    apply_cnames(deployed, CNAME_V4)
    previous = toml_value(deployed, "dns", "cnameRecords")

    # WHEN an invalid value is configured
    deployed.config(
        APP_NAME,
        {"local-cnames": "loop.home.arpa,loop.home.arpa"},
    )
    status = deployed.wait(
        lambda status: any(
            unit.workload_status.current == "blocked"
            and "local-cnames" in unit.workload_status.message
            for unit in status.apps[APP_NAME].units.values()
        ),
        timeout=DEPLOY_TIMEOUT,
    )

    # THEN the unit is blocked naming the option
    unit = status.apps[APP_NAME].units[f"{APP_NAME}/0"]
    assert unit.workload_status.current == "blocked"
    assert "local-cnames" in unit.workload_status.message

    # AND the previous aliases are intact
    assert toml_value(deployed, "dns", "cnameRecords") == previous

    # WHEN a valid value is restored
    # (the starting Blocked is expected, so it is not an error)
    deployed.config(APP_NAME, {"local-cnames": CNAME_V4})
    status = deployed.wait(settled, timeout=DEPLOY_TIMEOUT)

    # THEN the unit returns to active with the aliases intact
    unit = status.apps[APP_NAME].units[f"{APP_NAME}/0"]
    assert unit.workload_status.current == "active"
    assert toml_value(deployed, "dns", "cnameRecords") == previous


def test_converged_local_cnames_reconcile_applies_nothing(
    deployed: jubilant.Juju,
):
    # GIVEN a unit whose alias is already applied
    apply_cnames(deployed, CNAME_V4)
    applies_before = logged(deployed, APPLIED)
    noops_before = logged(deployed, NOOP)

    # WHEN another reconcile is driven
    deployed.config(APP_NAME, {"local-cnames": CNAME_V4})
    deployed.model_config({"update-status-hook-interval": "10s"})
    try:
        time.sleep(35)
        deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)
    finally:
        deployed.model_config({"update-status-hook-interval": "5m"})

    # THEN reconciles ran and the charm applied nothing
    assert logged(deployed, NOOP) > noops_before
    assert logged(deployed, APPLIED) == applies_before
    assert toml_value(deployed, "dns", "cnameRecords") == [CNAME_V4]
