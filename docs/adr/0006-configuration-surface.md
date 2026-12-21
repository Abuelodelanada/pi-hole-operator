# ADR-0006: Configuration Surface — Config Options, Relations, and Bindings

**Status:** Accepted
**Date:** 2026-08-07
**Accepted:** 2026-08-08
**Amended:** 2026-08-08 — `web-password` moved from accepted to rejected, per [ADR-0007 §3](0007-admin-password-handling.md).
**Amended:** 2026-09-05 — `snap-channel` and `snap-revision` moved from accepted to rejected: the revision is charm policy, pinned per release and held against auto-refresh, per [ADR-0010](0010-snap-revision-is-charm-policy.md).
**Amended:** 2026-09-05 — §2.10 removed and §2.8 rewritten: the snap self-signs TLS and self-protects its API since upstream PRs #15/#16 (byte-identical in the pinned revision 1400), so the charm no longer manages `webserver.port`.
**Amended:** 2026-09-07 — `dns-listening-mode` narrowed to `LOCAL | ALL | NONE`; the two dropped values and the widen-vs-narrow asymmetry are recorded in the new §2.11.
**Amended:** 2026-09-22 — §2.1 gains the five `dhcp-*` options and §2.9 is rewritten: both Stage 7 spikes are answered (flat key scheme; DHCP verified end-to-end under strict confinement), the order is two-step (pool PATCH → active PATCH), `dns-listening-mode=ALL` is required, and the unservable gate is recorded.
**Amended:** 2026-09-22 — §2.9's port-67 exemption is now evidence-based: FTL up *and* the port taken, so the inverse state (FTL up, 67 free) also Blocks with the unbound-daemon remedy.
**Amended:** 2026-09-22 — §2.9 gains the port-67 gate: `dhcp_port_blocked` stops an enable into an occupied 67/udp, with the exemption keyed on FTL owning the listener rather than on the config key alone.
**Amended:** 2026-09-22 — §2.9 records the plug-retention decision: `network-control` + `firewall-control` stay connected after DHCP is disabled, because a connected plug is passive and re-enabling reconnects via drift.
**Amended:** 2026-11-19 — §2.3 extends to the NTP *client*: `ntp.sync.active` becomes fixed intent `false`, with no config option. The host's own time sync owns the clock; in an LXD container the adjustment can never succeed, and on a VM it would compete with the host daemon.
**Amended:** 2026-12-02 — §2.3 extends to `misc.nice`: fixed intent `-999` (niceness disabled), with no config option. In an LXD container FTL cannot raise its own priority even with `process-control` connected. With both the NTP client and niceness off, `time-control` and `process-control` are no longer requested.

**Amended:** 2026-09-22 — §2.9 gains the bounded bind wait: `WaitForDhcpBind` after the enable PATCH closes the window in which a status collection would sample 67 free and Block on a self-clearing gate.
**Amended:** 2026-12-16 — §2.1 gains `local-domain`, and §2.12 records that it is managed only when set; empty means unmanaged.
**Amended:** 2026-12-17 — §2.12 records that clearing `local-domain` leaves the value on the unit and that the status reports it, per [ADR-0005 §2.3](0005-status-semantics-and-failure-handling.md).
**Amended:** 2026-12-17 — §2.1 gains `local-dns-records`, and §2.13 records whole-list ownership of `dns.hosts`, `[]` as managed empty, short-name expansion, and the exact-entry duplicate rule.
**Amended:** 2026-12-18 — §2.12 and §2.13 normalise names to lowercase after rejecting non-ASCII input instead of rejecting uppercase; §2.12 records that changing `local-domain` re-expands short names in `local-dns-records` and clearing it blocks while short names remain.
**Amended:** 2026-12-18 — §2.3 corrected: `ntp.sync.active` carries `FLAG_RESTART_FTL`, so changing it restarts FTL in place ([ADR-0004 §5.7](0004-ftl-configuration-mechanism.md)).
**Amended:** 2026-12-18 — §2.1 types `local-domain` as a DNS domain normalised to lowercase; §2.13 records that setting `local-dns-records` replaces every `dns.hosts` entry on the unit, including hand-added ones.
**Amended:** 2026-12-19 — §2.1 gains `conditional-forwarding`, and §2.14 records whole-list ownership of `dns.revServers`, `[]` as managed empty, the canonicalisation and duplicate-network rules, and the rejected alternatives.
**Amended:** 2026-12-19 — §2.14 bounds the strict-subset rationale (prefix 0 and unspecified servers), records single-label and same-domain server-group behaviour, and records the reverse-only restriction and duplicate-rule consequence.
**Amended:** 2026-12-19 — §2.14 records the mandatory-domain restriction as a deliberate cost left possible to extend, and the duplicate-rule consequence for dnsmasq server groups.
**Amended:** 2026-12-19 — §2.14 corrected: an entry without a domain forwards reverse lookups and single-label names but not a named domain, superseding the earlier "reverse-only restriction" wording; the unspecified-server rejection carries its own reason, separate from prefix 0.
**Amended:** 2026-12-20 — §2.1 gains `dhcp-reservations`, and §2.15 records whole-list ownership of `dhcp.hosts`, `[]` as managed empty, canonicalisation and duplicate rules, single-label hostname handling without stored expansion, rejection of dnsmasq lease-time/control forms and repeated hostnames, the charm's unusable-IPv4 exclusions, the DHCP-enabled pool-subnet check, the local domain from `dns.domain.name` (`lan` by default), and the rejected alternatives.
**Amended:** 2026-12-20 — §2.1 gains `local-cnames`, and §2.16 records whole-list ownership of `dns.cnameRecords`, `[]` as managed empty, duplicate and loop rules, and the rejected alternatives.
**Amended:** 2026-12-20 — §2.16 narrows the target requirement to names the unit holds locally and records the rule rejecting an alias equal to a managed `local-dns-records` or `dhcp-reservations` hostname, including its comparison and the limit that unmanaged DHCP client names are not checked; it also records that an unset `local-domain` assumes FTL's default `lan`, with the out-of-band-domain limit, compares bare hostnames for reservations while records use their full stored name, gives the reasons for rejecting TTL 0, underscores and wildcards, and cites snap-constraints for the written-name record behaviour and the TTL definition; it also records that a literal wildcard alias only answers a query for the literal name.
**Related:** [ADR-0001: Charm Scope and Specification](0001-charm-scope-and-specification.md), [ADR-0004: FTL Configuration Mechanism](0004-ftl-configuration-mechanism.md), [ADR-0007: Admin Password Handling](0007-admin-password-handling.md), [ADR-0011: TLS Certificates for the Admin UI](0011-tls-certificates-for-the-admin-ui.md)

