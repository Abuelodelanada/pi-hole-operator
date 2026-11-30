# ADR-0011: TLS Certificates for the Admin UI via the `tls-certificates` Relation

**Status:** Accepted
**Date:** 2026-11-27
**Amended:** 2026-11-27 — §4.4's NOT VERIFIED resolved during implementation:
the requirer library **does** expose provider request errors
(`get_request_errors()` and a `certificate_denied` event, verified against
`charmlibs-interfaces-tls-certificates` 1.13.0), so the conditional fired —
a provider error maps to a `Blocked` naming the provider, self-clearing when
the provider later succeeds.
**Related:** [ADR-0004: FTL Configuration Mechanism](0004-ftl-configuration-mechanism.md),
[ADR-0006: Configuration Surface](0006-configuration-surface.md),
[ADR-0009: Split the FTL API client out of `Pihole`](0009-ftl-api-client-module.md),
[snap-constraints §5.1, §5.3](../snap-constraints.md)

---

## 1. Context

The admin UI already serves HTTPS. The snap's launcher self-signs `tls.pem` on
first boot and 443 is a real listener
([snap-constraints §5.1](../snap-constraints.md)); the charm advertises the port
(ADR-0006 §2.8). The gap is **trust**: the self-signed certificate is signed by
nothing a client already trusts, so every browser warns. The operator asked for
certificates a browser would accept.

Two provider charms exist, both speaking the `tls-certificates` interface:

- **`self-signed-certificates-operator`** — runs its own CA, signs the
  requirer's CSRs, and supports IP SANs unconditionally
  (`_provider_capabilities`, `src/charm.py:144-162`; active 2026-11-24,
  `ubuntu@26.04` published).
- **`lego-operator`** — forwards the requirer's CSR to an ACME server (Let's
  Encrypt by default). **It cannot issue for IP addresses at all** — the ACME
  server rejects IP identifiers and the charm maps that to `IP_NOT_ALLOWED`
  (`src/charm.py:726-773`). It needs a public domain plus a challenge: DNS-01
  (provider credentials in a Juju secret) or HTTP-01 (an `ingress` relation and
  a reachable port).

Pi-hole is reached by **internal IP almost always**, by a domain rarely. So the
common case is one only the self-signed provider can serve; the domain case is
the only one lego can. A charm that picks a CA picks wrong for someone.

The workload side is not a blocker — every fact the relation needs is verified
against the FTL v6.7 source
([snap-constraints §5.3](../snap-constraints.md)): one combined PEM
(`webserver.tls.cert`), API-settable with an automatic FTL restart on change,
no hot reload, no SNI, and FTL never renews a certificate it did not generate.

## 2. Approaches

### A. A `requires: certificates` relation (interface `tls-certificates`)

The charm requests certificates over the standard interface and configures
FTL's existing TLS support with what arrives.

**Pros**
- Provider-agnostic by construction: the operator integrates the CA they have —
  self-signed for the internal-IP case, lego for the public-domain case,
  anything else that speaks the interface in the future.
- Renewal is the interface's problem, not ours: the requirer library drives it
  from Juju secret expiry at 90% of the certificate's validity.
- The workload already supports everything needed (§5.3); no new snap, no new
  hop.

**Cons**
- A new dependency and the charm's first `requires` endpoint — public surface.
- The private key ends up on disk (inside the combined PEM), not only in a
  Juju secret.

### B. The charm generates its own self-signed certificate

Skip the relation; the charm mints a key and cert and points FTL at them.

**Pros**
- No relation, no dependency, works with zero external charms.

**Cons**
- Duplicates `self-signed-certificates-operator` without any of its rotation
  story — no CA hierarchy, no reissue cycle, nothing for an operator to trust
  beyond importing one cert by hand.
- Puts cryptographic key generation and lifetime management in this charm
  permanently.
- The snap **already** does exactly this on first boot (§5.1) — the approach
  re-implements the status quo we are trying to replace.

### C. A reverse-proxy subordinate terminating TLS

The snap's own documentation recommends a reverse proxy for user-supplied
certificates; a subordinate charm (nginx/caddy) could own TLS and proxy to
FTL's plain HTTP.

