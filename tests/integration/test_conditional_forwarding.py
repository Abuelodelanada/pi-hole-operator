"""Conditional forwarding integration tests (Stage 9, ADR-0006 §2.14).

The parsed TOML value is not enough: the forwarding route must resolve
a public name while the general upstream is dead, reverse lookups must
work, and clearing must stop resolving. These tests read the unit's real
state rather than trusting an exit code.
"""

import time

import jubilant
import pytest

from tests.integration.conftest import (
    APP_NAME,
    APPLIED,
    DEPLOY_TIMEOUT,
    DNS_TIMEOUT,
    NOOP,
    cli_password,
    ftl_pid,
    logged,
    restart_lines,
    set_rev_servers_out_of_band,
    settled,
    toml_value,
    wait_for_no_dns,
)

PUBLIC_UPSTREAM = "1.1.1.1"
DEAD_UPSTREAM = "192.0.2.1"
RESTART_REASON = "dnsmasq config changed"
RESTART_TIMEOUT = 30


def _answer_lines(output: str) -> str:
    """Keep DNS answer lines, dropping dig diagnostics."""
    return "\n".join(
        line for line in output.splitlines() if line.strip() and not line.lstrip().startswith(";")
    )


def wait_for_answer(
    deployed: jubilant.Juju,
    qtype: str,
    name: str,
    timeout: int = DNS_TIMEOUT,
) -> str:
    """Wait until dig returns any answer."""
    deadline = time.monotonic() + timeout
    answer = ""
    while time.monotonic() < deadline:
        result = deployed.exec(
            f"dig +time=2 +tries=1 +short @127.0.0.1 {qtype} {name} || true",
            unit=f"{APP_NAME}/0",
        )
        answer = _answer_lines(result.stdout)
        if answer:
            return answer
        time.sleep(1)
    raise AssertionError(f"expected an answer for {qtype} {name}")


@pytest.fixture(autouse=True)
def restore_workable_configuration(deployed: jubilant.Juju):
    """Restore a workable configuration after each test."""
    yield
    deployed.config(
        APP_NAME,
        {
            "upstream-dns": PUBLIC_UPSTREAM,
            "local-domain": "lan",
            "conditional-forwarding": "[]",
        },
    )
    deployed.wait(settled, timeout=DEPLOY_TIMEOUT)


def test_conditional_forwarding_resolves_domain_despite_dead_upstream(
    deployed: jubilant.Juju,
):
    # GIVEN a dead upstream and local-domain inside the forwarded domain
    deployed.config(
        APP_NAME,
        {
            "upstream-dns": DEAD_UPSTREAM,
            "local-domain": "example.com",
            "conditional-forwarding": "1.0.0.0/24,1.1.1.1,example.com",
        },
    )
    deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)

    # THEN the entry landed in pihole.toml
    assert toml_value(deployed, "dns", "revServers") == ["true,1.0.0.0/24,1.1.1.1,example.com"]

    # AND www.example.com resolves through the conditional server
    wait_for_answer(deployed, "A", "www.example.com")

    # AND example.net gets no answer from the dead general upstream
    wait_for_no_dns(deployed, "A", "example.net")

    # AND FTL is still answering for another name at that moment
    assert wait_for_answer(deployed, "A", "www.example.com")


def test_conditional_forwarding_reverse_lookup_for_range(deployed: jubilant.Juju):
    # GIVEN a reverse forwarding range served by 1.1.1.1
    deployed.config(
        APP_NAME,
        {
            "upstream-dns": DEAD_UPSTREAM,
            "conditional-forwarding": "1.1.1.0/24,1.1.1.1,example.com",
        },
    )
    deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)

    # THEN reverse lookups for the range return some name
    deadline = time.monotonic() + DNS_TIMEOUT
    answer = ""
    while time.monotonic() < deadline:
        result = deployed.exec(
            "dig +time=2 +tries=1 +short @127.0.0.1 -x 1.1.1.1 || true",
            unit=f"{APP_NAME}/0",
        )
        answer = _answer_lines(result.stdout)
        if answer:
            break
        time.sleep(1)
    assert answer, "reverse lookup returned no name"


def test_changing_conditional_forwarding_restarts_ftl_in_place(
    deployed: jubilant.Juju,
):
    # GIVEN a unit serving one conditional forwarding entry
    deployed.config(
        APP_NAME,
        {
            "upstream-dns": PUBLIC_UPSTREAM,
            "conditional-forwarding": "1.0.0.0/24,1.1.1.1,example.com",
        },
    )
    deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)
    wait_for_answer(deployed, "A", "www.example.com")
    pid_before = ftl_pid(deployed)
    cli_before = cli_password(deployed)
    restarts_before = restart_lines(deployed)

    # WHEN the conditional forwarding entry changes
    deployed.config(APP_NAME, {"conditional-forwarding": "1.0.0.0/24,1.1.1.1,example.org"})
    deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)

    # THEN the new entry landed in pihole.toml
    assert toml_value(deployed, "dns", "revServers") == ["true,1.0.0.0/24,1.1.1.1,example.org"]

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
    wait_for_answer(deployed, "A", "example.com")


