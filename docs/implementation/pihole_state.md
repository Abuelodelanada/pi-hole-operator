# `src/pihole_state.py` — the functional core

**Module:** [`src/pihole_state.py`](../../src/pihole_state.py)
**Decided by:** [ADR-0003: Reconciler and functional core](../adr/0003-reconciler-and-functional-core.md),
[ADR-0009 §4](../adr/0009-ftl-api-client-module.md) (shared names)
**Pattern:** [The reconciler with a functional core](../pattern.md)

---

## Purpose

This is the only module in the charm with **zero IO imports**. It holds the
charm's entire decision logic and the vocabularies that logic is written in.

It imports neither `ops` nor any workload module, which has two consequences:

1. Every function in it is testable with plain `pytest` and no mocks. See
   [`tests/unit/test_pihole_state.py`](../../tests/unit/test_pihole_state.py).
2. It is the only place a name shared by two workload modules can live without a
   cycle. `pihole.py` and `ftl_api.py` both import it, and neither imports the
   other for anything but the `FTLApi` class itself. This is why the snap path
   constants live here rather than in `pihole.py` (ADR-0009 §4).

Reading `compute`, `_bootstrap`, `_converge` and their helpers (`_ntp_step`,
`_drifted_config`, `_dhcp_steps`, `dhcp_unservable`, `dhcp_port_blocked`)
tells you everything the charm does. They fit on a few screens, and no number is quoted here on purpose:
an exact count that no gate verifies goes stale on the next change, and this
document has shipped stale counts three times.

---

## Design

The module is organised in sections, each behind a `# --` divider in the file.

### Observed facts

`ServiceStatus` (what snapd reports), `APIFacts` (what one API session answers),
and `AdminPasswordState` — a four-variant union mapping the four measured oracle
outcomes from ADR-0007 §4.3:

| Observation | Variant |
|---|---|
| `pwhash` empty | `PasswordUnset` |
| `POST /api/auth` → 200 | `PasswordAccepted` |
| → 401 | `PasswordRejected` |
| → 429, or API unreachable | `PasswordUnverified` |

`PasswordUnverified` is a fourth case rather than a `bool` because "we could not
check" is not "it is wrong". Three separate `match` statements group these four
differently, because they answer three different questions — which message to
show an operator, whether to retry, and whether to reapply the password.

### The state

```python
type PiholeState = SnapAbsent | SnapPresent
```

`SnapAbsent` carries no fields. `SnapPresent` carries every fact that only
exists once the snap is installed. Nothing can construct "not installed, but
its refresh is held".

### The intent

`PiholeIntent`: `admin_password` (declared `field(repr=False)` so the password
cannot reach a log line through a `repr()`) plus the config values — the Stage 2
set, `ntp_server_enabled`, `gravity_schedule`, the Stage 7 DHCP pair
(`dhcp_enabled`, `dhcp_pool`), and the Stage 9 `local_domain`,
`local_dns_records`, `conditional_forwarding`, `dhcp_reservations`, and
`local_cnames`.
`None` in an optional field means *not managed*: the charm never writes that
key, and drift on it is not computed.

What `charm.py` actually holds is `DeclaredIntent = NoIntentYet | PiholeIntent`.
`NoIntentYet` is the follower case — no password minted yet, so there is nothing
to converge toward — and being a named variant rather than `None` is what keeps
`assert_never` on the two `match` sites that consume it.

### The outcomes

`PiholeOutcome` — the union at the top of the module is the list; this
document deliberately does not copy it, because a copy rots at the next
outcome. What matters is the shape: each variant is a value, not an
action, and `charm.py`'s `_apply` is the only thing that turns one into
an effect.

### The status decisions

`UnitStatus` is the core's own status vocabulary — `Active`, `Maintenance`,
`Blocked` — so the decision does not import `ops`. `status_without_intent`
handles `NoIntentYet`; `status_plan` handles `PiholeIntent` and returns either
`Report` or `ReportThenDiagnose`. The union is the decision about whether
snap-check still has to run, rather than a boolean beside the statuses;
`status_plan` returns `Report` when a config write was applied in this hook.

The order of the returned tuple is behaviour: ops resolves equal-priority
statuses by first-added, so the DHCP gates precede the pushed failure, and a
pushed failure stops the plan before any machine status. `snap_check_status`
maps a `SnapCheckResult` onto a `Blocked` or `None`, and `password_problem`
names the actionable password states. `charm.py` only converts each value with
`_to_ops` and adds it.