**Pros**
- TLS configuration moves to a charm whose only job is TLS.

**Cons**
- Adds a second workload (another snap, another hop, another failure surface)
  to avoid configuring the one already serving TLS natively (§5.3).
- The snap's advice is written for a bare snap with no management layer; this
  charm *is* the management layer.
- Proxies FTL's own API and admin paths, which the charm itself depends on.

### D. Status quo

The snap's self-signed certificate keeps serving 443.

**Pros**
- Zero work; self-managing (FTL regenerates its own cert before expiry, §5.3).

**Cons**
- The browser warning is the problem being solved.

## 3. Recommendation

**A.** The deciding factor is that the interface makes the charm CA-agnostic:
the two providers the operator found divide the deployment space exactly along
the IP/domain line, and hardcoding either side's assumptions into the charm
would be wrong for the other. B is the status quo with more code; C adds a
workload to avoid configuring the one we have; D is the problem.

## 4. Design

### 4.1 Endpoint

```yaml
requires:
  certificates:
    interface: tls-certificates
    limit: 1
    optional: true
```

- **`optional: true`** (rule 5): with zero relations the charm converges to the
  snap's self-signed baseline and stays `ActiveStatus`. The guarantee lives in
  `_reconcile` and `collect_unit_status`, not in the YAML.
- **`limit: 1` decided at birth**: two providers would race on the single
  `webserver.tls.cert` key, and adding `limit` to an endpoint that already has
  two integrations breaks those users' `juju refresh`
  (`preUpgradeRelationLimitCheck`). This is the one relation key that is a
  compatibility commitment; it is fixed now, not later.

### 4.2 Library

`charmlibs-interfaces-tls-certificates` from **PyPI** (verified 2026-11-27:
1.13.0 on PyPI), imported as `from charmlibs.interfaces import
tls_certificates`. The Charmhub-hosted `charms.tls_certificates_interface.v4`
is deprecated in its own docstring in favour of this package, as a bug-for-bug
compatible migration (repo `canonical/tls-certificates-interface`, commit
`57943f1`, `lib/charms/tls_certificates_interface/v4/tls_certificates.py:4-19`).
It goes in `pyproject.toml` — `charm-libs:` is for Charmhub-hosted libraries
only. The requirer class is `TLSCertificatesRequiresV4` (verify the exact
spelling against the installed package); the charm instantiates it, never
extends it (rule 8).

### 4.3 Wiring and identity

- `Mode.UNIT`: each unit generates its own key and CSR — units have different
  addresses, so they get different certificates.
- Certificate identity, **zero config options**: `CertificateRequestAttributes`
  with `sans_ip` = this unit's address (read from the `certificates` binding)
  and `sans_dns` = `{"pi.hole"}` (clients using Pi-hole as their resolver
  resolve it to this unit); common name = the unit address. The domain case is
  deferred — §5.
- The library self-manages its relation and secret events (as `cos_agent`
  does); the charm observes the `certificates` relation lifecycle events and the
  library's `certificate_available` into `_reconcile` — all deferrable, so no
  dedicated handlers (rule 1). Renewal needs no charm-side timer: the library
  drives it from Juju secret expiry at `renewal_relative_time` (default 0.9).

### 4.4 Intent, state, outcomes

- `PiholeIntent` gains a nested ADT: `TLSOff | TLSPending | TLSReady(pem)`,
  built from relation presence and the library's `get_assigned_certificates()`.
  `TLSPending` = relation present, no certificate yet.
- PEM assembly is a pure function in the core: leaf + chain + key, in that
  order (§5.3 — one `CERTIFICATE`-carrying file with a `PRIVATE KEY` section).
- `webserver.tls.cert` rides the **existing** config drift machinery
  (ADR-0004/0009): desired value is the charm's path when `TLSReady`, the FTL
  default when `TLSOff`; compared and PATCHed like every other key, with the
  same `pihole.toml` read-back.
- New outcomes: `WriteTLSCertificate(pem)` (write, then read back content and
  mode), `RemoveTLSCertificate`, and `VerifyServedTLS` — after a write or path
  change, a bounded TLS handshake on `127.0.0.1:443` comparing the served
  leaf's serial against the written certificate, raising `PiholeError` on
  mismatch. Neither the PATCH's `200` nor an `active` service is evidence the
  new certificate is being served (rule 6).
