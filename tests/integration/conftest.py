"""Shared fixtures for the integration tests.

Two things here are load-bearing rather than convenience.

The charm is never packed by a test: pack it once by hand and point
`CHARM_PATH` at the result.

Every machine is a **container**. The snapd bootstrap defect that once
made snaps uninstallable in a Juju-created 26.04 container is fixed
(ADR-0002 §2.2.2, resolved 2026-09-23), and the charm runs active in a
Juju-created container.
"""

import json
import os
import pathlib

import jubilant
import pytest

APP_NAME = "pihole"

# `juju add-machine` uses the *model's* default base, which is not ours.
# Deploying a 26.04 charm onto the resulting 24.04 machine fails with
# `base does not match`, so any hand-allocated machine must say so.
BASE = "ubuntu@26.04"

# Gravity bootstrap downloads a blocklist, so convergence is slow.
DEPLOY_TIMEOUT = 900

FTL_SERVICE = "snap.pihole-by-rajannpatel.pihole-ftl.service"
PIHOLE_TOML = "/var/snap/pihole-by-rajannpatel/current/etc/pihole/pihole.toml"


def ftl_pid(juju: jubilant.Juju) -> str:
    """The FTL daemon's PID, straight from systemd.

    `MainPID` rather than `pgrep`: it is exact, and it is what changes
    if and only if the service was restarted.
    """
    result = juju.exec(
        f"systemctl show --property=MainPID --value {FTL_SERVICE}",
        unit=f"{APP_NAME}/0",
    )
    pid = result.stdout.strip()
    assert pid not in ("", "0"), "FTL is not running, so a PID comparison proves nothing"
    return pid


def logged(juju: jubilant.Juju, needle: str) -> int:
    """How many times `needle` appears in this unit's whole log.

    The PID cannot answer "did the charm re-apply?": a `PATCH
    /api/config` never restarts FTL (ADR-0004 §6), so the PID is
    stable whether or not a redundant PATCH was issued. The charm's own
    log lines are the only observable that distinguishes them.
    """
    log = juju.cli("debug-log", "--replay", "--no-tail", "--include", f"{APP_NAME}/0")
    return log.count(needle)


# `pihole.apply_ftl_config` emits this only after the `pihole.toml`
# read-back, so it counts applies that actually landed.
APPLIED = "Applied FTL config"

# `charm._apply` emits this once per outcome, so `Noop()` counts
# reconciles that decided there was nothing to do.
NOOP = "applying Noop()."


def toml_value(juju: jubilant.Juju, *path: str) -> object:
    """Read one key out of `pihole.toml`, parsed as the charm does.

    `grep` is the wrong tool twice over: FTL writes arrays across
    lines, and it annotates a changed key inline
    (`### CHANGED, default value was "LOCAL" ###`), so a substring
    match tests a line carrying two values.
    """
    keys = "".join(f"[{key!r}]" for key in path)
    script = (
        f"import json, tomllib; print(json.dumps(tomllib.load(open('{PIHOLE_TOML}', 'rb')){keys}))"
    )
    result = juju.exec(f'python3 -c "{script}"', unit=f"{APP_NAME}/0")
    return json.loads(result.stdout)


def settled(status: jubilant.Status) -> bool:
    """Both the workload and the agent are done.

    ``all_active`` alone gates on *workload* status, which stays
    ``active`` for the whole reconcile — with ``successes=3`` at one
    second that window can close before the hook even starts, and the
    assertions then race the charm.
    """
    return jubilant.all_active(status) and jubilant.all_agents_idle(status)


@pytest.fixture(scope="module")
def app_name() -> str:
    """The name the charm is deployed under."""
    return APP_NAME


@pytest.fixture(scope="module")
def charm_path() -> pathlib.Path:
    """Locate the packed charm, packed once outside the test run.

    In CI (``CI=true``), a missing ``CHARM_PATH`` fails the run instead
    of skipping — a broken pack step would otherwise yield a suite of
    skips that exits green. See ADR-0012 §4.4.
    """
    path = os.environ.get("CHARM_PATH")
    if not path:
        if os.environ.get("CI"):
            pytest.fail("CHARM_PATH is not set; the pack step may have failed")
        pytest.skip("CHARM_PATH is not set; run `charmcraft pack` first")
    return pathlib.Path(path)


@pytest.fixture(scope="module")
def deployed(juju: jubilant.Juju, charm_path: pathlib.Path) -> jubilant.Juju:
    """Deploy a single unit into an LXD container, then settle."""
    juju.deploy(charm_path, APP_NAME)
    juju.wait(jubilant.all_active, timeout=DEPLOY_TIMEOUT)
    return juju
