"""TLS integration tests: certificates for the admin UI (ADR-0011).

These tests need a real LXD model with the charm deployed. They verify
that integrating with ``self-signed-certificates-operator`` produces a
served certificate on 443 whose serial matches the relation's, and that
removing the relation reverts to the snap's self-signed baseline.

Run with::

    CHARM_PATH=.../pi-hole_ubuntu@26.04-amd64.charm tox -e integration
"""

import json
import pathlib
import subprocess
import tempfile

import jubilant
import pytest

from tests.integration.conftest import APP_NAME, BASE, settled

TLS_PROVIDER = "self-signed-certificates"
"""The provider charm, from Charmhub track 1/candidate.

Verified 2026-11-27 against the Charmhub API:
``1/stable`` has no ``ubuntu@26.04`` builds (only 22.04 and 24.04).
``1/candidate`` carries the 26.04 builds:
  - rev 736 amd64  ubuntu@26.04
  - rev 739 arm64  ubuntu@26.04
``1/edge`` carries the same revisions for 26.04.
"""

TLS_PROVIDER_CHANNEL = "1/candidate"
TLS_PROVIDER_REVISION: dict[str, int] = {"amd64": 736, "arm64": 739}


def _served_cert_serial(juju: jubilant.Juju, unit: str) -> str:
    """Return the serial of the certificate served on 443.

    Uses ``openssl s_client`` via ``juju exec``. The serial is the
    hex string after ``serial=`` in the output.
    """
    result = juju.exec(
        "openssl s_client -connect 127.0.0.1:443 -servername pi.hole "
        "</dev/null 2>/dev/null | openssl x509 -noout -serial",
        unit=unit,
    )
    # Output is "serial=ABCDEF123456..." — extract the hex part.
    for line in result.stdout.splitlines():
        if line.startswith("serial="):
            return line.split("=", 1)[1].strip()
    return ""


def _relation_cert_serial(juju: jubilant.Juju) -> str:
    """Return the serial of the first certificate from the relation.

    Reads the remote application data from the certificates relation
    on pihole/0, extracts the first PEM certificate, and runs
    ``openssl x509 -noout -serial`` on it locally.
    """
    unit_info = juju.show_unit(f"{APP_NAME}/0")
    for rel in unit_info.relation_info:
        if rel.endpoint == "certificates":
            certs_raw = rel.app_data.get("certificates")
            if not certs_raw:
                return ""
            certs: list[dict[str, object]] = json.loads(certs_raw)
            if not certs:
                return ""
            pem: object = certs[0].get("certificate")
            if not isinstance(pem, str):
                return ""
            with tempfile.NamedTemporaryFile(mode="w", suffix=".pem", delete=False) as f:
                f.write(pem)
                pem_path = f.name
            try:
                result = subprocess.run(
                    ["openssl", "x509", "-noout", "-serial", "-in", pem_path],
                    capture_output=True,
                    text=True,
                    check=True,
                )
                for line in result.stdout.splitlines():
                    if line.startswith("serial="):
                        return line.split("=", 1)[1].strip()
            finally:
                pathlib.Path(pem_path).unlink(missing_ok=True)
    return ""


def test_tls_integration_produces_served_certificate(
    juju: jubilant.Juju, charm_path: pathlib.Path
):
    """Integrate with the TLS provider and verify the served cert.

    Deploy the charm, integrate with self-signed-certificates, wait
    for the certificate, then assert the served certificate on 443
    matches the relation's.
    """
    # GIVEN a deployed charm and a TLS provider
    juju.deploy(charm_path, APP_NAME)
    juju.wait(settled, timeout=900)

    # Resolve the architecture for the revision pin.
    arch_result = juju.exec("dpkg --print-architecture", unit=f"{APP_NAME}/0")
    arch = arch_result.stdout.strip()
    revision = TLS_PROVIDER_REVISION.get(arch)
    if revision is None:
        pytest.skip(f"no revision pinned for architecture {arch}")

    juju.deploy(
        TLS_PROVIDER,
        channel=TLS_PROVIDER_CHANNEL,
        revision=revision,
        base=BASE,
    )
    juju.wait(settled, timeout=300)

    # WHEN the certificates relation is added
    juju.integrate(f"{APP_NAME}:certificates", TLS_PROVIDER)
    juju.wait(settled, timeout=300)

    # THEN the served certificate on 443 matches the certificate the
    # TLS provider issued — the serial from the relation data equals
    # the serial served on the wire
    served_serial = _served_cert_serial(juju, f"{APP_NAME}/0")
    assert served_serial, "no certificate served on 443 after TLS integration"
    relation_serial = _relation_cert_serial(juju)
    assert relation_serial, "no certificate found in the relation data"
    assert served_serial == relation_serial, (
        f"served serial {served_serial} does not match relation serial {relation_serial}"
    )

    # WHEN the relation is removed
    juju.remove_relation(f"{APP_NAME}:certificates", TLS_PROVIDER)
    juju.wait(settled, timeout=300)

    # THEN the served certificate changes back to the snap's self-signed
    # one (the serial will differ)
    serial_after = _served_cert_serial(juju, f"{APP_NAME}/0")
    assert serial_after, "no certificate served on 443 after relation removal"
    assert serial_after != served_serial, (
        "the served certificate did not change after relation removal"
    )

    # AND the unit is still Active
    status = juju.status()
    app_status = status.apps[APP_NAME]
    unit_status = app_status.units[f"{APP_NAME}/0"]
    assert unit_status.juju_status.current == "idle"
    assert unit_status.workload_status.current == "active"