---

## 1. Context

A config option is a **permanent public API**. Removing or renaming one breaks
every existing deployment — the same class of irreversibility as `limit` on a
relation endpoint. So `AGENTS.md` non-negotiable #4 requires checking three
alternatives, in order, before adding one:

1. Does **another charm** own this data? → a relation.
2. Is it **network placement**? → `extra-bindings` / a Juju space.
3. Is it **deployment shape** the operator sets outside the charm? → constraints,
   placement, their own tooling.

Config options are the residue, not the default. This ADR records the audit for
every option, including the rejections, so the rejections do not get silently
re-added.

---

## 2. Decisions

### 2.1 Accepted config options

| Option | Type | Justification against §1 |
|---|---|---|
| `upstream-dns` | string (CSV in, JSON array out) | Core workload intent, and operator intent rather than data another charm owns. See §2.4. |
| `dns-listening-mode` | string enum | An enum, not a raw FTL string, so the charm owns the vocabulary — and a **narrower** one: `LOCAL \| ALL \| NONE`. See §2.11. |
| `blocking-enabled` | boolean | Reachable, cheap, genuinely operational. |
| `ntp-server-enabled` | boolean, **default `false`** | See §2.3. |
| `dnssec-enabled` | boolean | Must route through the ADR-0004 fallback — `snap set` silently drops it. |
| `gravity-schedule` | string (systemd `OnCalendar`) | The snap **physically cannot** do this: the configure hook rejects all `timer.*` keys and the schedule is static in snap metadata. The charm writes a host systemd drop-in. Legitimately charm-owned. |
| `dhcp-enabled` | boolean | Operational intent — whether this appliance serves DHCP. No charm owns it; not placement; not deployment shape. See §2.9. |
| `dhcp-range-start` | string (IPv4) | Deployment-local addressing data: the *served* range, which no charm owns and Juju spaces do not express. See §2.9. |
| `dhcp-range-end` | string (IPv4) | Same class as `dhcp-range-start`. See §2.9. |
| `dhcp-router` | string (IPv4) | The gateway advertised to clients — deployment-local data, not placement. See §2.9. |
| `dhcp-netmask` | string (dotted-quad IPv4) | Same class as `dhcp-range-start`; dotted-quad only, so the validator rejects prefix-length forms. The served subnet need not equal the unit's own — the unservable gate (see §2.9) is what stops a pool the machine cannot serve. See §2.9. |
| `local-domain` | string (DNS domain, normalised to lowercase) | No charm owns the local DNS suffix and no relation interface exists for it; a Juju space does not express a DNS suffix; an out-of-band `snap set` is not deployment shape — it is untracked configuration, and the charm needs the suffix as its own input for the local DNS naming follow-ups in [BACKLOG.md](../BACKLOG.md). Empty means unmanaged. See §2.12. |
| `local-dns-records` | string (one `<IP> <HOSTNAME>` per line) | Names of infrastructure no charm manages; no `dns_record` requirer is deployed here (see §2.13); a Juju space does not express records; out-of-band UI/API edits are undeclarative and lost on recreate. Empty means unmanaged; `[]` removes all records. See §2.13. |
| `conditional-forwarding` | string (one `<CIDR>,<SERVER>,<DOMAIN>` per line) | Which server answers for which subnet and domain is network data no charm owns; no relation interface covers forwarding a zone to a server (`dns_record` is for address records); a Juju space does not express it; entries added by hand in the UI are undeclarative and lost on recreate. Empty means unmanaged; `[]` removes every entry. See §2.14. |
| `dhcp-reservations` | string (one `<MAC>,<IP>[,<HOSTNAME>]` per line) | Static DHCP lease reservations pin a MAC to an address and optional name; no relation interface owns reservations, a Juju space does not express them, and entries added by hand are undeclarative and lost on recreate. Empty means unmanaged; `[]` removes every reservation. See §2.15. |
| `local-cnames` | string (one `<ALIAS>,<TARGET>[,<TTL>]` per line) | Operator-declared local aliases have no relation interface; `dns_record` is for address records, a Juju space does not express names, and aliases added by hand in the UI are undeclarative and lost on recreate. Empty means unmanaged; `[]` removes every alias. See §2.16. |

`pydantic` parses all of these via `self.load_config(PiholeConfig,
errors="blocked")`. Dashes map to underscores automatically, `Field(alias=...)` is
honoured, and `errors="blocked"` sets `BlockedStatus` and exits 0 so Juju does not
retry a hook that can only fail again — consistent with
[ADR-0005](0005-status-semantics-and-failure-handling.md) §1.2.5.

### 2.2 Rejected, with the alternative that replaces each