def test_default_conditional_forwarding_leaves_key_untouched_and_reports_note(
    deployed: jubilant.Juju,
):
    # GIVEN the option unset and one entry written out of band
    deployed.config(
        APP_NAME,
        {
            "upstream-dns": PUBLIC_UPSTREAM,
            "conditional-forwarding": "",
        },
    )
    deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)
    out_of_band = ["true,192.0.2.0/24,192.0.2.1,home.arpa"]
    set_rev_servers_out_of_band(deployed, out_of_band)
    assert toml_value(deployed, "dns", "revServers") == out_of_band
    wait_for_answer(deployed, "A", "www.example.com")

    # WHEN a real reconcile is driven
    applies_before = logged(deployed, APPLIED)
    noops_before = logged(deployed, NOOP)
    key_writes_before = logged(deployed, "dns.revServers")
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

    # THEN reconciles ran, applied nothing, and left the entry alone
    assert logged(deployed, NOOP) > noops_before
    assert logged(deployed, APPLIED) == applies_before
    assert logged(deployed, "dns.revServers") == key_writes_before
    assert toml_value(deployed, "dns", "revServers") == out_of_band

    # AND the status message reports the entries as not managed
    unit = status.apps[APP_NAME].units[f"{APP_NAME}/0"]
    assert unit.workload_status.current == "active"
    assert "not managed" in unit.workload_status.message
    assert "conditional-forwarding" in unit.workload_status.message


def test_empty_list_clears_conditional_forwarding(deployed: jubilant.Juju):
    # GIVEN a forwarding entry that resolves www.example.com
    deployed.config(
        APP_NAME,
        {
            "upstream-dns": DEAD_UPSTREAM,
            "local-domain": "example.com",
            "conditional-forwarding": "1.0.0.0/24,1.1.1.1,example.com",
        },
    )
    deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)
    wait_for_answer(deployed, "A", "www.example.com")

    # WHEN the literal [] is configured
    deployed.config(APP_NAME, {"conditional-forwarding": "[]"})
    deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)

    # THEN the list is empty and the name no longer resolves
    assert toml_value(deployed, "dns", "revServers") == []
    wait_for_no_dns(deployed, "A", "www.example.com", expect_rcode="NXDOMAIN")

    # AND FTL is still answering for another name at that moment
    assert wait_for_answer(deployed, "A", "pi.hole")


def test_invalid_conditional_forwarding_blocks_and_preserves_value(
    deployed: jubilant.Juju,
):
    # GIVEN a unit holding one valid managed entry
    deployed.config(
        APP_NAME,
        {
            "upstream-dns": PUBLIC_UPSTREAM,
            "conditional-forwarding": "1.0.0.0/24,1.1.1.1,example.com",
        },
    )
    deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)
    previous = toml_value(deployed, "dns", "revServers")

    # WHEN an invalid value is configured
    deployed.config(
        APP_NAME,
        {"conditional-forwarding": "not-a-cidr,1.1.1.1,example.com"},
    )
    status = deployed.wait(
        lambda status: any(
            unit.workload_status.current == "blocked"
            and "conditional-forwarding" in unit.workload_status.message
            for unit in status.apps[APP_NAME].units.values()
        ),
        timeout=DEPLOY_TIMEOUT,
    )

    # THEN the unit is blocked naming the option
    unit = status.apps[APP_NAME].units[f"{APP_NAME}/0"]
    assert unit.workload_status.current == "blocked"
    assert "conditional-forwarding" in unit.workload_status.message

    # AND the previous entries are intact
    assert toml_value(deployed, "dns", "revServers") == previous

    # WHEN a valid value is restored
    # (the starting Blocked is expected, so it is not an error)
    deployed.config(
        APP_NAME,
        {"conditional-forwarding": "1.0.0.0/24,1.1.1.1,example.com"},
    )
    status = deployed.wait(settled, timeout=DEPLOY_TIMEOUT)

    # THEN the unit returns to active with the entries intact
    unit = status.apps[APP_NAME].units[f"{APP_NAME}/0"]
    assert unit.workload_status.current == "active"
    assert toml_value(deployed, "dns", "revServers") == previous


def test_converged_conditional_forwarding_reconcile_applies_nothing(
    deployed: jubilant.Juju,
):
    # GIVEN a unit whose forwarding entry is already applied
    deployed.config(
        APP_NAME,
        {
            "upstream-dns": PUBLIC_UPSTREAM,
            "conditional-forwarding": "1.0.0.0/24,1.1.1.1,example.com",
        },
    )
    deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)
    applies_before = logged(deployed, APPLIED)
    noops_before = logged(deployed, NOOP)

    # WHEN another reconcile is driven
    deployed.config(
        APP_NAME,
        {"conditional-forwarding": "1.0.0.0/24,1.1.1.1,example.com"},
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
    assert toml_value(deployed, "dns", "revServers") == ["true,1.0.0.0/24,1.1.1.1,example.com"]
