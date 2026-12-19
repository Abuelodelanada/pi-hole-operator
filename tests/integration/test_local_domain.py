"""Local DNS domain integration tests (Stage 9, ADR-0006 §2.12).

The parsed TOML value alone is not proof the daemon serves it: FTL
applies ``dns.domain.name`` by re-execing itself in place. These tests
read the unit's real state — parsed ``pihole.toml``, ``FTL.log``, the
rotating ``cli_pw`` file, and systemd's ``MainPID`` as a service-level
guard — rather than trusting an exit code.
"""

import time

import jubilant

from tests.integration.conftest import (
    APP_NAME,
    APPLIED,
    DEPLOY_TIMEOUT,
    NOOP,
    PIHOLE_TOML,
    RESTART_MARKER,
    cli_password,
    ftl_pid,
    logged,
    restart_lines,
    set_domain_out_of_band,
    settled,
    toml_value,
)

LOCAL_DOMAIN = "home.arpa"
CHANGED_DOMAIN = "lab.internal"
"""A second valid domain, used to provoke a fresh in-place restart."""
OUT_OF_BAND_DOMAIN = "out-of-band.internal"
INVALID_DOMAIN = "bad_domain"

RESTART_REASON = "dnsmasq config changed"

RESTART_TIMEOUT = 30
DNS_TIMEOUT = 60


def toml_key_line(juju: jubilant.Juju, section: str, key: str) -> str:
    """Return the raw line for one key in pihole.toml."""
    script = (
        "import pathlib\n"
        f"lines = pathlib.Path({PIHOLE_TOML!r}).read_text().splitlines()\n"
        "start = next(\n"
        "    i for i, line in enumerate(lines)\n"
        f"    if line.strip() == {f'[{section}]'!r}\n"
        ")\n"
        "for line in lines[start + 1:]:\n"
        "    stripped = line.strip()\n"
        "    if stripped.startswith('['):\n"
        "        break\n"
        f"    if stripped.split('=', 1)[0].strip() == {key!r}:\n"
        "        print(stripped)\n"
        "        break\n"
    )
    result = juju.exec(f'python3 -c "{script}"', unit=f"{APP_NAME}/0")
    line = result.stdout.strip()
    assert line, f"{section} {key} is missing from pihole.toml"
    return line


def test_default_local_domain_is_untouched(deployed: jubilant.Juju):
    # GIVEN a unit with the option unset and a non-default domain
    # written out of band through the FTL API
    set_domain_out_of_band(deployed, OUT_OF_BAND_DOMAIN)
    assert toml_value(deployed, "dns", "domain", "name") == OUT_OF_BAND_DOMAIN

    # Wait for FTL to serve again after the out-of-band restart.
    deadline = time.monotonic() + DNS_TIMEOUT
    answer = ""
    while time.monotonic() < deadline:
        result = deployed.exec(
            "dig +short @127.0.0.1 example.com",
            unit=f"{APP_NAME}/0",
        )
        answer = result.stdout.strip()
        if answer:
            break
        time.sleep(1)
    assert answer, "DNS did not answer after the out-of-band change"

    # WHEN a real reconcile is driven
    applies_before = logged(deployed, APPLIED)
    noops_before = logged(deployed, NOOP)
    key_writes_before = logged(deployed, "dns.domain.name")
    deployed.model_config({"update-status-hook-interval": "10s"})
    try:
        time.sleep(35)
        deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)
    finally:
        deployed.model_config({"update-status-hook-interval": "5m"})

    # THEN reconciles really ran
    assert logged(deployed, NOOP) > noops_before

    # AND the charm applied nothing and sent no dns.domain.name write
    assert logged(deployed, APPLIED) == applies_before
    assert logged(deployed, "dns.domain.name") == key_writes_before

    # AND the out-of-band value is still there
    assert toml_value(deployed, "dns", "domain", "name") == OUT_OF_BAND_DOMAIN


def test_setting_local_domain_applies_it(deployed: jubilant.Juju):
    # GIVEN a converged unit holding some other domain
    # WHEN the operator sets a local domain
    deployed.config(APP_NAME, {"local-domain": LOCAL_DOMAIN})
    deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)

    # THEN the parsed pihole.toml carries the requested value
    assert toml_value(deployed, "dns", "domain", "name") == LOCAL_DOMAIN


