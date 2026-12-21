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
import re
import time
from typing import cast

import jubilant
import pytest

APP_NAME = "pihole"

# `juju add-machine` uses the *model's* default base, which is not ours.
# Deploying a 26.04 charm onto the resulting 24.04 machine fails with
# `base does not match`, so any hand-allocated machine must say so.
BASE = "ubuntu@26.04"

# Gravity bootstrap downloads a blocklist, so convergence is slow.
DEPLOY_TIMEOUT = 900

DNS_TIMEOUT = 60

FTL_SERVICE = "snap.pihole-by-rajannpatel.pihole-ftl.service"
PIHOLE_TOML = "/var/snap/pihole-by-rajannpatel/current/etc/pihole/pihole.toml"
FTL_LOG = "/var/snap/pihole-by-rajannpatel/common/var/log/pihole/FTL.log"
CLI_PW = "/var/snap/pihole-by-rajannpatel/current/etc/pihole/cli_pw"
RESTART_MARKER = "Restarting FTL:"


def ftl_pid(juju: jubilant.Juju) -> str:
    """The FTL daemon's PID, straight from systemd.

    `MainPID` rather than `pgrep`: it is exact. It changes only for a
    service-level restart; an in-place FTL restart keeps it (ADR-0004
    §5.7), so it is a guard, not a restart witness.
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

    A `PATCH /api/config` may restart FTL in place (ADR-0004 §5.7),
    so the PID cannot answer "did the charm re-apply?". The charm's
    own log lines are the observable that distinguishes them.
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


def restart_lines(juju: jubilant.Juju) -> list[str]:
    """The FTL.log lines where FTL reports restarting itself."""
    script = (
        "import json, pathlib; "
        f"lines = pathlib.Path({FTL_LOG!r}).read_text(errors='replace').splitlines(); "
        f"print(json.dumps([line for line in lines if {RESTART_MARKER!r} in line]))"
    )
    result = juju.exec(f'python3 -c "{script}"', unit=f"{APP_NAME}/0")
    parsed: object = json.loads(result.stdout)
    assert isinstance(parsed, list), f"FTL.log scan returned {parsed!r}"
    return cast("list[str]", parsed)


def cli_password(juju: jubilant.Juju) -> str:
    """Read the snap's rotating CLI password from the unit."""
    script = f"import pathlib; print(pathlib.Path({CLI_PW!r}).read_text().strip())"
    result = juju.exec(f'python3 -c "{script}"', unit=f"{APP_NAME}/0")
    password = result.stdout.strip()
    assert password, "cli_pw is empty or missing"
    return password


def _patch_ftl_config_out_of_band(juju: jubilant.Juju, config: dict[str, object]) -> None:
    """PATCH an FTL config subtree with the admin password."""
    password = juju.run(f"{APP_NAME}/0", "get-admin-password").results["password"]
    assert password
    auth_body = repr({"password": password})
    patch_body = repr({"config": config})
    script = (
        "import json, urllib.request\n"
        "def call(method, path, body=None, sid=None):\n"
        "    data = None if body is None else json.dumps(body).encode()\n"
        "    req = urllib.request.Request(\n"
        "        'http://127.0.0.1/api/' + path, data=data, method=method\n"
        "    )\n"
        "    req.add_header('Content-Type', 'application/json')\n"
        "    if sid is not None:\n"
        "        req.add_header('sid', sid)\n"
        "    with urllib.request.urlopen(req) as resp:\n"
        "        if resp.status == 204:\n"
        "            return {}\n"
        "        return json.load(resp)\n"
        f"auth = call('POST', 'auth', {auth_body})\n"
        "sid = auth['session']['sid']\n"
        "try:\n"
        f"    call('PATCH', 'config', {patch_body}, sid)\n"
        "finally:\n"
        "    call('DELETE', 'auth', None, sid)\n"
    )
    juju.exec(f'python3 -c "{script}"', unit=f"{APP_NAME}/0")


def set_domain_out_of_band(juju: jubilant.Juju, domain: str) -> None:
    """Set dns.domain.name through the FTL API, not charm config."""
    _patch_ftl_config_out_of_band(juju, {"dns": {"domain": {"name": domain}}})


def set_dns_hosts_out_of_band(juju: jubilant.Juju, hosts: list[str]) -> None:
    """Set dns.hosts through the FTL API, not charm config."""
    _patch_ftl_config_out_of_band(juju, {"dns": {"hosts": hosts}})


def set_rev_servers_out_of_band(juju: jubilant.Juju, entries: list[str]) -> None:
    """Set dns.revServers through the FTL API, not charm config."""
    _patch_ftl_config_out_of_band(juju, {"dns": {"revServers": entries}})


def set_dhcp_hosts_out_of_band(juju: jubilant.Juju, entries: list[str]) -> None:
    """Set dhcp.hosts through the FTL API, not charm config."""
    _patch_ftl_config_out_of_band(juju, {"dhcp": {"hosts": entries}})


def set_cname_records_out_of_band(juju: jubilant.Juju, entries: list[str]) -> None:
    """Set dns.cnameRecords through the FTL API, not charm config."""
    _patch_ftl_config_out_of_band(juju, {"dns": {"cnameRecords": entries}})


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


def _dig_status(output: str) -> str | None:
    """Read the DNS RCODE status from dig's comments, if any."""
    for line in output.splitlines():
        if "->>HEADER<<-" not in line:
            continue
        match = re.search(r"\bstatus: ([A-Z]+)", line)
        if match is not None:
            return match.group(1)
    return None


def _dig_answer_lines(output: str) -> list[str]:
    """Keep DNS answer lines, dropping dig comments and diagnostics."""
    return [
        line.strip()
        for line in output.splitlines()
        if line.strip() and not line.lstrip().startswith(";")
    ]


def wait_for_answer(
    deployed: jubilant.Juju,
    qtype: str,
    name: str,
    timeout: int = DNS_TIMEOUT,
) -> str:
    """Wait until dig returns an answer."""
    deadline = time.monotonic() + timeout
    answer = ""
    while time.monotonic() < deadline:
        result = deployed.exec(
            f"dig +time=2 +tries=1 +short @127.0.0.1 {qtype} {name} || true",
            unit=f"{APP_NAME}/0",
        )
        answer = "\n".join(_dig_answer_lines(result.stdout))
        if answer:
            return answer
        time.sleep(1)
    raise AssertionError(f"expected an answer for {qtype} {name}")


def wait_for_no_dns(
    deployed: jubilant.Juju,
    qtype: str,
    name: str,
    timeout: int = DNS_TIMEOUT,
    *,
    expect_rcode: str | None = None,
) -> None:
    """Wait until dig returns no answer, optionally with a RCODE."""
    deadline = time.monotonic() + timeout
    status: str | None = None
    answers: list[str] = []
    while time.monotonic() < deadline:
        result = deployed.exec(
            f"dig +time=2 +tries=1 +noall +comments +answer @127.0.0.1 {qtype} {name} || true",
            unit=f"{APP_NAME}/0",
        )
        status = _dig_status(result.stdout)
        answers = _dig_answer_lines(result.stdout)
        if not answers and (expect_rcode is None or status == expect_rcode):
            return
        time.sleep(1)
    if expect_rcode is None:
        assert not answers, f"expected no answer for {qtype} {name}, got {answers!r}"
    else:
        assert status == expect_rcode and not answers, (
            f"expected RCODE {expect_rcode} with no answer for {qtype} {name}, "
            f"got status {status!r} with {answers!r}"
        )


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
