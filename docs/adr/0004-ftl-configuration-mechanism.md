# ADR-0004: FTL Configuration Mechanism

**Status:** Accepted
**Date:** 2026-08-07
**Amended:** 2026-09-04 — §5.2 recorded `cli_pw` as the PATCH credential; that is
wrong. A `cli_pw` session is read-only for config and is answered with 403. The
PATCH authenticates with the admin password. Re-verified on a deployed unit; see
[snap-constraints §7.2.8](../snap-constraints.md).
**Amended:** 2026-09-05 — §2.4 removed and §4 collapsed to a single mechanism: the
snap's launcher self-signs TLS and serves the webserver from the first boot
(upstream PR #15, byte-identical in the pinned revision 1400), so there is no
bootstrap-phase key and the charm no longer touches `webserver.port`.
**Amended:** 2026-12-18 — §3B and §8 corrected: a PATCH that changes a
`FLAG_RESTART_FTL` key restarts FTL in place; §5.7 records bounded tolerance of
the transient API outage in writes and in the readiness read.
**Amended:** 2026-12-18 — §5.7 also defers `snap-check` for the hook that
applied config, so its webserver probe cannot race the restart and report a
false port conflict.
**Amended:** 2026-12-18 — §5.7 splits the read entry points, moves the
snap-check rule into `status_plan`, and records the per-hook worst case.
**Amended:** 2026-12-18 — §5.7 names the bounded waits and how each can
overrun its window by an in-flight attempt.
**Amended:** 2026-12-18 — §5.7 points its list of waits at the outcomes that
carry a timeout, which adds `AwaitExporterMetrics`, and describes an attempt as
the requests it makes.
**Related:** [ADR-0003: Reconciler and Functional Core](0003-reconciler-and-functional-core.md), [ADR-0005: Status Semantics and Failure Handling](0005-status-semantics-and-failure-handling.md), [ADR-0006: Configuration Surface](0006-configuration-surface.md), [ADR-0007: Admin Password Handling](0007-admin-password-handling.md), [ADR-0009: Split the FTL API client out of `Pihole`](0009-ftl-api-client-module.md), [ADR-0011: TLS Certificates for the Admin UI](0011-tls-certificates-for-the-admin-ui.md), [snap constraints §4](../snap-constraints.md)

---

## 1. Context

The snap exposes Pi-hole FTL configuration by prefixing each upstream key with
`ftl.` and proxying `snap set` through its configure hook into `pihole.toml`.
This works well — and then does not work at all for a third of the keys,
including the single most important one.

---

## 2. Problem Breakdown

### 2.1 66 of 166 FTL keys cannot be set, or even read

snapd validates configuration option names against

```
^(?:[a-z0-9]+-?)*[a-z](?:-?[a-z0-9])*$
```

which **rejects camelCase, uppercase, and underscores**. FTL v6 uses all three
freely. Verified:

```
$ snap set pihole-by-rajannpatel ftl.dns.listeningMode=LISTEN_ALL
error: ... (invalid option name: "listeningMode")   # exit 1
```

**`dns.listeningMode` is the one that matters.** Its default is `LOCAL`; a
Pi-hole serving a network needs `ALL`. So the charm's primary use case cannot be
configured through the snap's own configuration interface.

*(Note the value vocabulary is `LOCAL | SINGLE | BIND | ALL | NONE` — not
`LISTEN_LOCAL`/`LISTEN_ALL`, as an earlier draft of this ADR stated. Corrected
from the annotated `pihole.toml`.)*

### 2.2 One reachable key is a silent no-op

`hooks/configure:213` migrates `dns.dnssec` → `dns.dnssec_enabled`. FTL v6.7
still reads `dns.dnssec`, and `dnssec_enabled` is itself an invalid snapd option
name. Verified: `snap set ftl.dns.dnssec=true` returns **exit 0** and
`pihole.toml` still reads `dnssec = false`.

So key reachability is necessary but not sufficient, and **the exit code of
`snap set` is not evidence for any key.**

### 2.3 What `snap set` does well

The configure hook already diffs the requested value against the current TOML
(`local/runtime/pihole-config.sh:160-180`) and restarts FTL only when something
changed (`hooks/configure:263-267`). Verified by PID: setting the same value
twice does not restart. **Do not reimplement that diff.**

## 3. Approaches, evaluated against spike evidence

### A. `snap run --shell` then `pihole-FTL --config`

```sh
snap run --shell pihole-by-rajannpatel.pihole-ftl \
  -c '$SNAP/usr/bin/pihole-FTL --config dns.listeningMode ALL'
```

**Verified:** `snap run --shell <app> -c '...'` **does work non-interactively**
from a Juju hook, with `$SNAP_DATA` correctly set to the revision-versioned path.

**Pros** — uses the exact mechanism the snap uses internally
(`pihole-config.sh:178`); works before the daemon serves.
**Cons** — desynchronises snapd state from `pihole.toml`; requires a manual
`snap restart`, which drops DNS; one subprocess per key.

### B. The FTL v6 HTTP API — `PATCH /api/config`

**Verified working, including on both keys that defeat `snap set`:**

| Key | `snap set` | `PATCH /api/config` |
|---|---|---|
| `dns.listeningMode` (camelCase) | `invalid option name`, exit 1 | `listeningMode = "ALL"` ✓ |
| `dns.dnssec` | exit 0, value dropped | `dnssec = true` ✓ |

Additional verified properties:

- **Some keys restart FTL in place; others apply live.** A PATCH changing a key
  flagged `FLAG_RESTART_FTL` makes FTL re-exec itself in place; the PID is
  unchanged, so it cannot witness the restart, and `cli_pw` rotates. A PATCH
  that changes nothing does not restart FTL. See §5.7 and
  [snap-constraints §7.2.3](../snap-constraints.md).
- Values **persist across an FTL restart**.
- Precise validation errors: `400` with
  `"hint": "dns.listeningMode: invalid option"` and
  `"hint": "dns.cache.size: not of type unsigned integer"`.

**But not via the `pihole api` CLI.** `api.sh`'s `GetFTLData` hardcodes `-X GET`
(line 237). A `PostFTLData` exists (line 264) but the `api` subcommand does not
use it, and there is no PATCH anywhere. The charm must issue its own HTTP
request.

**Cons** — requires the webserver up, so it cannot write before the daemon's
first boot; needs session handling; `cli_pw` rotates on every FTL restart.

### C. Run `pihole-FTL --config` directly from the host

Runs unconfined, outside the snap's mount namespace, with the wrong `$SNAP_DATA`.
**Rejected.** Recorded so it is not rediscovered as a shortcut.

---

## 4. Decision

**One mechanism: `PATCH /api/config`, for all 166 keys.**

The webserver binds port 80 from the first boot, so the HTTP API is available
for every configuration write — there is no bootstrap-versus-steady-state split.
The earlier draft of this ADR routed each key by whether snapd's validation
regex accepted it, which required a `_is_snapd_safe_key()` predicate, a
hard-coded exception for `dns.dnssec`, and two mechanisms whose failure modes
differed per key.

**`_is_snapd_safe_key` is deleted.** The reachable/unreachable distinction is an
accident of snapd's option-name validation and carries no meaning for the
workload. "Which keys must be applied before the API exists?" is a real question
with a stable, one-item answer.

Approach A is kept in reserve, not in the design: if a future key must be applied
before the daemon serves *and* is not snapd-reachable, A is the only option. No
such key exists today.

---

## 5. Design

### 5.1 The client

`ftl_api.py` owns a small HTTP client using stdlib `urllib.request` — no new
dependency. It talks to `http://127.0.0.1/api/`, port 80 of the snap's stock
`webserver.port`, which the charm does not manage. (This client lived in
`pihole.py` when this ADR was written; ADR-0009 moved it.)

*(The `pihole api` wrapper discovers the URL by querying a CHAOS TXT record,
`dig +short -p <dns.port> chaos txt local.api.ftl @127.0.0.1`. That is a more
robust discovery mechanism if the stock port ever stops being dependable.)*

### 5.2 Authentication

```
POST /api/auth   {"password": "<admin password>"}         ->  {"session": {"sid": ...}}
PATCH /api/config                                          header: sid: <sid>
DELETE /api/auth                                           header: sid: <sid>
```

`cli_pw` lives at `$SNAP_DATA/etc/pihole/cli_pw`, mode `0640`, 44 characters,
readable by root on the host.

**It is regenerated on every FTL restart — verified.** So the charm must read it
fresh on every use and must never cache it, in memory or otherwise.

**When no admin password is set (`pwhash = ""`, the default), the API accepts
unauthenticated writes.** That is a security problem the charm must close rather
than exploit; see [ADR-0007](0007-admin-password-handling.md). The client should
authenticate unconditionally and treat "auth not required" as a condition to fix,
not a convenience.

### 5.3 Payload shape

Nested, mirroring `pihole.toml`, not dotted:

```json
{"config": {"dns": {"listeningMode": "ALL", "dnssec": true}}}
```

Multiple keys can be sent in one request, which means one round trip per
reconcile rather than one per key. `compute` should therefore emit a single
`SetFtlConfig` outcome carrying the whole desired mapping.

### 5.4 Read-back is still mandatory

The API also lies, just differently:

| Input | Result |
|---|---|
| invalid value | `400`, precise hint — **good** |
| wrong type | `400`, precise hint — **good** |
| **unknown key** | **`200`, silently ignored** |

A typo in a key name returns success and does nothing. So non-negotiable #6
holds unchanged: **read `pihole.toml` back and diff against intent**, raising
`PiholeError(key, expected, actual)` on mismatch. `tomllib` is stdlib; we never
write TOML.

Map the `400` hint into the `BlockedStatus` message verbatim — it is already
phrased for a human.

### 5.5 Value serialisation

- Array keys take **JSON arrays**, natively, in the PATCH body. The CSV-to-JSON
  string conversion the old design needed for `snap set` disappears; the charm
  builds real JSON.
- Serialise from a **sorted tuple** so an unchanged config never produces a
  spurious diff.

### 5.6 `$SNAP_DATA`

Resolve through the `current` symlink. Verified that `$SNAP_DATA` inside the snap
is `/var/snap/pihole-by-rajannpatel/1348` — the revision-versioned path. **Never
hardcode a revision.**

### 5.7 Restart-flagged keys: bounded tolerance of the transient outage

Some keys the charm writes carry `FLAG_RESTART_FTL`; changing one restarts FTL
in place, and the restart re-creates `cli_pw`. The workload facts — which keys
carry the flag and how long the restart takes — live in
[snap-constraints §7.2.3](../snap-constraints.md). A reconcile must tolerate the
transient API outage that follows a write without predicting which writes
restart.

**Decision (A), chosen: bound the outage in the client.** Writes retry the
"open an admin session, PATCH, log out" unit while it raises
`APIUnavailableError` until `API_RESTART_WINDOW` runs out; a 400 is never
retried, and a retry carries the same values. Readiness adds a settled read,
`settled_facts(password)` in the client and `settled_api_facts(password)` on
`Pihole`/`PiholeFacts`, which polls while `api_ready` is false until the window
ends; the healthy path makes one probe and never sleeps. The core exposes
separate named entry points sharing the state builder: `fetch_settled` for
status collection selects the settled read only when systemd reports FTL active
(an in-place restart leaves the unit active) and the single-shot read
otherwise, so an FTL that is not running is never waited on; `fetch` for the
reconciler always takes the single-shot read because it runs before any write
in that hook — `compute` emits `AwaitAPI` when `api_ready` is false — so a
settled read there would fix nothing and only add latency while the API is
down. These are named entry points, not a boolean parameter.

The status decision lives in the core: `status_plan` takes the hook-scoped
`config_write_applied` fact and returns `Report` instead of
`ReportThenDiagnose` when a config write was applied in that hook, so
`snap-check` does not run and its webserver probe cannot land in the restart
gap after the API probe saw the old process and report a false port conflict.
`charm.py` follows the union; the next reconcile still diagnoses.

Rejected alternatives:

- **(B) PATCH with `?restart=false` and an explicit `RestartFTL`.** A hook that
  dies between the write and the restart leaves `pihole.toml` ahead of the
  running resolver with no drift visible, so the step is not safe to never run.
- **(C) Predict restarts from a key table and wait for `cli_pw` to rotate.** A
  write whose observed value was unknown may change nothing, so no restart comes
  and the wait times out; the table would also have to follow FTL.
- **(D) Report `Maintenance` whenever the API is down.** Rejected because it
  hides a broken webserver, which [ADR-0005](0005-status-semantics-and-failure-handling.md)
  reports as `Blocked`.

Negative consequences, stated plainly: changing a restart-flagged key
interrupts DNS for the restart. While the API is really down, a hook can run
the bounded waits: the outcomes in `src/pihole_state.py` that carry a timeout
(`AwaitAPI`, `WaitForDhcpBind`, `VerifyServedTLS`, `AwaitExporterMetrics`),
plus the retried write and the settled read in status collection, both bounded
by `API_RESTART_WINDOW`. They do not all stack: an `AwaitAPI` timeout raises
before any `SetFTLConfig` runs (`src/pihole_state.py`). Each loop checks its
deadline after an attempt, so a wait can overrun its window by one in-flight
attempt. An attempt is one request per `AwaitAPI` poll, and a short sequence
(authenticate, probe or PATCH, log out) for the settled read and the retried
write. Each request is bounded by `API_TIMEOUT`, so an attempt is short when
connections are refused and longest when sockets hang.
A probe that lands just before FTL starts its restart reports `Active` for the
seconds the restart lasts. The decision to use the API over `snap set` still
stands on reachability ([snap-constraints §4.1](../snap-constraints.md)).

---

## 6. Spike results

Run 2026-08-07 on an Ubuntu 26.04 LXD VM, snap rev 1348.

| Question | Answer |
|---|---|
| Does `pihole api` accept a method and a body? | **No.** GET-only; `GetFTLData` hardcodes `-X GET`. But a direct HTTP `PATCH` works. |
| Does `snap run --shell <app> -c '...'` work non-interactively? | **Yes**, with correct `$SNAP_DATA`. |
| Does `snap get` diverge after a non-`snap set` write? | **Yes.** `snap get ftl.dns.dnssec` → `false` while `pihole.toml` → `true`. |
| Is `cli_pw` readable, and does it survive a restart? | Readable (0640, 44 chars). **It rotates on every restart.** |
| Does `PATCH` restart FTL? | **No.** PID unchanged across two applications. **Corrected 2026-12-18:** the first application changed a `FLAG_RESTART_FTL` key and restarted FTL in place (PID unchanged); the second changed nothing. See §5.7. |
| Does `PATCH` validate? | Yes for values and types (`400` + hint). **No** for unknown keys (`200`, ignored). |

---

## 7. Future Work (Out of Scope)

- **Config drift from the admin UI.** An operator changing a value in the web UI
  writes `pihole.toml` directly; the charm overwrites it on the next reconcile.
  Correct convergence, but surfacing the drift as an `ActiveStatus` message would
  be kinder. Now cheap, since `GET /api/config` returns the whole tree.
- **CHAOS TXT URL discovery** (§5.1), if depending on the snap's stock port 80
  ever stops being dependable.
- **Fixing the 66-key gap upstream.** The snap's configure hook could expose
  kebab-case aliases mapping to camelCase FTL keys. That would make `snap set`
  complete — but with the API path working, this is no longer on our critical
  path. Tracked in [BACKLOG.md](../BACKLOG.md).

---

## 8. Consequences

### Positive

- **One mechanism for all 166 keys.** No routing predicate, no per-key
  exception, no `_is_snapd_safe_key`, and the `dns.dnssec` special case
  evaporates because the API applies it correctly.
- **Keys without the restart flag apply without a DNS blip — corrected
  2026-12-18.** A key carrying `FLAG_RESTART_FTL` restarts FTL in place and
  interrupts DNS for the restart; §5.7 bounds the transient API outage that
  follows. `snap set` still restarts whenever any value changes.
- **Idempotency is free**, which satisfies "safe to run twice" without a diff of
  our own.
- **Better error messages than we could have written.** FTL's `400` hints name
  the key and the violated constraint.
- Multiple keys per request means one round trip per reconcile.
- One mechanism means one failure mode to understand, and it stays stable as
  FTL's key set changes.

### Negative

- **snapd state is now permanently unreliable** as a view of FTL configuration.
  Everything lives in `pihole.toml` and nowhere else. This must be stated plainly
  in the README, because an operator's first instinct will be `snap get`.
- **Config application depends on the daemon serving HTTP.** The charm cannot
  apply steady-state config until port 80 is up, which couples configuration to
  webserver health and makes the install ordering load-bearing.
- **We own an HTTP client and session lifecycle** — auth, `sid` header,
  rotation of `cli_pw`, and cleanup — where before there was one `subprocess.run`.
- **An unknown key returns 200.** The read-back is not defence in depth; it is
  the only defence.
- If the snap ever changes `webserver.port` handling or the API's auth model, the
  charm's entire configuration path breaks at once. Concentrated risk, on an
  unofficial snap.