def test_changing_local_domain_restarts_ftl_in_place(deployed: jubilant.Juju):
    # GIVEN a converged unit serving the current local domain
    pid_before = ftl_pid(deployed)
    cli_before = cli_password(deployed)
    restarts_before = restart_lines(deployed)

    # WHEN the operator changes the local domain
    deployed.config(APP_NAME, {"local-domain": CHANGED_DOMAIN})
    deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)

    # THEN the new value landed in pihole.toml
    assert toml_value(deployed, "dns", "domain", "name") == CHANGED_DOMAIN

    # AND FTL.log gained a line for that restart and its reason.
    deadline = time.monotonic() + RESTART_TIMEOUT
    new_restarts: list[str] = []
    while time.monotonic() < deadline:
        lines = restart_lines(deployed)
        if len(lines) > len(restarts_before):
            new_restarts = lines[len(restarts_before) :]
            if any(RESTART_REASON in line for line in new_restarts):
                break
        time.sleep(1)
    assert any(RESTART_MARKER in line and RESTART_REASON in line for line in new_restarts), (
        f"no new restart line with {RESTART_REASON!r}: {new_restarts}"
    )

    # AND cli_pw rotated, the verified restart indicator
    # (snap-constraints §7.2.2).
    deadline = time.monotonic() + RESTART_TIMEOUT
    cli_after = cli_before
    while time.monotonic() < deadline:
        cli_after = cli_password(deployed)
        if cli_after != cli_before:
            break
        time.sleep(1)
    assert cli_after != cli_before

    # AND the service-level MainPID stayed put.
    assert ftl_pid(deployed) == pid_before

    # AND DNS still answers after the in-place restart
    deadline = time.monotonic() + DNS_TIMEOUT
    answer = ""
    while time.monotonic() < deadline:
        result = deployed.exec(
            "dig +short @127.0.0.1 example.com",
            unit=f"{APP_NAME}/0",
        )
        answer = result.stdout.strip()
        if answer:
            break
        time.sleep(1)
    assert answer, "DNS did not answer after the in-place restart"


def test_converged_local_domain_reconcile_restarts_nothing(
    deployed: jubilant.Juju,
):
    # GIVEN a converged unit whose local domain is already applied
    deployed.config(APP_NAME, {"local-domain": CHANGED_DOMAIN})
    deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)

    restarts_before = restart_lines(deployed)
    cli_before = cli_password(deployed)
    applies_before = logged(deployed, APPLIED)
    noops_before = logged(deployed, NOOP)

    # WHEN another reconcile is driven, as in the config idempotence
    # test: the same config fires no hook, so the update-status
    # interval is what makes "run it again" observable
    deployed.config(APP_NAME, {"local-domain": CHANGED_DOMAIN})
    deployed.model_config({"update-status-hook-interval": "10s"})
    try:
        time.sleep(35)
        deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)
    finally:
        deployed.model_config({"update-status-hook-interval": "5m"})

    # THEN reconciles really ran
    assert logged(deployed, NOOP) > noops_before

    # AND no apply and no restart happened, with the value unchanged
    assert logged(deployed, APPLIED) == applies_before
    # AND no new Restarting FTL line appeared.
    assert restart_lines(deployed) == restarts_before
    # AND cli_pw stayed unchanged (snap-constraints §7.2.2).
    assert cli_password(deployed) == cli_before
    assert toml_value(deployed, "dns", "domain", "name") == CHANGED_DOMAIN


def test_invalid_local_domain_blocks_and_preserves_value(
    deployed: jubilant.Juju,
):
    # GIVEN a converged unit holding a valid local domain
    previous_domain = toml_value(deployed, "dns", "domain", "name")

    # WHEN an invalid value is configured
    deployed.config(APP_NAME, {"local-domain": INVALID_DOMAIN})
    status = deployed.wait(
        lambda status: any(
            unit.workload_status.current == "blocked"
            and "local-domain" in unit.workload_status.message
            for unit in status.apps[APP_NAME].units.values()
        ),
        timeout=DEPLOY_TIMEOUT,
    )

    # THEN the unit is blocked with a message naming the option
    unit = status.apps[APP_NAME].units[f"{APP_NAME}/0"]
    assert unit.workload_status.current == "blocked"
    assert "local-domain" in unit.workload_status.message

    # AND pihole.toml still holds the previous value
    assert toml_value(deployed, "dns", "domain", "name") == previous_domain

    # WHEN a valid value is restored
    # (the starting Blocked is expected, so it is not an error)
    deployed.config(APP_NAME, {"local-domain": CHANGED_DOMAIN})
    status = deployed.wait(settled, timeout=DEPLOY_TIMEOUT)

    # THEN the unit returns to active with the value still applied
    unit = status.apps[APP_NAME].units[f"{APP_NAME}/0"]
    assert unit.workload_status.current == "active"
    assert toml_value(deployed, "dns", "domain", "name") == CHANGED_DOMAIN


def test_clearing_managed_domain_reports_it_and_lan_restores_default(
    deployed: jubilant.Juju,
):
    # GIVEN a unit managed at home.arpa
    deployed.config(APP_NAME, {"local-domain": LOCAL_DOMAIN})
    deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)

    # WHEN local-domain is cleared
    deployed.config(APP_NAME, {"local-domain": ""})
    status = deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)

    # THEN the unit is active with a message naming the domain and
    # that it is not managed, while pihole.toml keeps the domain
    unit = status.apps[APP_NAME].units[f"{APP_NAME}/0"]
    assert unit.workload_status.current == "active"
    assert LOCAL_DOMAIN in unit.workload_status.message
    assert "not managed" in unit.workload_status.message
    assert toml_value(deployed, "dns", "domain", "name") == LOCAL_DOMAIN

    # WHEN local-domain=lan is set
    deployed.config(APP_NAME, {"local-domain": "lan"})
    status = deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)

    # THEN the message is gone, the value is lan, and no CHANGED
    # annotation remains
    unit = status.apps[APP_NAME].units[f"{APP_NAME}/0"]
    assert unit.workload_status.current == "active"
    assert "not managed" not in unit.workload_status.message
    assert toml_value(deployed, "dns", "domain", "name") == "lan"
    line = toml_key_line(deployed, "dns.domain", "name")
    assert "CHANGED" not in line
