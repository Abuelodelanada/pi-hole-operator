"""Configuration integration tests: config verified to have landed.

The charm applies configuration through `PATCH /api/config`, which FTL
applies live for some keys and by an in-place restart for keys flagged
`FLAG_RESTART_FTL`. These tests verify the value lands in
`pihole.toml` and, where relevant, that a converged reconcile changes
nothing. Acceptance evidence for Stage 2 (docs/roadmap.md).
"""

import json
import time
from typing import cast

import jubilant

from tests.integration.conftest import (
    APP_NAME,
    APPLIED,
    DEPLOY_TIMEOUT,
    NOOP,
    PIHOLE_TOML,
    cli_password,
    logged,
    restart_lines,
    settled,
    toml_value,
)

UPSTREAMS = ("1.1.1.1", "9.9.9.9")
"""Two resolvers that really answer: a `dig` after the switch is the
end-to-end evidence that the applied value is the one FTL uses."""


def toml_upstreams(juju: jubilant.Juju) -> list[str]:
    """The `dns.upstreams` array, parsed the way the charm parses it.

    A `grep` cannot read this one: FTL writes arrays across lines, so
    an anchored match returns `upstreams = [` and nothing else — which
    is exactly what the first version of this test asserted against,
    and passed. `tomllib` on the unit is the same parse `pihole.py`
    does, so the comparison is against the value the charm would read
    back.
    """
    script = (
        "import json, tomllib; "
        f"print(json.dumps(tomllib.load(open('{PIHOLE_TOML}', 'rb'))['dns']['upstreams']))"
    )
    result = juju.exec(f'python3 -c "{script}"', unit=f"{APP_NAME}/0")
    parsed: object = json.loads(result.stdout)
    assert isinstance(parsed, list), f"upstreams is not an array: {parsed!r}"
    # A TOML array of strings really is one; the cast tells pyright
    # what isinstance cannot.
    return cast("list[str]", parsed)


def test_a_camelcase_key_lands(deployed: jubilant.Juju):
    # GIVEN a converged unit
    # WHEN the listening mode is changed — the key `snap set` cannot
    # even express, because snapd rejects camelCase option names
    deployed.config(APP_NAME, {"dns-listening-mode": "ALL"})
    deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)

    # THEN the value is in `pihole.toml`, which is the only place that
    # counts: FTL answers 200 for keys it silently ignores
    assert toml_value(deployed, "dns", "listeningMode") == "ALL"

    # AND DNS still answers
    answer = deployed.exec("dig +short @127.0.0.1 example.com", unit=f"{APP_NAME}/0")
    assert answer.stdout.strip()


def test_upstream_dns_reaches_both_the_toml_and_resolution(deployed: jubilant.Juju):
    # GIVEN a converged unit
    # WHEN the upstream resolvers are changed
    deployed.config(APP_NAME, {"upstream-dns": ",".join(UPSTREAMS)})
    deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)

    # THEN both land in the TOML as a real array, in the operator's
    # order — the charm converts CSV to JSON and preserves the order,
    # because upstream order is a preference and not noise
    assert toml_upstreams(deployed) == list(UPSTREAMS)

    # AND resolution still works through them, which is the difference
    # between "the value was written" and "the value is in use"
    answer = deployed.exec("dig +short @127.0.0.1 example.com", unit=f"{APP_NAME}/0")
    assert answer.stdout.strip()


def test_a_converged_machine_applies_nothing_and_restarts_nothing(
    deployed: jubilant.Juju,
):
    """Setting the same config twice costs nothing — box three.

    The witnesses are the charm's own log line, an unchanged `cli_pw`,
    and no new `Restarting FTL:` line: a PATCH may restart FTL in
    place, so the PID alone proves nothing.
    """
    # GIVEN a real change, applied once and settled
    deployed.config(APP_NAME, {"blocking-enabled": False})
    deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)
    assert toml_value(deployed, "dns", "blocking", "active") is False
    applies_before = logged(deployed, APPLIED)
    noops_before = logged(deployed, NOOP)
    cli_before = cli_password(deployed)
    restarts_before = restart_lines(deployed)

    # WHEN the same value is set again, and further reconciles are
    # driven by shortening the update-status interval — a config value
    # Juju already holds fires no hook at all, so the interval is what
    # makes "run it again" observable
    deployed.config(APP_NAME, {"blocking-enabled": False})
    deployed.model_config({"update-status-hook-interval": "10s"})
    try:
        time.sleep(35)
        deployed.wait(settled, error=jubilant.any_blocked, timeout=DEPLOY_TIMEOUT)
    finally:
        deployed.model_config({"update-status-hook-interval": "5m"})

    # THEN reconciles really did run — without this the test would pass
    # for the wrong reason if the interval never took effect, or if 35
    # seconds were too short.
    assert logged(deployed, NOOP) > noops_before

    # AND the charm applied nothing more: a converged machine yields
    # `(Noop(),)`, so no second PATCH was issued...
    assert logged(deployed, APPLIED) == applies_before

    # ...and FTL did not restart: no new Restarting FTL line, cli_pw
    # unchanged
    assert restart_lines(deployed) == restarts_before
    assert cli_password(deployed) == cli_before