| Rejected | Instead | Rule applied |
|---|---|---|
| `listen-interface` / `bind-address` | **`extra-bindings: dns`** + `self.model.get_binding("dns")`, using `network.bind_address` to bind and `network.ingress_address` to advertise. **Not declared yet** (deferred 2026-09-05): it ships with `dns.interface`, the key that consumes it. | #2 — network placement. Juju spaces own this. This is non-negotiable #4 in its purest form. |
| `web-port` as an *operator* option | Nothing. The snap's stock `webserver.port` binds 80 and 443 and the charm leaves it alone. | A port the charm does not need to manage is not a deployment choice either. |
| `install-timeout`, `readiness-timeout` | Constants in `pihole.py`. | A permanent public API for a transient problem is a bad trade. |
| `blocklists` / `adlists` | **Deferred** — see [BACKLOG.md](../BACKLOG.md). | Adlists live in the `adlist` table of `gravity.db`, not in config. Not declarative, not transactional, not idempotent. **Do not add a config option whose implementation has not been proven.** |
| `upstream-dns` as a *relation* | Kept as a config option. See §2.4 — no resolver charm and no interface exist, and upstreams are operator intent. | #1 checked, does not apply. |
| `web-password` | **Nothing.** The charm generates the admin password, owns it in a Juju secret, and exposes `get-admin-password` / `rotate-admin-password`. See [ADR-0007 §3](0007-admin-password-handling.md). | One source of truth beats two mechanisms plus a precedence rule. |
| `snap-channel`, `snap-revision` | **Nothing.** `SNAP_REVISIONS` is a charm constant — one revision per architecture — bumped per release; the snap is held against auto-refresh. See [ADR-0010](0010-snap-revision-is-charm-policy.md). | Rule 4's third alternative: the revision is the charm's release engineering, not deployment shape. The default (empty = auto-refresh) was the exposure being removed. |

### 2.3 NTP off by default — a deliberate divergence from the snap

The snap ships `ntp.ipv4.active` and `ntp.ipv6.active` defaulting to `true`, so a
stock install serves NTP on **123/udp**. That is unexpected attack surface for
something an operator deployed as a DNS appliance.

Both keys are reachable via `snap set`, so the charm *can* decide. It defaults to
`false`, and `set_ports` only opens 123/udp when the option is enabled.

**This is a divergence from upstream defaults and must be documented in the
README.** Silently changing a workload default is worse than the exposure it
prevents.

