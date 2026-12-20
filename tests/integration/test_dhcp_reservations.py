"""DHCP reservations integration tests (Stage 9, ADR-0006 §2.15).

The integration environment cannot enable DHCP, so these tests keep
``dhcp.active`` false. They prove that FTL accepts and stores
``dhcp.hosts`` while DHCP is disabled, that the charm applies, clears,
and leaves unmanaged reservations alone, that changing the list
restarts FTL in place, and that an out-of-subnet reservation with DHCP
enabled blocks before anything is applied. A real DHCP client receiving
a reserved lease needs a shared bridge with port 67 free and is not
automated.
"""

import time

import jubilant
import pytest

from tests.integration.conftest import (
    APP_NAME,
    APPLIED,
    DEPLOY_TIMEOUT,
    NOOP,
    cli_password,
    ftl_pid,
    logged,
    restart_lines,
    set_dhcp_hosts_out_of_band,
    settled,
    toml_value,
    wait_for_answer,
)

RESERVATION = "aa:bb:cc:dd:ee:ff,192.168.1.50,pirunas"
OTHER_RESERVATION = "11:22:33:44:55:66,192.168.1.51"
RESTART_REASON = "dnsmasq config changed"
RESTART_TIMEOUT = 30


@pytest.fixture(autouse=True)
def restore_workable_configuration(deployed: jubilant.Juju):
    """Restore a workable configuration after each test."""
    yield
    deployed.config(APP_NAME, {"dhcp-reservations": ""})
    deployed.wait(settled, timeout=DEPLOY_TIMEOUT)


def apply_reservations(deployed: jubilant.Juju, reservations: str) -> None:
    """Set the managed reservations, then settle."""
    deployed.config(
        APP_NAME,
        {"dhcp-enabled": False, "dhcp-reservations": reservations},
    )
    deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)


def test_default_dhcp_reservations_leaves_key_untouched_and_reports_note(
    deployed: jubilant.Juju,
):
    # GIVEN the option unset and reservations written out of band
    deployed.config(
        APP_NAME,
        {"dhcp-reservations": "", "dhcp-enabled": False},
    )
    deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)
    out_of_band = [RESERVATION, OTHER_RESERVATION]
    set_dhcp_hosts_out_of_band(deployed, out_of_band)
    assert toml_value(deployed, "dhcp", "hosts") == out_of_band
    wait_for_answer(deployed, "A", "pi.hole")

    # WHEN a real reconcile is driven
    applies_before = logged(deployed, APPLIED)
    noops_before = logged(deployed, NOOP)
    key_writes_before = logged(deployed, "dhcp.hosts")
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

    # THEN reconciles ran, applied nothing, and left the list alone
    assert logged(deployed, NOOP) > noops_before
    assert logged(deployed, APPLIED) == applies_before
    assert logged(deployed, "dhcp.hosts") == key_writes_before
    assert toml_value(deployed, "dhcp", "hosts") == out_of_band

    # AND the status message reports the reservations as not managed
    unit = status.apps[APP_NAME].units[f"{APP_NAME}/0"]
    assert unit.workload_status.current == "active"
    assert "not managed" in unit.workload_status.message
    assert "dhcp-reservations" in unit.workload_status.message


def test_dhcp_reservations_are_applied_in_written_order_while_dhcp_is_disabled(
    deployed: jubilant.Juju,
):
    # GIVEN a stale reservation written out of band and DHCP disabled
    deployed.config(
        APP_NAME,
        {"dhcp-reservations": "", "dhcp-enabled": False},
    )
    deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)
    set_dhcp_hosts_out_of_band(deployed, ["de:ad:be:ef:00:01,192.0.2.99,stale"])
    wait_for_answer(deployed, "A", "pi.hole")

    # WHEN the operator sets two reservations with different MAC styles
    # and mixed-case hostnames
    apply_reservations(
        deployed,
        "\n".join(
            (
                "AA-BB-CC-DD-EE-FF, 192.168.1.50, Pirunas",
                "11:22:33:44:55:66,192.168.1.51",
            )
        ),
    )

    # THEN they replace the hand-added entry, canonicalised and in order
    assert toml_value(deployed, "dhcp", "hosts") == [
        "aa:bb:cc:dd:ee:ff,192.168.1.50,pirunas",
        "11:22:33:44:55:66,192.168.1.51",
    ]

    # AND DHCP stayed disabled throughout
    assert toml_value(deployed, "dhcp", "active") is False


def test_changing_dhcp_reservations_restarts_ftl_in_place(
    deployed: jubilant.Juju,
):
    # GIVEN a unit serving one managed reservation
    apply_reservations(deployed, RESERVATION)
    wait_for_answer(deployed, "A", "pi.hole")
    pid_before = ftl_pid(deployed)
    cli_before = cli_password(deployed)
    restarts_before = restart_lines(deployed)

    # WHEN the reservation changes
    deployed.config(APP_NAME, {"dhcp-reservations": OTHER_RESERVATION})
    deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)

    # THEN the new entry landed in pihole.toml
    assert toml_value(deployed, "dhcp", "hosts") == [OTHER_RESERVATION]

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
    wait_for_answer(deployed, "A", "pi.hole")