### The effect boundary and the two functions

`PiholeFacts` declares one read per fact `fetch` and `fetch_settled` need, and
nothing else. Two implementations exist: `Pihole` in production, and
`FactsStub` in the tests.

`fetch` and `fetch_settled` are the charm's **only** impure read paths, sharing
the state builder and differing only in the API read: `fetch` is single-shot
for the reconciler, while `fetch_settled` waits out a restart for status
collection when FTL is active. They short-circuit: if `installed_revision()` is
`None` they return `SnapAbsent()` without reading anything else, because none of
the other facts are knowable.

Their second parameter is `admin_password: str` — a **measurement input**, not
the intent. A salted `pwhash` cannot be compared, so the only way to observe
"does FTL accept this password" is to offer a candidate (ADR-0007 §4.3). Taking
the candidate rather than the whole intent keeps anything *desired* out of the
functions that only observe, and makes reaching for another intent field inside
either read impossible rather than merely discouraged.

`compute` dispatches on the state union:

- `SnapAbsent` → `_bootstrap`, which returns an ordered tuple of
  outcomes. The order is the correctness condition and is stated once,
  literally, in that function. The exact list lives in the source —
  this document describes shape, not counts.
- `SnapPresent` → `_converge`, which appends conditionally in the same
  order, minus whatever is already true. Helpers keep it flat:
  `_ntp_step` (the tri-state NTP comparison — unknown drifts to a
  correction), `_drifted_config` (the FTL config diff), and `_dhcp_steps`
  (the ordered DHCP corrections — one atomic pool PATCH then the
  `dhcp.active` PATCH, empty when `dhcp_unservable` or `dhcp_port_blocked`
  so the Blocked gates and the rest of convergence do not fight).

---

## Edge cases