**Extended 2026-11-19 — the NTP client joins the server.** FTL also ships an
NTP *client* — `ntp.sync.active`, default `true` — that syncs against
`pool.ntp.org` hourly and adjusts the system clock. The charm holds it at
`false` as **fixed intent, with no config option**: on a Juju-managed Ubuntu
machine the host's own time sync owns the clock, so the client is redundant
where it works and a permanent error where it cannot. In an LXD container the
kernel denies the clock change even with `time-control` connected (observed
2026-11-19 on the operator's production container as FTL's UI error *"Failed
to adjust time during NTP sync: Insufficient permissions"*); on a VM, where
the plug makes it work, it would compete with the host's own daemon. Applied
through the same `PATCH /api/config` path as every other key
([ADR-0004](0004-ftl-configuration-mechanism.md)); changing it restarts FTL in
place because `ntp.sync.active` carries `FLAG_RESTART_FTL`, and the client
tolerates the transient outage ([ADR-0004 §5.7](0004-ftl-configuration-mechanism.md)).
The README documents this divergence alongside the server's.

**Extended 2026-12-02 — niceness joins them.** FTL raises its own priority to
`misc.nice = -10` by default, which needs `CAP_SYS_NICE`. In an LXD container
the kernel refuses it even with `process-control` connected, so FTL logs
`Insufficient permissions to set process priority` on every start
([snap-constraints §3](../snap-constraints.md)). The charm holds `misc.nice` at
`-999`, FTL's value for "do not touch niceness", as **fixed intent with no config
option** — the same shape as the NTP client. The cost is real but small: on a VM
FTL loses a priority boost that matters only under CPU contention. Since neither
the NTP client nor niceness is used any more, the charm stops requesting
`time-control` and `process-control`. Units that already have them keep them
connected, as with the DHCP plugs (§2.9): a connected plug is passive.

### 2.4 `upstream-dns` is a config option, and stays one

An earlier draft of this ADR claimed this option was "designed to become
relation-provided", reasoning that a future `unbound` charm would be the natural
owner of which upstream resolvers Pi-hole should use. **Both premises were checked
on 2026-08-08 and both are false:**

- **There is no `unbound` charm on Charmhub.** (`bind`, `coredns` and `designate`
  exist, but they are authoritative or managed-DNS charms, not a drop-in recursive
  resolver a Pi-hole would forward to.)
- **There is no interface for it.** The only DNS-related entry in
  `charm-relation-interfaces` is `dns_record`, which solves a different problem:
  *"the requirer is a charm that wishes to create a set of DNS records, and the
  provider is the charm managing those."* That is record registration, not resolver
  discovery.

So a relation here would have neither a counterparty nor a standardised interface,
and designing for one now would mean **inventing an interface** — which
non-negotiable #4 and the relations guidance both forbid without checking first.

**The positive case for config is strong on its own.** Upstream resolvers are
operator intent, not data another charm owns: nothing in a Juju model owns
`1.1.1.1` or `9.9.9.9`. Pi-hole's own admin UI presents them as a hand-entered
list, which is exactly the shape of a config option. This is the residue case
non-negotiable #4 describes, not a failure to look for a relation.

**If a resolver charm and an interface both appear**, revisit it then — and decide
precedence explicitly at that point rather than assuming it now. "Relation wins,
config is an override" and "config wins, relation is a default" are both
defensible; silently applying both would be the one genuinely wrong answer.
Tracked in [BACKLOG.md](../BACKLOG.md) with that trigger.

### 2.5 Relation endpoints

```yaml
provides:
  cos-agent:
    interface: cos_agent
    limit: 1
    optional: true
```

That is the only endpoint in the initial charm. Two properties are easy to
conflate and must not be:

- **`optional` is enforced by nothing.** The reference says so verbatim: *"Not
  enforced by Juju, but used by other tools."* It is documentation. The guarantee
  that the charm comes up clean with zero relations lives in `_reconcile` and
  `collect_unit_status`. **A correct `charmcraft.yaml` is not evidence.**
- **`limit` *is* enforced by Juju**, on all three roles, and is **not safely
  reversible**: `preUpgradeRelationLimitCheck` means publishing a revision that
  adds `limit: 1` to an endpoint where a user already has two relations **breaks
  their `juju refresh`**. Decide it once, now.

Note that every application implicitly provides a `juju-info` endpoint that cannot
be declared or removed, and explicit matching endpoints take precedence over it.
So `juju integrate pihole opentelemetry-collector` may resolve to something other
than `cos-agent`. **Always name both endpoints explicitly** in tests and docs.

### 2.6 Reconciling relations tolerates absence

`self.model.relations["not-declared"]` raises `KeyError`; a declared endpoint with
zero integrations returns `[]`, which is what "optional by default" relies on.
During `relation-broken` the breaking relation is **already excluded** from the
list.

So: no `if relation is None: return` guards at the top of `_reconcile` — iterate
over possibly-empty collections instead. A reconciler that bails early on a
missing relation stops converging everything downstream of it.

Anything writing an app databag must be guarded by `self.unit.is_leader()`, and
`leader_elected` must be in the reconciler's event list or a newly elected leader
never publishes.

### 2.7 Actions, and the one Juju-version trap

Actions are the escape hatch for imperative operations that do not belong in
`_reconcile`, and they are the one place a per-event handler is correct — they
cannot be deferred, which is the official test.

| Action | Purpose |
|---|---|
| `snap-check` | Run the snap's own diagnostic; return stdout and exit code verbatim. |
| `update-gravity` (`force: boolean`) | Refresh blocklists now instead of waiting for the weekly timer. |
| `get-admin-password` | Retrieve the admin UI password (from the secret, never from snapd state). |
| `free-port-53` | The remedy named in the port-53 `BlockedStatus` message. |

**Always set `additionalProperties` explicitly.** The default differs between
Juju 3 (`true`) and Juju 4 (`false`), so omitting it means the behaviour changes
under you.

### 2.8 Ports are computed from config

```python
ops.Port("tcp", 53), ops.Port("udp", 53), ops.Port("tcp", 80), ops.Port("tcp", 443)
```

plus 123/udp only when NTP is enabled, and 67/udp only when DHCP is. DHCPv6 is
never advertised — the charm manages no `dhcp.ipv6` key, so FTL's DHCPv6 server
(547/udp) is never enabled.

**443 is advertised** because the snap's launcher self-signs a TLS certificate on
first boot and serves it — a real listener, with a self-signed certificate the
operator's browser will warn about.

Three traps:

- **`ops.TCPPort` / `ops.UDPPort` do not exist in `ops`** — only in `ops.testing`.
  Production code uses `ops.Port`.
- **A bare `int` means TCP.** `set_ports(53)` opens 53/tcp only. Omitting 53/udp
  is the single easiest way to ship a broken DNS charm.
- **This is documentation, not enforcement.** `open-port` has no effect unless the
  application is exposed, and **the LXD provider implements no firewaller at all**
  — there is no `OpenPorts`/`ClosePorts`/`IngressRules` in
  `internal/provider/lxd/`. On LXD, port 53 is reachable with or without
  `juju expose`. Never write a test asserting otherwise, and say so in the README
  because MAAS/EC2 behave differently from every test we run.

`set_ports` is declarative and diffs against `opened_ports()`, which is what makes
it a correct reconcile step. Do not mix it with `ops.hookcmds.open_port`.

### 2.9 DHCP is accepted, verified, and gated on servability

`dhcp-enabled`, `dhcp-range-start`, `dhcp-range-end`, `dhcp-router`,
`dhcp-netmask` — with cross-field pydantic validation so enabling DHCP without a
complete pool is `Blocked` rather than a crash loop.

**Both Stage 7 spikes are answered (2026-09-22)**
([snap-constraints §4.4](../snap-constraints.md)):

1. **DHCP works end-to-end under strict confinement.** On a scratch LXD container
   with port 67 free, `network-control` + `firewall-control` connected,
   `dns.listeningMode=ALL`, and a pool matching the interface's subnet, FTL bound
   `0.0.0.0:67` with no AppArmor denial and no crash-loop, and a client on a
   dedicated LXD bridge received a lease from FTL. The earlier `EADDRINUSE` was
   LXD's host dnsmasq on `lxdbr0:67` — a port conflict, not confinement.
2. **The flat key scheme lands.** `ftl.dhcp.start/end/router/netmask` → `[dhcp]`
   in `pihole.toml`. The nested scheme (`ftl.dhcp.ipv4.range.*`) is rejected by
   the configure hook (exit 1, transaction rolled back). The wiki's two sets are
   not both right; the snap decides: flat.

**Ordering is two-step and lives in `compute`'s output sequence:** one atomic
pool PATCH (`dhcp.start/end/router/netmask` together) → `dhcp.active` PATCH
**last**. Setting `active` first fails with *"DHCP start address is not valid"*,
and `restart-condition: on-failure` turns that into a crash loop rather than a
degraded service. `snap set` cannot move the pool in place (invalid intermediate
ranges abort the transaction), but one `PATCH /api/config` applies the pool
atomically — the charm applies config through the API (ADR-0004), so no
disable/enable dance is needed.

**`dns-listening-mode=ALL` is required when DHCP is enabled.** FTL's default
`LOCAL` binds localhost only, so every lease would point at a resolver that
refuses the client. The pydantic validator raises → `Blocked`.

**The charm must not silently enable DHCP on an interface it cannot serve.** The
serving interface needs an address in the pool's subnet, or FTL logs `no address
range available` and clients fall back to link-local. `compute` gates on the
`machine_ipv4_addresses` fact: `dhcp_unservable(state, intent)` → `Blocked` with
the reason named, and `_dhcp_steps` returns empty so everything else still
converges. A pool whose subnet contains no machine address is a configuration
error, not a crash loop.

**The charm must not enable DHCP into an occupied 67/udp.** FTL crash-loops via
`restart-condition: on-failure` when it cannot bind the port, so `compute` gates
on the `port67_free` fact (a UDP bind probe): `dhcp_port_blocked(state, intent)`
→ `Blocked` naming the port and the remedy, and `_dhcp_steps` returns empty. The
exemption is evidence-based — FTL up **and** the port taken — not inferred from
the config key alone (rule 6): `dhcp.active` says "we configured DHCP", not
"FTL bound 67". After a reboot where another service won the port, the key is
still true but the daemon is down, and the gate must fire with the port remedy
rather than let the StartFtl push name port 53. The inverse state fires too:
FTL up with 67/udp free means the DHCP server never bound the port, and the
Blocked names that rather than reporting Active.

**The enable is verified by a bounded wait, not by the gate alone.** The
`dhcp.active` PATCH lands in `pihole.toml` before FTL binds 67/udp, so a status
collection in that window would sample the port free and Block on a gate that
self-clears. `compute` therefore appends `WaitForDhcpBind` after the enable
PATCH: the apply step polls `ss -lunp` until `pihole-FTL` is named on a 67/udp
socket, and fails the reconcile if the daemon never binds. The evidence is the
owner, not the port — a free port is not proof FTL serves DHCP (rule 6).

**The DHCP plugs are connected when enabled and retained after disable —
deliberately.** `network-control` + `firewall-control` are connected on the
first enable and never disconnected, even though the roadmap's draft promised
"connected only when enabled". Retention is the decision, not an oversight: a
connected plug is *passive* — it grants capability and does nothing unless FTL
uses it, so a disabled DHCP server holds no active effect (unlike the gravity
timer, whose `RemoveGravityTimer` exists because a running timer *is* an active
effect). Disconnecting is itself a privileged operation that can fail mid-
reconcile, and re-enabling reconnects through the existing plug-drift check
(`ConnectPlugs` + `RestartFtl`), so the cycle is safe. The cost is a retained
capability on machines that once served DHCP; revisit if a least-privilege
review or a real conflict ever makes it matter (BACKLOG).

**Ports:** 67/udp only, advertised when DHCP is enabled in config (on intent,
not on `dhcp.active` — an unservable pool still opens the port while the Blocked
status tells the operator what to fix). DHCPv6 is never advertised — the charm
manages no `dhcp.ipv6` key, so FTL's DHCPv6 server (547/udp) is never enabled
(§2.8).

### 2.11 The enum is narrower than FTL's, deliberately

FTL accepts `LOCAL | SINGLE | BIND | ALL | NONE`, default `LOCAL` — not
`LISTEN_LOCAL`/`LISTEN_ALL` as an earlier draft stated
([snap-constraints §4.1](../snap-constraints.md)). The charm exposes three of the
five.

`SINGLE` and `BIND` both bind to one interface named by `dns.interface`, which
this charm does not manage. Setting either without it lets FTL stop answering DNS
while the readiness gate — which talks to the API on port 80 — still reports
`ActiveStatus`: the worst failure shape this charm has, a silent one that looks
converged. They can be accepted later, together with an option that names the
interface.

The asymmetry is the reason to start narrow: **widening an enum is backward
compatible, narrowing one is not.** A value this charm never accepted cannot be
in anyone's deployment, whereas removing `SINGLE` after a release breaks every
model that set it — the §1 irreversibility that governs the whole surface.

### 2.12 `local-domain` is managed only when set

`local-domain` is a string, default empty. Empty (`""`) means **unmanaged**: the
charm neither reads `dns.domain.name` for intent nor writes it, so deployments
that do not set the option keep whatever value the file holds. A non-empty value
is a DNS domain (letters, digits, hyphens; labels of 1–63 characters, name of at
most 253 after stripping one trailing dot): non-ASCII input is rejected before
lowercasing, then letters are converted to lowercase, and pydantic validates the
result so an invalid value blocks the unit. Input is normalised rather than
rejected because DNS names are case-insensitive; the charm sends the lowercase
form, so the read-back stays exact, and accepting more input is
backwards-compatible. When set, the charm owns `dns.domain.name` through the
existing FTL-API config path, and drift is reconciled like any other optional
key. FTL applies the key itself, so no separate restart outcome is needed — see
[snap-constraints §7.2.3](../snap-constraints.md) for the in-place re-exec
behaviour. Changing `local-domain` restarts the DNS resolver briefly and
re-expands short hostnames in `local-dns-records`; records, CNAMEs and DHCP
hostnames set outside the charm are not rewritten. Clearing `local-domain` while
`local-dns-records` has short hostnames blocks the unit until those records use
full names.

Approach (A), chosen: manage `dns.domain.name` through the existing FTL-API
config path only when `local-domain` is non-empty; empty leaves it unmanaged.

Rejected alternatives:

- **(B) No option — out-of-band `snap set` or API.** Leaves the suffix
  untracked and unowned: the charm cannot use it as an input for the local DNS
  naming follow-ups in [BACKLOG.md](../BACKLOG.md), and a deployment's
  configuration lives in two places.
- **(C) Always managed with default `lan`, and `""` meaning "disable the
  domain".** A charm upgrade would overwrite out-of-band values in
  `pihole.toml` with its default; the charm would also have to invent a
  "disable" value distinct from FTL's own semantics.
- **(D) Infer the domain from observed FTL state.** Intent comes from the model,
  not from the workload; adopting whatever the file currently holds would make
  drift indistinguishable from intent and prevent the charm from correcting it.

Consequences: "no local domain" is not expressible through the option — empty
means unmanaged, not disabled; clearing the option leaves the value on the unit,
and when it is non-default or disabled the status reports it as an `Active`
message naming the observed state and the available remedies
([ADR-0005 §2.3](0005-status-semantics-and-failure-handling.md));
each change of the domain restarts the DNS resolver in place and re-expands
short hostnames in `local-dns-records`; records, CNAMEs and DHCP hostnames set
outside the charm are not rewritten.

### 2.13 `local-dns-records` owns the whole `dns.hosts` list

`local-dns-records` is a multiline string, default empty. One record per
non-blank line as `<IP> <HOSTNAME>`; the charm validates each line (an address
canonicalised by `ipaddress.ip_address`, one hostname under the same label rule
as `local-domain`) and stores it with a single space. Hostnames are rejected
before lowercasing if non-ASCII, then converted to lowercase; DNS names are
case-insensitive, the charm sends the lowercase form so the read-back stays
exact, and accepting more input is backwards-compatible. Empty means
**unmanaged**: the charm neither reads `dns.hosts` for intent nor writes it.
The literal `[]` means **managed empty**, removing every record. When set, the
charm owns `dns.hosts` as a whole list through the existing FTL-API config
path: setting the option replaces every `dns.hosts` entry on the unit,
including entries added by hand. FTL rewrites its custom HOSTS file without
restarting ([snap-constraints §7.2.9](../snap-constraints.md)). A short hostname
(no dot) is expanded with `local-domain` when that option is set and is invalid
without it; a single label ending in a dot (`nas.`) is rejected rather than
expanded, while a dotted name ending in a dot (`nas.lan.`) is accepted with the
trailing dot stripped. Duplicate rejection is by exact entry — same canonical
address and same hostname — so a host can carry both its IPv4 and IPv6 records.
Rejecting the same hostname with different addresses would forbid exactly that
dual-stack case.

Rejected alternatives:

- **A `dns_record` provider relation.** A `dns_record/v0` interface
  specification exists in the charmlibs reference, but it is record
  registration and no requirer is deployed here. Deferred with a trigger in
  [BACKLOG.md](../BACKLOG.md).
- **Relying on records added by hand in the UI.** Undeclarative and lost when
  the unit is recreated; the charm cannot reconcile drift or carry them across
  a deployment.

Consequences: clearing the option leaves the records on the unit and the status
reports them ([ADR-0005 §2.3](0005-status-semantics-and-failure-handling.md));
the charm's accepted set is a strict subset of FTL's hosts syntax: a single
hostname per entry (FTL accepts several), hostnames under the lowercase label
rule (within `valid_domain`), no comment or newline, and canonical addresses
that parse with `inet_pton` (no IPv6 scope id).

### 2.14 `conditional-forwarding` owns the whole `dns.revServers` list

`conditional-forwarding` is a multiline string, default empty. Each non-blank
line is `<CIDR>,<SERVER>,<DOMAIN>`, trimmed; the charm always writes the entry
as `true,<CIDR>,<SERVER>,<DOMAIN>` and stores entries in written order. CIDR
must carry a prefix and is canonicalised with
`ipaddress.ip_network(..., strict=True)`; a bare address is rejected with the
single-host prefix suggested, and host bits set are rejected naming the network
address. SERVER is an IPv4 or IPv6 address with an optional `#port` from 1 to
65535 given in digits (scope id rejected). DOMAIN is rejected if non-ASCII,
lowercased, stripped of one trailing dot, and follows the same label rule as
`local-domain`; single labels are allowed and no short-name expansion occurs. A
canonical network may appear once; the second line is rejected naming both
lines. The same domain with different networks is allowed. Empty means
**unmanaged**: the charm never writes `dns.revServers` and leaves what is on the
unit. The literal `[]` means **managed empty**, removing every entry. When set,
the charm owns `dns.revServers` as a whole list through the existing FTL-API
config path: setting the option replaces every entry on the unit, including
entries added by hand. Changing it restarts FTL in place
([snap-constraints §7.2.10](../snap-constraints.md)); no separate outcome is
needed.

The strict subset is bounded for reasons, not just conservatism: a prefix of 0
is rejected because dnsmasq rejects it during the syntax test FTL runs before
replying to the PATCH, which would turn it into a generic push-failure
`Blocked`. An unspecified server (`0.0.0.0` or `::`) is rejected for a different
reason: FTL accepts and stores the entry, but it cannot serve — `0.0.0.0` was
observed on a unit to be stored while dnsmasq silently discards it, and `::`
was observed on a unit to be stored while lookups for its domain time out
([snap-constraints §7.2.10](../snap-constraints.md)). Every entry also emits
`server=//<target>` for single-label names; all such servers form one dnsmasq
group, so with several entries any configured server may answer any single-label
query. The duplicate rule has the same group consequence for a domain: in
dnsmasq all servers listed for a domain form one group, so a domain that appears
on two networks is answered by either target for every client, not by the server
of the client's own subnet ([snap-constraints §7.2.10](../snap-constraints.md)).
Deliberate restriction: FTL accepts an entry without a domain, which forwards
reverse lookups and single-label names but not a named domain; the option does
not offer that form, keeps the line `<CIDR>,<SERVER>,<DOMAIN>`, and rejects
two-field lines. The cost is that an operator who wants only reverse lookups
forwarded has no valid input; leaving the domain optional is a possible
extension.

Approach (A), chosen: a config option for the forwarding map, because the
operator owns which server answers for which subnet and domain.

Rejected alternatives:

- **A relation.** No relation interface covers forwarding a zone to a server;
  `dns_record` is for creating address records, not zone forwarding.
- **Entries added by hand in the UI.** Undeclarative and lost when the unit is
  recreated; the charm cannot reconcile drift or carry them across a deployment.

Consequences: clearing the option leaves the entries on the unit and the status
reports them ([ADR-0005 §2.3](0005-status-semantics-and-failure-handling.md));
changing the option briefly interrupts DNS for the restart; the charm's accepted
set is a strict subset of FTL's syntax (always enabled, CIDR prefix mandatory
and non-zero, server must be an IP address and not unspecified, domain mandatory
and lowercase, port 1–65535).