def test_empty_list_clears_dhcp_reservations(deployed: jubilant.Juju):
    # GIVEN a managed reservation
    apply_reservations(deployed, RESERVATION)
    wait_for_answer(deployed, "A", "pi.hole")

    # WHEN the literal [] is configured
    deployed.config(APP_NAME, {"dhcp-reservations": "[]"})
    deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)

    # THEN the list is empty and the unit stays Active without the note
    assert toml_value(deployed, "dhcp", "hosts") == []
    status = deployed.wait(settled, timeout=DEPLOY_TIMEOUT)
    unit = status.apps[APP_NAME].units[f"{APP_NAME}/0"]
    assert unit.workload_status.current == "active"
    assert unit.workload_status.message == ""


def test_invalid_dhcp_reservations_blocks_and_preserves_value(
    deployed: jubilant.Juju,
):
    # GIVEN a unit holding one valid managed reservation
    apply_reservations(deployed, RESERVATION)
    previous = toml_value(deployed, "dhcp", "hosts")

    # WHEN an invalid value is configured
    deployed.config(
        APP_NAME,
        {"dhcp-reservations": "aa:bb:cc:dd:ee,192.168.1.50"},
    )
    status = deployed.wait(
        lambda status: any(
            unit.workload_status.current == "blocked"
            and "dhcp-reservations" in unit.workload_status.message
            for unit in status.apps[APP_NAME].units.values()
        ),
        timeout=DEPLOY_TIMEOUT,
    )

    # THEN the unit is blocked naming the option
    unit = status.apps[APP_NAME].units[f"{APP_NAME}/0"]
    assert unit.workload_status.current == "blocked"
    assert "dhcp-reservations" in unit.workload_status.message

    # AND the previous reservations are intact
    assert toml_value(deployed, "dhcp", "hosts") == previous

    # WHEN a valid value is restored
    # (the starting Blocked is expected, so it is not an error)
    deployed.config(APP_NAME, {"dhcp-reservations": RESERVATION})
    status = deployed.wait(settled, timeout=DEPLOY_TIMEOUT)

    # THEN the unit returns to active with the reservations intact
    unit = status.apps[APP_NAME].units[f"{APP_NAME}/0"]
    assert unit.workload_status.current == "active"
    assert toml_value(deployed, "dhcp", "hosts") == previous


def test_dhcp_reservation_outside_pool_subnet_blocks_before_apply(
    deployed: jubilant.Juju,
):
    # GIVEN a unit with DHCP disabled and its current reservation state
    deployed.config(APP_NAME, {"dhcp-enabled": False, "dhcp-reservations": ""})
    deployed.wait(settled, timeout=DEPLOY_TIMEOUT)
    applies_before = logged(deployed, APPLIED)
    hosts_before = toml_value(deployed, "dhcp", "hosts")

    try:
        # WHEN DHCP-enabled config carries a reservation outside the
        # pool subnet
        deployed.config(
            APP_NAME,
            {
                "dhcp-enabled": True,
                "dns-listening-mode": "ALL",
                "dhcp-range-start": "192.168.1.10",
                "dhcp-range-end": "192.168.1.50",
                "dhcp-router": "192.168.1.1",
                "dhcp-netmask": "255.255.255.0",
                "dhcp-reservations": "aa:bb:cc:dd:ee:ff,10.0.0.50,pirunas",
            },
        )
        status = deployed.wait(
            lambda status: any(
                unit.workload_status.current == "blocked"
                and "dhcp-reservations" in unit.workload_status.message
                and "move the reservation into the pool's subnet" in unit.workload_status.message
                for unit in status.apps[APP_NAME].units.values()
            ),
            timeout=DEPLOY_TIMEOUT,
        )

        # THEN the unit is blocked with the validation message
        unit = status.apps[APP_NAME].units[f"{APP_NAME}/0"]
        assert unit.workload_status.current == "blocked"
        assert "dhcp-reservations" in unit.workload_status.message
        assert "10.0.0.50" in unit.workload_status.message
        assert "192.168.1.0/24" in unit.workload_status.message
        assert "move the reservation into the pool's subnet" in unit.workload_status.message

        # AND nothing was applied and DHCP stayed inactive
        assert logged(deployed, APPLIED) == applies_before
        assert toml_value(deployed, "dhcp", "hosts") == hosts_before
        assert toml_value(deployed, "dhcp", "active") is False
    finally:
        # Restore a valid configuration without ever enabling DHCP.
        deployed.config(
            APP_NAME,
            {
                "dhcp-enabled": False,
                "dhcp-reservations": "",
                "dhcp-range-start": "",
                "dhcp-range-end": "",
                "dhcp-router": "",
                "dhcp-netmask": "",
                "dns-listening-mode": "",
            },
        )
        deployed.wait(settled, timeout=DEPLOY_TIMEOUT)


def test_converged_dhcp_reservations_reconcile_applies_nothing(
    deployed: jubilant.Juju,
):
    # GIVEN a unit whose reservation is already applied
    apply_reservations(deployed, RESERVATION)
    applies_before = logged(deployed, APPLIED)
    noops_before = logged(deployed, NOOP)

    # WHEN another reconcile is driven
    deployed.config(APP_NAME, {"dhcp-reservations": RESERVATION})
    deployed.model_config({"update-status-hook-interval": "10s"})
    try:
        time.sleep(35)
        deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)
    finally:
        deployed.model_config({"update-status-hook-interval": "5m"})

    # THEN reconciles ran and the charm applied nothing
    assert logged(deployed, NOOP) > noops_before
    assert logged(deployed, APPLIED) == applies_before
    assert toml_value(deployed, "dhcp", "hosts") == [RESERVATION]