| Case | Behaviour | Why |
|---|---|---|
| `ntp_server_active()` returns `None` (unreadable TOML) | Treated as *open* | Unknown drifts toward the correction: it is idempotent and its own read-back adjudicates. Treating it as closed would leave 123/udp bound on a machine the charm could have fixed. |
| `ntp_client_active()` returns `None` (unreadable TOML) | Treated as *enabled* (drifts to the correction) | Same reasoning as the NTP server row: unknown drifts to the correction, and the read-back after the PATCH adjudicates. The charm always disables the FTL NTP client as fixed policy (ADR-0006 §2.3, amended 2026-11-19). |
| `misc_nice()` returns `None` (unreadable TOML) | Treated as *drifted* (corrects to `-999`) | Same reasoning as the NTP rows: unknown drifts toward the correction, and the read-back after the PATCH adjudicates. The charm always disables niceness as fixed policy (ADR-0006 §2.3, amended 2026-12-02). |
| `dhcp_active` returns `None` | Treated as *open*, same as NTP | Unknown drifts toward the correction. The read-back after the PATCH adjudicates. |
| `local_domain` returns `None` (the file cannot answer) | Plain `Active`, no note | Unknown is not evidence of a non-default or disabled domain; `test_unmanaged_unknown_local_domain_is_plain_active` pins it. |
| `dns_hosts` returns `None` (the file cannot answer) | Plain `Active`, no note | Unknown is not evidence of records being present; `test_unmanaged_unknown_local_dns_records_is_plain_active` pins it. |
| `rev_servers` returns `None` (the file cannot answer) | Plain `Active`, no note | Unknown is not evidence of entries being present; `test_unmanaged_unknown_conditional_forwarding_is_plain_active` pins it. |
| `dhcp_hosts` returns `None` (the file cannot answer) | Plain `Active`, no note | Unknown is not evidence of reservations being present; `test_unmanaged_unknown_dhcp_reservations_is_plain_active` pins it. |
| `cname_records` returns `None` (the file cannot answer) | Plain `Active`, no note | Unknown is not evidence of aliases being present; `test_unmanaged_unknown_local_cnames_is_plain_active` pins it. |
| Local CNAME drift | `dns.cnameRecords` joins the existing initial `SetFTLConfig`; a change restarts FTL in place | Changing the list carries `FLAG_RESTART_FTL`; no separate outcome is needed (ADR-0006 §2.16). |
| Reservation drift with DHCP enabled or disabled | `dhcp.hosts` joins the existing initial `SetFTLConfig`; the DHCP pool PATCH still precedes `dhcp.active` | The key lives in `_drifted_config`, not `_dhcp_steps`, so the first-enable order is unchanged; reservations are stored even while DHCP is disabled (ADR-0006 §2.15). |
| DHCP enabled but no machine address in the pool's subnet | `_dhcp_steps` returns empty; `Blocked` with the reason named | FTL would log `no address range available` and clients fall back to link-local (snap-constraints §4.4). The gate is a configuration error, not a crash loop — and everything else still converges. |
| DHCP enabled but 67/udp is held by another process | `_dhcp_steps` returns empty; `Blocked` naming the port and the remedy | FTL crash-loops via `restart-condition: on-failure` when it cannot bind 67 (snap-constraints §4.4). The exemption is evidence-based — FTL up, DHCP active, *and* the port taken — so the inverse state (FTL up, 67 free) also Blocks, naming the unbound daemon (ADR-0006 §2.9). |
| Pool drift while DHCP is enabled | One atomic pool PATCH, then the `dhcp.active` PATCH | `snap set` cannot move the pool in place (invalid intermediate ranges abort the transaction); one `PATCH /api/config` applies it atomically (ADR-0006 §2.9). |
| `version` is `None` on an installed snap | `SnapPresent.version: str \| None` | The snap may declare no version. `charm.py` matches `version=str() as version` so it only reports a real one. |
| The installed revision is not the pin for this architecture | `InstallSnap()` again — a re-pin | The hold stops snapd's timer, but a manual `snap refresh` can still move the snap. The drift check is the second line of defence (ADR-0010). |
| An NTP correction is needed | `AwaitAPI()` appended too, for the same reason | The configure hook restarts FTL whenever a *changed* value lands, so a plan that closes 123/udp cannot trust a readiness fact read before it. |
| `PasswordUnverified` | **Not** reapplied | A hash is already set; rewriting it while the daemon is down is churn, and the salt means the write cannot be verified anyway. |
| `PasswordUnset` | Always reapplied | An empty `pwhash` means FTL accepts *any* password, so the config API is open to the network. |
| Fully converged machine | `(Noop(),)`, never `()` | An empty sequence and "nothing to do" are different claims. `Noop` makes the second one explicit and gives `_apply` something to log. |
| A new variant added to any union | `tox -e static` fails | Every `match` ends in `case _ as unreachable: assert_never(unreachable)`. Without it, `_apply` returns `None` and the charm reports success having skipped the new outcome. |

---

## Testing strategy

[`tests/unit/test_pihole_state.py`](../../tests/unit/test_pihole_state.py) —
**zero mocks**: no `monkeypatch`, no
`unittest.mock`, no snap. `FactsStub` implements `PiholeFacts` with plain
attributes and counts its reads.

That the file needs no mocks is not a convenience, it is the acceptance test for
the whole design. If a test here ever needs one, the decide/act split has broken
upstream.

Four groups:

| Group | Representative test |
|---|---|
| The bootstrap sequence and its order | `test_the_bootstrap_order_is_the_correctness_condition` |
| Drift: one wrong fact yields exactly one outcome | `test_one_drifted_fact_yields_exactly_one_outcome` (parametrized) |
| Password policy | `test_an_unverifiable_password_is_left_alone`, `test_an_empty_pwhash_is_always_reapplied` |
| DHCP: the unservable and port gates, the ordered steps, and the bind wait | `test_dhcp_unservable_reason_names_the_pool`, `test_dhcp_port_blocked_reason_names_the_remedy`, `test_dhcp_first_enable_orders_pool_before_active`, `test_dhcp_first_enable_waits_for_the_bind` |
| `fetch` discipline | `test_fetch_reports_an_uninstalled_machine_without_reading_further`, `test_fetch_reads_every_fact_exactly_once` |

Two tests exist specifically to defend properties that no linter checks:

- `test_fetch_reads_every_fact_exactly_once` — the "fetch once" rule. A second
  read appearing anywhere would fail it.
- `test_the_password_never_appears_in_a_repr` — the `field(repr=False)` on
  `PiholeIntent.admin_password`. Removing it is a one-character change that would
  otherwise leak a credential into `juju debug-log`.