### 2.15 `dhcp-reservations` owns the whole `dhcp.hosts` list

`dhcp-reservations` is a multiline string, default empty. Each non-blank line is
`<MAC>,<IP>[,<HOSTNAME>]`, trimmed and comma-split into two or three fields; the
charm stores entries in written order as `<mac>,<ip>` or
`<mac>,<ip>,<hostname>`. MAC must be exactly six hex octets separated by colons
or hyphens, using one separator style; it is lowercased and canonicalised to
colons. Wrong octet counts, wildcards, other separators, mixed separators, and a
hardware-type prefix are rejected. IP must be an IPv4 address, canonicalised by
`ipaddress.IPv4Address`; the unspecified address, multicast, loopback, and the
limited broadcast address are rejected. Those exclusions are the charm's own:
FTL's validator checks only array shape and newlines, and dnsmasq's parser only
syntax-checks with `inet_pton`
([snap-constraints §7.2.11](../snap-constraints.md)). HOSTNAME is optional:
non-ASCII input is rejected, the value is lowercased, and it must be a single
label; a dotted name is rejected with a message to omit the domain because the
local domain is added for DHCP clients. A bare number with an optional time unit
(`s`, `m`, `h`, `d`, or `w`), `infinite`, and `ignore` are rejected as
hostnames: dnsmasq's `dhcp-host` parser reads those third fields as a lease time
or a control keyword and leaves the host unnamed or unserved, while FTL stores
the string verbatim ([snap-constraints §7.2.11](../snap-constraints.md)). A name
that merely starts with a digit followed by a letter, such as `1a`, stays
accepted because dnsmasq routes it to the hostname branch.