- **Ordering in `compute`**: `WriteTLSCertificate` **before** the config PATCH —
  the PATCH's automatic FTL restart (§5.3) must pick up the new file;
  `VerifyServedTLS` after the API is back.
- **Content-only drift** (renewal: file changed, path unchanged): no config
  change, so no automatic restart — `compute` emits `WriteTLSCertificate` plus
  `RestartFTL` explicitly. There is no hot reload (§5.3).
- **File location**: `$SNAP_DATA/etc/pihole/tls-charm.pem` on the host —
  `/etc/pihole/tls-charm.pem` in FTL's sandbox — mode `0600` (FTL runs as root,
  snap-constraints §6). **Not** the launcher's `tls.pem`: the launcher owns that
  file, and FTL's self-regeneration logic recognises its own certificates by
  issuer (§5.3). A charm-owned name keeps ownership clean and the revert
  explicit.
- **Revert** (relation broken, `TLSOff` with the charm path still configured):
  PATCH `webserver.tls.cert` back to the default and `RemoveTLSCertificate`.
  FTL then serves the launcher's `tls.pem` again — or regenerates it on restart
  if absent (§5.1). The unit stays `Active`.
- **Status**: `TLSPending` → `Maintenance` naming the provider. Provider-side
  request failures (lego refusing an IP SAN, for instance) **are** surfaced by
  the requirer library — `get_request_errors()` and a `certificate_denied`
  event, verified 2026-11-27 against `charmlibs-interfaces-tls-certificates`
  1.13.0 — and map to a `Blocked` naming the provider with its message
  verbatim, self-clearing when the provider later succeeds.
- `webserver.port` is untouched: ADR-0006 §2.8 stands, HTTP and HTTPS are served
  simultaneously, and the charm's own API client keeps speaking plain HTTP on
  `127.0.0.1:80`. 443 is already advertised — no port changes.

## 5. Future Work (Out of Scope)

- **`tls-dns-names` config option (the domain case)** — deferred by operator
  decision 2026-11-27. When it lands it is a config option by rule 4's residue
  test: no other charm owns the name the operator browses, it is not network
  placement, and the CSR is charm-generated — the justification goes through
  ADR-0006 §2.1 like every other option. Trigger: an operator reaches the UI by
  DNS name.
- **HTTP→HTTPS redirect** (`webserver.port = "80r,443s"`, §5.3) — deferred. It
  breaks the charm's own API client on `127.0.0.1:80` unless the client moves
  to HTTPS with the relation's CA trusted. Trigger: a security requirement for
  redirect-only serving.
- **Multi-space SANs** — the CSR carries the `certificates` binding's address; a
  unit reachable on several spaces may need more. Trigger: a real multi-space
  deployment.

Each is mirrored in [BACKLOG.md](../BACKLOG.md).

## 6. Consequences

### Positive

- Certificates a browser can accept, renewed automatically (library-driven at
  90% of validity), from whichever CA the operator integrates — the charm never
  chooses.
- The first `requires` endpoint lands with its `limit` fixed at birth, so no
  future change here can break anyone's `juju refresh`.
- Zero relations remains `ActiveStatus`; removing the relation converges back
  to the snap's own self-signed baseline.

### Negative

- **A new PyPI dependency** (`charmlibs-interfaces-tls-certificates`, plus its
  transitive `cryptography`) — real supply-chain surface, mitigated by the
  committed `uv.lock`.
- **The private key lives on disk** inside the combined PEM (`0600`, root) in
  addition to the library's Juju secret. Unavoidable: FTL reads a file (§5.3).
- **Every renewal restarts FTL** — a few seconds of DNS interruption roughly
  every 81 days per unit (90-day validity × 0.9). No hot reload exists.
- **With the self-signed provider the browser warning persists** until the
  operator trusts the provider's CA on their clients — the relation replaces an
  unmanaged certificate with a managed one; it cannot make any client trust it.
- **Key generation is code we depend on, not own** — the library generates the
  private key inside the charm's venv.