The hostname is stored short and is never expanded in `pihole.toml`; dnsmasq
adds whatever the unit holds in `dns.domain.name` to the DHCP client's lease,
`lan` by default; when `dns.domain.name` is empty, no `domain=` line is written
([snap-constraints §7.2.11](../snap-constraints.md)). A canonical MAC, a
canonical IP, and a lowercased hostname may each appear once; the second line is
rejected naming both lines. A repeated hostname is rejected because dnsmasq
gives a name to one client at a time, so one of the two clients would be left
without a name ([snap-constraints §7.2.11](../snap-constraints.md)). Empty means
**unmanaged**: the charm never writes `dhcp.hosts` and leaves what is on the
unit. The literal `[]` means **managed empty**, removing every reservation. When
set, the charm owns
`dhcp.hosts` as a whole list through the existing FTL-API config path: setting
the option replaces every reservation on the unit, including entries added by
hand.

When DHCP is enabled, each reservation address must be inside the pool's subnet
derived from `dhcp-range-start` and `dhcp-netmask`, using the same subnet
membership test as the router check; a later pool change that leaves an
existing reservation outside the subnet is rejected. An address outside the
dynamic range but inside the subnet is served normally. When DHCP is disabled
the address is not checked. The rule exists because FTL emits no `dhcp-host`
line unless DHCP is active (`src/config/dnsmasq_config.c` around line 681 and
the emission block around lines 759–770), while dnsmasq skips a host entry
whose address is outside every range's subnet
(`src/dnsmasq/dhcp-common.c` around lines 361–366); such a client gets a
dynamic lease and no name while the unit stays `Active`
([snap-constraints §7.2.11](../snap-constraints.md)). Reservations take effect
only when DHCP is enabled: the value is stored in `pihole.toml`, and FTL emits
no `dhcp-host` line until `dhcp.active` is true. The key rides the existing
`_drifted_config` PATCH, not `_dhcp_steps`, so the first-enable order (pool
PATCH before `dhcp.active`, §2.9) is unchanged. Changing it restarts FTL in
place because `dhcp.hosts` carries `FLAG_RESTART_FTL`; no separate outcome is
needed.

Approach (A), chosen: a config option for static DHCP reservations, because the
operator owns which MAC receives which address and name.

Rejected alternatives:

- **A relation.** No relation interface owns DHCP lease reservations; a
  `dns_record` interface is for address records, not DHCP reservations.
- **Entries added by hand in the UI.** Undeclarative and lost when the unit is
  recreated; the charm cannot reconcile drift or carry them across a deployment.

Consequences: clearing the option leaves the reservations on the unit and the
status reports them ([ADR-0005 §2.3](0005-status-semantics-and-failure-handling.md));
changing the option briefly interrupts DNS for the restart; the charm's accepted
set is a strict subset of FTL plus dnsmasq syntax (MAC format and separator
fixed, IPv4 only with the unspecified, multicast, loopback and limited
broadcast addresses rejected, reservations inside the pool's subnet when DHCP
is enabled, a single lowercase label for the optional hostname with dnsmasq
lease-time/control forms rejected, no duplicate MAC, IP, or hostname, and no
lease time, tags, client id, or `ignore` fields).

### 2.16 `local-cnames` owns the whole `dns.cnameRecords` list

`local-cnames` is a multiline string, default empty. Each non-blank line is
`<ALIAS>,<TARGET>[,<TTL>]`, trimmed and comma-split into two or three fields;
the charm stores entries in written order as `<alias>,<target>` or
`<alias>,<target>,<ttl>`. ALIAS and TARGET reject non-ASCII input, are
lowercased, strip one trailing dot, and follow the same label rule as
`local-domain`: letters, digits and hyphens, labels of 1–63 characters, names
of at most 253 characters, and single labels allowed; no short-name expansion
is stored. TTL is optional, ASCII digits only, a whole number from 1 to
2147483647, and stored as decimal text without leading zeros. An alias may
appear once; the second line is rejected naming both lines, because the
bundled dnsmasq refuses to start with a repeated alias
([snap-constraints §7.2.12](../snap-constraints.md)). An alias whose target is
itself, and any chain of aliases that returns to an earlier alias, is rejected
naming the lines in the chain, because dnsmasq detects CNAME loops and aborts
([snap-constraints §7.2.12](../snap-constraints.md)).

Empty means **unmanaged**: the charm never writes `dns.cnameRecords` and leaves
what is on the unit. The literal `[]` means **managed empty**, removing every
alias. When set, the charm owns `dns.cnameRecords` as a whole list through the
existing FTL-API config path: setting the option replaces every alias on the
unit, including entries added by hand. Changing it restarts FTL in place
because `dns.cnameRecords` carries `FLAG_RESTART_FTL`
([snap-constraints §7.2.12](../snap-constraints.md)); no separate outcome is
needed.

The target is not checked for existence. It must be a name the unit holds
locally and not one learned from upstream: a record in `local-dns-records`, a
DHCP client name, or another alias. dnsmasq answers a configured alias itself
and looks the target up only in its own cache, so it never forwards the target
query upstream ([snap-constraints §7.2.12](../snap-constraints.md), which cites
`answer_request` in `src/dnsmasq/rfc1035.c`). A warning channel for a missing
target does not exist.

An alias must not equal a hostname managed by `local-dns-records` or
`dhcp-reservations`: dnsmasq answers the alias and never returns the managed
address record, hiding that name. The comparison lowercases both names and
expands a short hostname with `local-domain` when set, or with FTL's default
domain `lan` when `local-domain` is unset; a short name in `local-dns-records`
requires `local-domain` by that option's own validation, so the assumed default
applies to reservation hostnames. For reservations it compares each alias
with both the bare hostname and the name under the domain, because dnsmasq
publishes each lease under its FQDN and, when `dhcp-fqdn` is unset, also under
its bare hostname ([snap-constraints §7.2.11](../snap-constraints.md)). Records
in `local-dns-records` are compared under their full stored name only, because
dnsmasq serves a record from `dns.hosts` only under the name as written
([snap-constraints §7.2.12](../snap-constraints.md)); a short record hostname
is stored expanded with `local-domain`, and its bare form is not served. If
the unit holds a domain set out of band that is neither
`lan` nor the configured `local-domain`, the comparison may miss or
over-reject; the operator names the real domain in `local-domain` to make it
exact. Names of DHCP clients not managed by the charm are not checked, because
the charm does not know them. The option description and README state the rule.

The strict subset extends to values dnsmasq accepts. A TTL of 0 is rejected
because the dnsmasq manual defines the CNAME TTL as a positive integer and a
zero would be indistinguishable from writing no TTL at all: FTL writes no
`local-ttl` line, dnsmasq's `local_ttl` defaults to zero, and a CNAME without
a TTL takes that value ([snap-constraints §7.2.12](../snap-constraints.md)).
Names containing `_` are rejected because the charm uses one name rule across
these options, so an operator who writes a name the same way gets the same
result everywhere. Names starting with `*` are rejected because they are not
names under that shared rule and would answer no query on this unit: wildcard
matching for CNAMEs at tag v6.7 exists only in the authoritative-zone path, so
`*.example.com` is stored as a literal name that matches no other name, and
only a query for the literal name would be answered.

Approach (A), chosen: a config option for operator-declared local aliases,
because the operator owns which local name aliases which target.

Rejected alternatives:

- **A relation.** No relation interface carries local aliases; `dns_record` is
  for address records, not aliases.
- **Aliases added by hand in the UI.** Undeclarative and lost when the unit is
  recreated; the charm cannot reconcile drift or carry them across a
  deployment.

Consequences: clearing the option leaves the aliases on the unit and the status
reports them ([ADR-0005 §2.3](0005-status-semantics-and-failure-handling.md));
changing the option briefly interrupts DNS for the restart; the charm's
accepted set is a strict subset of dnsmasq's syntax (one alias per entry,
validated names, bounded TTL, no duplicate alias or loop).

---

## 3. Consequences

### Positive

- Every accepted option carries a written justification and every rejection names
  its alternative, so "can we just add an option for X" has a rubric to be
  measured against. (§2.1 is the list; this section quotes no count, because four
  rounds of edits made every count here wrong.)
- Rejecting a `listen-interface` option leaves DNS placement to Juju spaces, which
  is where operators already manage it — though the binding that would express
  that is not declared yet (§2.2).
- The `upstream-dns` decision now rests on a checked fact — no resolver charm, no
  interface — rather than on speculation about a charm that does not exist.
- Deciding `limit: 1` on `cos-agent` now avoids breaking `juju refresh` later.
- Gating DHCP behind verification keeps an unproven feature from shipping as if it
  were supported.

### Negative

- Even a handful of options is a large permanent API surface for a first release.
  Each one is a compatibility commitment we cannot walk back.
- `ntp-server-enabled=false` diverges from the workload's own default, so an
  operator comparing the charm against a manual install will see different
  behaviour. Documented, but still a surprise.
- `gravity-schedule` takes a raw systemd `OnCalendar` string, which leaks an
  implementation detail into the public API. The alternative — inventing a
  charm-specific schedule vocabulary — is worse, but this is not free.
- `dns-listening-mode` as an enum means the charm must track FTL's vocabulary and
  translate. If FTL adds a mode, the charm needs a release to expose it.
- Rejecting `blocklists` means the charm's most visible Pi-hole feature — which
  lists are blocked — is not manageable through the charm at all in the first
  release. This is the most likely source of user disappointment, and it is a
  deliberate trade against shipping an unproven non-idempotent reconcile step.
