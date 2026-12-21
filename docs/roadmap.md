# Implementation roadmap

**Status:** Accepted — each stage's acceptance block records its own state
**Last updated:** 2026-12-20
**Audience:** `charm-engineer`

Staged delivery plan for the charm specified in
[ADR-0001](adr/0001-charm-scope-and-specification.md). Each stage is
independently shippable and leaves the repository green and reviewable.

Design rationale is **not** repeated here — this document sequences work and
defines acceptance. For *why*, follow the ADR links.

---

## How to read this

| Doc | Answers |
|---|---|
| [`overview.md`](overview.md) | A two-minute map: the pattern, and what each file in `src/` is for. |
| [`pattern.md`](pattern.md) | How the charm decides what to do, taught with a small example that is not Pi-hole. |
| [`adr/`](adr/) | Why the charm is shaped this way. Decisions, alternatives, consequences. |
| [`snap-constraints.md`](snap-constraints.md) | What the workload actually does. Verified facts, cited by the ADRs. |
| [`implementation/`](implementation/) | How a module that already exists works, and the edge cases it encodes. |
| **this file** | In what order we build it, and how we know a stage is done. |
| [`BACKLOG.md`](BACKLOG.md) | What we deliberately are not building yet, and the trigger to revisit. |

`docs/implementation/` gets one document per module as that module lands —
documenting code that exists, not code we intend to write. Present today:
[`pihole_state.md`](implementation/pihole_state.md),
[`pihole_exporter.md`](implementation/pihole_exporter.md) (Stage 6).

---

## Stage sequencing rationale

Two ordering decisions are load-bearing and not obvious:

1. **The functional core lands in Stage 1, not later.** Retrofitting
   fetch/compute/apply onto an imperative reconciler is a rewrite, and the
   push-status channel ([ADR-0005](adr/0005-status-semantics-and-failure-handling.md)
   §2.4) is worse still — adding it late means auditing every status path again.
   Architecture is present from the first functional stage; only its *scope* grows.
2. **Stage 2 opens with a spike, not with code.** The mechanism for the 66
   unreachable FTL keys is unresolved
   ([ADR-0004](adr/0004-ftl-configuration-mechanism.md) §6). A guessed command
   that silently no-ops is the exact failure this charm is designed to prevent.

---

## Stage 0 — Scaffold and toolchain

**Goal:** a charm that packs, deploys, and reaches `ActiveStatus` doing nothing.
Proves the toolchain before any workload risk enters.

**Reference:** [ADR-0002](adr/0002-tech-stack-and-repo-architecture.md)

**Deliverables**

- `charmcraft.yaml`: `base: ubuntu@26.04`, `platforms: {amd64:, arm64:}`,
  `parts.charm.plugin: uv`, `build-snaps: [astral-uv]`. No Kubernetes keys.
  `summary` ≤ 78 chars. `links.documentation` points at *this charm's* docs.
- `pyproject.toml`: `requires-python = ">=3.14"`; deps per ADR-0002 §2.5; ruff
  with `line-length = 99` **and** `max-doc-length = 72`; `PLC0415` in `select`;
  pyright strict; coverage `fail_under = 90`.
- `uv.lock` committed. `tox.ini` with `flaplint` outside `env_list`.
- `.jujuignore` (including `/.opencode`), `icon.svg`, `README.md`,
  `CONTRIBUTING.md`.
- `src/charm.py`: full observer wiring, `_reconcile` as a no-op,
  `collect_unit_status`, and the `_reconcile_failure` attribute **already present**.
  Entry point `ops.main(PiholeCharm)`.
- `tests/unit/conftest.py` with the shared fixtures. **`testing.Model(type="lxd")`
  is mandatory** — `ops.testing` defaults to `kubernetes`, and a machine charm
  tested with the default is in the wrong environment.
- CI on **3.14 only** — the sole interpreter in the 26.04 archive.
- **Integration tests run in LXD containers** — the snapd bootstrap defect
  cleared (ADR-0002 §2.2.2, resolved 2026-09-23) and the suite moved to
  containers the same day. The DHCP servable test (port 67) — the piece the
  suite had never exercised in a container — **passed in a container the same
  day** (2026-09-23). **New container-specific finding:** the Stage 3 gate
  `test_ftl_log_is_free_of_capability_warnings` **fails in a container** —
  connecting `process-control` no longer silences the `CAP_SYS_NICE` warning
  in `FTL.log` (verified on a fresh Juju-created container *and* on the
  operator's production container, machine 7). The charm's runtime
  capability guarantees therefore differ between VM and container. The
  BACKLOG entry this note once pointed to was never written; **resolved
  2026-12-02** by holding `misc.nice` at `-999` (ADR-0006 §2.3).

**Acceptance**

- [x] `tox -e lint,static,unit` green; `charmcraft pack` succeeds.
- [x] `charmcraft analyse` resolves `language: python` and `framework: operator`.
- [x] Deploys on LXD and reaches `active/idle` with **zero relations**.

---

## Stage 1 — Install, free port 53, start, restore on removal

**Goal:** a working Pi-hole answering DNS, with the host recoverable. Highest-risk
stage; everything after it is elaboration.

**Reference:** [ADR-0003](adr/0003-reconciler-and-functional-core.md),
[ADR-0005](adr/0005-status-semantics-and-failure-handling.md),
[ADR-0007](adr/0007-admin-password-handling.md),
[snap-constraints §2, §5.1, §5.2, §8, §10, §11](snap-constraints.md)

> **Two workload defects make this stage bigger than it looks.** A stock install
> has **no admin UI and no HTTP API** (snap-constraints §5.1), and if it did, that
> API would be **writable by anyone on the network** (§5.2). Both are opened by the
> charm's own act of starting the daemon, so both must be closed here — not in a
> later stage.

**Deliverables**

- `src/resolved.py` — write/remove `/etc/systemd/resolved.conf.d/pihole.conf`
  (`[Resolve]\nDNS=127.0.0.1\nDNSStubListener=no\n`), then
  `systemd.service_restart("systemd-resolved")`. Idempotent: identical content
  causes no restart.
- `src/pihole.py` — `install()` with bounded `tenacity` retry on `snap.Error`
  (**not** `snap.SnapError`, whose siblings it does not cover — ADR-0005 §2.7),
  `start(enable=True)`, `ftl_status()`, `blocking_state()`, `snap_check()`,
  `workload_version()`. Collaborators injected per ADR-0003 §2.7.
- `src/pihole_state.py` — `SnapAbsent | SnapPresent`, a minimal outcome union,
  `fetch()`, `compute()`.
- `charm.py` — `_reconcile` wired to real outcomes; `_on_remove` calling
  `resolved.restore()`; `set_ports` for 53/tcp+udp and 80/tcp. (443 was added
  later, once the snap began self-signing its certificate — ADR-0006 §2.8.)
- **`snap set ftl.webserver.port="80o,[::]:80o"` before the first start.** Without
  it the webserver never binds and the API never appears (snap-constraints §5.1).
  *Superseded 2026-09-05: the snap ships a working stock port and the charm no
  longer manages this key (ADR-0006 §2.8). Kept here as the Stage 1 record.*
- **The NTP server the snap opens by default on 123/udp is closed** —
  `ntp.ipv4.active` and `ntp.ipv6.active` set false, verified in `pihole.toml`.
  Third instance of the stage's own rule: a hole opened by the charm's act of
  starting the daemon is closed here, not later.
- **An admin password is generated and applied before the daemon serves** — stored
  in a charm-owned, app-level Juju secret, retrieved by label, written only on the
  leader (ADR-0007 §4.1). There must be no window with `pwhash = ""`. There is
  **no config option** for it.
- Readiness gated on the HTTP API (`GET /api/dns/blocking`), **never**
  `snap services` — and only *after* the port fix, or the gate can never pass.
- **Mandatory ordering** in `compute`'s output sequence:
  `install → free 53 → close NTP → set password → start
  → gate on API` (`webserver.port` sat between the first two until
  ADR-0006 §2.8 removed it, 2026-09-05).
  Install precedes freeing port 53 so a store failure cannot leave the host without
  a resolver (ADR-0005 §2.9).

**Tests**

- Pure: `compute(SnapAbsent(), ...)` yields the ordered install sequence. No mocks.
- Pure: converged `SnapPresent` yields `(Noop(),)` — the literal "safe to run
  twice" proof.
- Transition: not-ready yields `Maintenance`, **not** `Active` — the "safe to never
  run" direction.
- Workload: `ensure` called **and** `start(enable=True)` called — regression test
  for `install-mode: disable`.
- Workload: resolved drop-in written on install, **deleted on remove**.
- Pure: the outcome sequence puts the NTP closure and the
  password **before** `StartFtl` (Stage 1 also asserted `webserver.port` here,
  until ADR-0006 §2.8 removed it). This is the whole stage's correctness condition
  and it is a pure assertion on a tuple — no mocks.
- Pure: an NTP server that does not match intent yields exactly
  `SetNtpServer(active=…)` plus its own readiness gate, because the configure hook
  restarts FTL on a changed value.
- Regression: `set_ports` opens exactly what the charm serves. (Stage 1 asserted
  443 was *absent*; that inverted when the snap started serving it — ADR-0006 §2.8.)
- `ctx.unit_status_history` passes through `Maintenance` rather than jumping to
  `Active`.
- pytest runs with `-W error`.

**Integration**

- Deploy → `active/idle`; `dig +short @127.0.0.1 example.com` returns an answer.
- **`juju remove-application` leaves the host with working DNS.**
- **Port 80 is bound and the HTTP API answers** on the first boot, with no manual
  intervention.
- **Nothing listens on 123/udp** after convergence (`ss -ulpn`).
- **An unauthenticated `PATCH /api/config` from another host is refused.** This is
  the §5.2 regression test and it must run from off-machine, not from localhost.
- Deploy into LXD containers — the snapd bootstrap defect cleared (ADR-0002
  §2.2.2, resolved 2026-09-23), and the suite moved to containers the same day.
- Verify real state with `juju exec --unit pihole/0 -- ...`. Use `--unit` (root,
  hook context), **not** `--machine` (runs as `ubuntu`, where `snap get` can fail
  on permissions).
- Beware the CLI rename: `juju run` in a 2.9 tutorial is `juju exec` today; `juju
  run` today is the old `juju run-action`. Both exist, so the mistake is silent.

**Acceptance**

- [x] All of the above, plus Stage 0's acceptance still holds. (CI on 3.14
      lands with `.github/` — the workflow runs `lint`, `static`, `unit` on
      the sole interpreter in the 26.04 archive.)
- [x] `charm-reviewer` clean (2026-08-25, against the tree that closes this
      stage; the NTP fact is `bool | None` — a future consumer treating it as
      plain `bool` reopens the fail-open hole).

---

## Stage 2 — Configuration and the unreachable-key problem

**Goal:** declarative config that is verified to have landed.

**Reference:** [ADR-0004](adr/0004-ftl-configuration-mechanism.md),
[ADR-0006](adr/0006-configuration-surface.md)

> **The spike is done.** [ADR-0004](adr/0004-ftl-configuration-mechanism.md) is
> **Accepted**: steady-state configuration goes through `PATCH /api/config`, which
> handles all 166 keys including the camelCase ones.
>
> **Corrected 2026-12-18:** a PATCH that changes a `FLAG_RESTART_FTL` key
> restarts FTL in place, so the PID cannot witness a restart; the charm
> tolerates the transient API outage ([ADR-0004 §5.7](adr/0004-ftl-configuration-mechanism.md)).
> `_is_snapd_safe_key` is **not** part of the design — do not write it.

**Deliverables**

- `src/pihole_config.py` — pydantic model via
  `self.load_config(PiholeConfig, errors="blocked")`. CSV in, **JSON array out**
  for `dns.upstreams` and friends. The **mapping** is serialised from a tuple
  sorted by key, so an unchanged config never produces a spurious diff; the
  **values** of an array keep the operator's order, because resolver order is a
  preference and not noise.
- An HTTP client using stdlib `urllib.request`: `POST /api/auth` with the **admin
  password** — a `cli_pw` session is answered 403 for config (snap-constraints
  §7.2.8) — then a single `PATCH /api/config` carrying the whole desired mapping,
  then `DELETE /api/auth`. It lives in `ftl_api.py` (ADR-0009).
- **Re-read `cli_pw` on every use.** It rotates on every FTL restart (verified).
- `apply_ftl_config()` with mandatory read-back against `pihole.toml` via stdlib
  `tomllib`, raising `PiholeError(key, expected, actual)` — because **an unknown key
  returns `200` and is silently ignored**.
- Map FTL's `400` `hint` into the `BlockedStatus` message verbatim; it is already
  written for a human.
- `dns.dnssec` needs no special case any more: the API applies it correctly.
- `$SNAP_DATA` resolved through `current`; never a hardcoded revision.
- ~~`extra-bindings: dns`~~ — **deferred 2026-09-05.** It was declared and never
  consumed, which is public surface that promises something the charm does not
  do. It lands with the work that needs it: `dns.interface`, the FTL key that
  makes `dns-listening-mode`'s `SINGLE` and `BIND` mean anything. See
  [BACKLOG.md](BACKLOG.md).
- `ntp-server-enabled` config option to re-enable the NTP server Stage 1
  disables; 123/udp opened only when enabled.

**Tests**

- **The lying-API test:** the fake returns `200` and the TOML read-back returns the
  old value → `PiholeError`. Highest-value test in the suite; it encodes the
  verified unknown-key behaviour.
- `dns.listeningMode` (camelCase) round-trips through the API path — the case
  `snap set` cannot express at all.
- A `400` response surfaces FTL's `hint` verbatim in the resulting `BlockedStatus`.
- `cli_pw` is re-read on every call, never cached.
- The charm never emits `pihole -a -p` or `pihole restartdns` — both are v5 syntax
  that print usage and **exit 0**.
- `compute` emits `SetFtlConfig` **only** when a value actually changed. (There is
  no `RestartFtl`: the PATCH applies live for unflagged keys and restarts FTL in
  place for flagged keys; ADR-0004 §5.7.)
- Collections sorted **at construction**, never in the assertion.

**Acceptance**

- [x] `dns.listeningMode=ALL` is observable in `pihole.toml` and FTL was **not**
      restarted (PID unchanged). — `test_a_camelcase_key_lands_without_restarting_ftl`,
      green on LXD 2026-09-05. The PID comes from systemd's `MainPID`, so it
      changes if and only if the service restarted.
      > **Corrected 2026-12-18:** the test was renamed
      > `test_a_camelcase_key_lands` and asserts the value and DNS answer; the
      > PID is not a restart witness because `dns.listeningMode` carries
      > `FLAG_RESTART_FTL` and restarts FTL in place.
- [x] `juju config pihole upstream-dns=...` is observable in `pihole.toml` **and**
      in a `dig` result. — `test_upstream_dns_reaches_both_the_toml_and_resolution`.
      The TOML is read with `tomllib` on the unit, not grepped: FTL writes arrays
      across lines, and an anchored `grep` returns `upstreams = [` and nothing
      else.
- [x] Setting the same config twice does not restart FTL (check the PID). —
      `test_a_converged_machine_applies_nothing_and_restarts_nothing`. The PID
      alone cannot earn this box: a PATCH never restarts FTL, so the PID is stable
      whether the charm re-applied or not. The test counts the charm's own
      `Applied FTL config` log lines across extra reconciles driven by a 10s
      `update-status-hook-interval`, which observes `(Noop(),)` directly. It also
      asserts the `applying Noop().` count *rose*, so a hook interval that never
      took effect fails the test instead of passing it.
      > **Corrected 2026-12-18:** a PATCH may restart FTL in place, so the
      > witnesses are an unchanged `cli_pw` and no new `Restarting FTL:` line;
      > the PID alone cannot witness that an in-place restart did not happen.
- [x] Beyond the stage's own list, ADR-0010 gained its first end-to-end evidence:
      `test_the_installed_revision_is_the_one_pinned_for_this_architecture` reads
      `dpkg --print-architecture` and compares the installed revision to
      `SNAP_REVISIONS[arch]` **by equality** — accepting either number would pass
      an amd64 unit running the arm64 build — and
      `test_the_snap_is_held_against_auto_refresh` proves the hold.
- [x] `charm-reviewer` clean (2026-09-07, fourth pass over the tree that closes
      this stage). Two earlier passes found the acceptance evidence itself to be
      the weak part — a revision test that accepted any pinned number and a
      converged-machine test that could not fail — which is why three of the boxes
      above describe what their test *cannot* be fooled by. Four items are carried
      as `docs/BACKLOG.md` **Accepted debt**, each with a trigger; the API-origin
      port and Stage 1's historical webserver-port note are deferred on the record.

---

## Stage 3 — Plugs, diagnostics, and actions

**Goal:** the charm knows when it is unhealthy, and the operator has escape
hatches.

**Reference:** [ADR-0005](adr/0005-status-semantics-and-failure-handling.md),
[ADR-0006 §2.7](adr/0006-configuration-surface.md),
[snap-constraints §3, §7.3](snap-constraints.md)

**Deliverables**

- `connect_plugs()` — idempotent, safe every reconcile. `system-observe`,
  `hardware-observe`, `mount-observe` unconditionally today
  (`time-control`/`process-control` were dropped 2026-12-02, when the charm
  stopped using what they buy — ADR-0006 §2.3, amended);
  `network-control`/`firewall-control` join with DHCP (Stage 7). **Read `snap connections` back** — the snap's own docs
  warn that store auto-connection and `--dangerous` installs produce
  different states.
- `snap_check()` mapping exit codes into status: `0` OK, `1` config error
  (plug disconnected or unauthenticated web API — the plug trigger is
  unreachable for this charm), `2` runtime/port error → `Blocked` **naming
  the remedy**. Called from `collect_unit_status`, which must not mutate.
- Actions, each with `additionalProperties` set **explicitly**: `snap-check`,
  `update-gravity` (`force`), `free-port-53`. (`get-admin-password` and
  `rotate-admin-password` ship in Stage 1 with the password itself.)
- `WriteGravityTimer` — the host drop-in at
  `/etc/systemd/system/snap.pihole-by-rajannpatel.gravity-sync.timer.d/override.conf`
  then `daemon_reload()`. `OnCalendar=` must be **cleared before being set**.

**Tests**

- Actions go through `ctx.run(ctx.on.action("update-gravity", params={...}),
  state)`. **`ctx.run_action` does not exist** — it was removed and raises
  `AttributeError`. Action names use **dashes**.
- `event.fail(...)` surfaces as `testing.ActionFailed`; assert on
  `exc_info.value.message`.
- Exit code 2 → `Blocked` whose message names a runnable action.

**Acceptance**

- [x] An integration test pins the `snap-check` exit codes. —
      `test_snap_check_exit_0_on_a_converged_unit` and
      `test_snap_check_exit_2_on_a_port_conflict`. The nuance the verification
      surfaced: exit 1's **plug trigger** is effectively unreachable
      (`network-bind` auto-connects on install), but its **password trigger**
      — a network-reachable web API with no password — is a real drift state
      the charm models (`PasswordUnset`) and reports with its own Blocked
      message; snap-check's version is a second line of defence, not the
      primary. The suite pins 0 and 2 and documents this instead of faking 1.
      Exit 2 is pinned in its real shape: snap-check **skips port checks
      while FTL is active** ("Port conflict checks skipped"), so the test
      stops the daemon and holds the port — the crash-loop scenario the code
      exists for.
- [x] `FTL.log` free of capability warnings, `dmesg` free of the denials
      plugs cause. — `test_ftl_log_is_free_of_capability_warnings` and
      `test_no_capability_denials_for_pihole_snap`. The box's original "dmesg
      free of AppArmor DENIED" premise was too broad: strict confinement emits
      noise no plug removes — curl probing `/etc/ldap/ldap.conf` during gravity
      downloads, and snap-check itself denied `dmesg` by its own sandbox — both
      observed on a converged, fully-plugged unit. The assertion is scoped to
      what connecting the plugs actually clears: `operation="capable"`
      denials and `/proc/*/comm` opens. *Both tests replaced 2026-12-02:
      they observed FTL and AppArmor rather than the charm, and the `dmesg`
      one passed vacuously in containers. The successor asserts the charm's
      fixed intent in `pihole.toml` (ADR-0006 §2.3).*
- [x] The gravity timer drop-in is written, loaded, and removed cleanly.
- [x] `charm-reviewer` clean (2026-09-21, fifth pass over the slice that
      closes this stage). Five passes, each finding what the previous one's
      fixes left: a tautological read-back on the remedy path, a status
      handler that ran the diagnostic before knowing the workload existed, a
      "restart" that was a no-op, an invented `systemctl show` format, a
      vacuous plug assertion, a diagnostic banner that suppressed the
      charm's own message, facts that broke the never-raise contract — all
      fixed in this commit, and the fifth pass pre-cleared the closure once
      its one blocker (a docstring asserting the negation of the
      facts-totality contract) landed. Deferred with triggers: the
      version-report memo and `RefreshSnap` (the operator is thinking);
      Loki rules + end-to-end and Pi-hole-specific metrics (ADR-0008). —
      `test_gravity_schedule_drop_in_lands_and_reads_back` and
      `test_gravity_schedule_unset_removes_drop_in`. The load signal is
      `systemctl show -p DropInPaths --value` containing the drop-in path —
      not `TimersCalendar`, whose real output is a brace-delineated,
      normalised, time-varying format that can never match the operator's raw
      expression. The tests wait on `settled` (workload active AND agent idle),
      because `all_active` alone can pass before config-changed finishes.

---

## Stage 4 — (folded into Stage 1)

The password is a security control, not a convenience, so it ships in Stage 1:
generated on install, stored in a charm-owned secret, with `get-admin-password` and
`rotate-admin-password` actions. See
[ADR-0007](adr/0007-admin-password-handling.md).

Operator-supplied passwords are deliberately **not** offered; the rationale and the
trigger to revisit are in ADR-0007 §5 and [BACKLOG.md](BACKLOG.md).

---

## Stage 5 — COS: logs, dashboards, Loki alerts

**Goal:** observability that works on day one.

**Reference:** [ADR-0008](adr/0008-cos-integration.md)

> **Precondition — cleared, with a caveat.** `opentelemetry-collector` publishes
> `ubuntu@26.04` in track `0.130`, but the channel's recommended pointer for amd64
> serves the 22.04 build, so a bare `juju deploy` fails base compatibility. Deploy
> with `--channel=0.130/stable --revision=<per-arch>` — the full record is in the
> [ADR-0002](adr/0002-tech-stack-and-repo-architecture.md)'s header `Amended:` lines.
> Never `--force-base`.

**Deliverables**

- `provides: cos-agent` with `limit: 1`, `optional: true`.
- `charm-libs: [{lib: grafana_agent.cos_agent, version: "0"}]` +
  `charmcraft fetch-libs`. Vendored, never edited, never linted. Transitive
  `PYDEPS` added to `pyproject.toml` by hand.
- `COSAgentProvider(self, ...)` in `__init__`, with
  `log_slots=["pihole-by-rajannpatel:logs"]` — the snap's read-only `logs`
  content slot (upstream PR #18, in the pinned revisions). `upgrade_charm` is a
  refresh event: an upgrade that changes what we publish must republish.
- Default rule directories, **no path arguments**:
  `src/loki_alert_rules/`, `src/grafana_dashboards/`,
  `src/prometheus_alert_rules/` (empty for now).
- Loki alerts: **deferred** — the selector rules and the observed label shapes
  that decide them live in [ADR-0008 §2.1](adr/0008-cos-integration.md); this
  line deliberately does not restate them. When they land: FTL crash-loop and
  gravity-failure signals authored against real lines, descriptions written for
  a human at 3am.

**Acceptance**

- [x] `juju integrate pihole:cos-agent otelcol:cos-agent` — **both endpoints
      named**. — `test_cos_agent_integrates_and_publishes`. The subordinate needs a
      revision pin (`--channel=0.130/stable --revision=491` amd64, 486 arm64): the
      channel's amd64 pointer serves the 22.04 build, so a bare deploy fails base
      compatibility (ADR-0008 §3). The assertion is the `config` databag read from
      **otelcol/0's** view — `juju show-unit pihole/0` does not display the unit's
      own databag, a fact that cost a live model to learn.
- [x] The machine-side log chain, verified end to end. — Reworded from "log
      lines appear in Loki": no machine Loki charm exists (COS's Loki runs on
      Kubernetes), so that hop is unprovable in this harness and lives in BACKLOG
      with its trigger. What this suite proves: the databag publishes
      `log_slots` (`test_cos_agent_databag_publication`, unit), and on LXD
      `test_log_paths_exist` asserts the files on disk **and** the slot
      connected (`snap connections`:
      `opentelemetry-collector:logs ↔ pihole-by-rajannpatel:logs`). Verified
      live on the operator's model, beyond the suite (2026-09-18): the
      subordinate's filelog receiver carries our topology labels, and the
      files are readable inside its snap namespace.
- [x] `charm-reviewer` clean (2026-09-19, fourth pass over the slice that
      closes this stage). Four passes, each finding what the previous one's
      fixes left: a vacuous `snap services` assertion and doc inversions; a
      stale ADR-0008 §1.2 and a teardown race in the slot assertion; a false
      "open box" claim; a duplicated clause — all fixed in this commit, and
      the fourth pass cleared the closure. Deferred with triggers: the Loki
      rules and end-to-end observation (BACKLOG), Pi-hole-specific metrics
      (ADR-0008 §2.2).
- [x] The charm still reaches `ActiveStatus` with the relation **removed**. —
      `test_charm_stays_active_with_relation_removed`; the subordinate's own
      `blocked` without COS backends is expected and is not the charm's status.
- [x] An assertion that the log paths exist. — `test_log_paths_exist`: the log
      files under `$SNAP_COMMON/var/log/pihole/` on a live unit (the observed
      set is recorded in ADR-0008 §1.2). The "hardcoded" premise is gone — the
      rules were deferred (ADR-0008 §2.1), so the paths live in the ADR and in
      the upstream slot request, not in the charm.

---

## Stage 6 — Metrics

**Goal:** Pi-hole-specific metrics on COS, via the `pihole-exporter` snap.

**Reference:** [ADR-0008 §2.2](adr/0008-cos-integration.md) — amended in its
header on 2026-12-03 to choose the community exporter. The expired premises,
the deciding fact, and the accepted costs are recorded there, not here.

**Deliverables**

- The `pihole-exporter` snap, managed like the Pi-hole snap: its revision is
  charm policy ([ADR-0010](adr/0010-snap-revision-is-charm-policy.md) applies
  to every snap the charm owns), and its presence converges from the
  `cos-agent` relation — related → present, removed → absent — in
  `_reconcile`, idempotent both ways. Relation events are deferrable; no
  dedicated handler (non-negotiable 1).
- Daemon configuration, env-only: upstream has no `snap set` surface, so the
  daemon reads a systemd drop-in under
  `/etc/systemd/system/snap.pihole-exporter.daemon.service.d/`, mode 0600,
  carrying `PIHOLE_HOSTNAME=127.0.0.1`, the port the charm's own API client
  uses (80 today), `PIHOLE_PROTOCOL` matching that client's scheme (http
  today; Stage 8 TLS will revisit this), and `PIHOLE_PASSWORD`. The drop-in is rewritten on password rotation and
  removed on uninstall. (`PIHOLE_PASSWORD_FILE` pointing under the
  exporter's `$SNAP_DATA` may harden this — **NOT VERIFIED** under strict
  confinement.)
- The scrape target, published not configured:
  `metrics_endpoints=[{"path": "/metrics", "port": 9617}]` on
  `COSAgentProvider` (supported in the vendored lib); the subordinate builds
  the scrape job from the databag. **Never** point `metrics_endpoints` at the
  FTL API — Prometheus cannot parse JSON and would silently collect nothing.
- Verify-first, before enabling the daemon on any real deployment: the **bind
  address** — upstream's default `0.0.0.0:9617` serves top queries and
  sources, browsing metadata, to the network; find the env form of
  `-bind_addr` and bind loopback, or record the accepted exposure
  explicitly.
- The **dashboard** — landed 2026-12-04 as
  `src/grafana_dashboards/pihole-exporter.json`, migrated from the issue's
  upstream 10176. The first desk check ran against the README's metric
  table and **wrongly** flagged one query (`pihole_dns_queries_all_types`)
  as dead; re-checked against the exporter source
  (`internal/metrics/metrics.go`, v1.4.0) every 10176 query targets a
  metric the exporter still emits — the panel was restored (2026-12-04;
  the README table is stale, the source is the authority). The upstream
  panel types were Grafana-6-era Angular (`singlestat`, `graph`,
  `table-old`, the pie plugin) that modern Grafana does not render — all
  migrated to the modern built-ins (`stat`, `timeseries`, `piechart`,
  `table`). The source also confirms every metric carries a `hostname`
  label, so the 10176 `node` variable and its `hostname=~"$node"`
  filters are correct as upstream wrote them. **Two more live lessons
  (2026-12-04):** first, `__inputs`/`${DS_PROMETHEUS}` does not survive
  programmatic (cos-agent) import — Grafana's import *dialog* is what
  processes `__inputs`; second, the grafana-side `grafana_dashboard`
  consumer **rewrites panel datasources** to its own injected
  `${prometheusds}`/`${lokids}` variables and deletes the source
  variable, but never touches template-variable datasources — so a
  dashboard whose query variable points at anything but
  `${prometheusds}` arrives with that variable unresolved (red-!,
  empty dropdown). The dashboard now uses `${prometheusds}` directly
  everywhere — the name the COS pipeline itself injects — which is the
  convention the grafana_dashboard library's own docstring documents.
  What this desk pass cannot prove — panels rendering against a live
  Grafana fed by a live exporter — is the unticked acceptance box below.
- Read-backs, never exit codes (non-negotiable 6): after install, a real
  `GET /metrics` on the loopback; after uninstall, the snap's and the
  drop-in's absence, read back.

**Acceptance**

- [ ] Relating `cos-agent` installs and enables the exporter; the scrape job
      targets `:9617` in the databag — read from **otelcol/0's** view, the
      Stage 5 lesson that `juju show-unit pihole/0` does not display the
      unit's own databag.
- [ ] Pi-hole metrics visible end to end on the operator's model, through the
      subordinate into COS.
- [ ] Removing the relation uninstalls the snap and the drop-in; the charm
      stays `ActiveStatus` with zero relations.
- [ ] Password rotation rewrites the drop-in; the exporter recovers with the
      new password (rejected SID → re-auth, upstream's own retry).
- [ ] Every dashboard panel verified against the metrics the exporter
      actually emits. — Desk pass 2026-12-04 against the exporter's
      documented v1.4.0 metric table (see the dashboard deliverable
      above); the live render check against a real Grafana is what
      this box waits for.
- [ ] `charm-reviewer` clean over the slice; any ADR the stage settles moves
      Proposed → Accepted with the evidence recorded in it.

---

## Stage 7 — DHCP, conditional on verification

**Goal:** DHCP server mode, only if it demonstrably works.

**Reference:** [ADR-0006 §2.9](adr/0006-configuration-surface.md),
[snap-constraints §4.4, §9](snap-constraints.md)

### 7.a Verify first

1. **DONE 2026-09-22** — DHCP works end-to-end under strict confinement. On a
   scratch LXD container with port 67 free, `network-control` +
   `firewall-control` connected, `dns.listeningMode=ALL`, and a pool matching
   the interface's subnet, FTL bound `0.0.0.0:67` with no AppArmor denial and
   no crash-loop, and a client on a dedicated LXD bridge (dnsmasq disabled)
   received a lease from FTL. The earlier `EADDRINUSE` was LXD's host dnsmasq
   on `lxdbr0:67` — a port conflict, not confinement. Full record:
   [snap-constraints §4.4](snap-constraints.md).
2. **DONE 2026-09-22** — the **flat** scheme lands: `ftl.dhcp.start/end/router/
   netmask` → `[dhcp]` in `pihole.toml`. The nested scheme
   (`ftl.dhcp.ipv4.range.*`) is **rejected** by the configure hook (exit 1,
   transaction rolled back). The wiki's two sets are not both right; the snap
   decides: flat.

Two design consequences for 7.b, from the same spike:

- The serving interface must have an address in the pool's subnet, or FTL logs
  `no address range available` and clients fall back to link-local.
- `snap set` cannot move the pool in place (invalid intermediate ranges abort
  the transaction), but **one `PATCH /api/config` applies the pool atomically**
  — and the charm applies config through the API (ADR-0004), so 7.b needs no
  disable/enable dance. The mandatory order still applies to the first enable.

### 7.b Implementation

- `dhcp-enabled`, `dhcp-range-start`, `dhcp-range-end`, `dhcp-router`,
  `dhcp-netmask`, with cross-field pydantic validation → `Blocked`, never a crash
  loop.
- **Mandatory ordering in `compute`'s sequence:** one atomic pool PATCH
  (`dhcp.start/end/router/netmask`) → `dhcp.active` **last**.
- `network-control` + `firewall-control` connected when enabled; retained after
  disable by decision — a connected plug is passive, and re-enabling reconnects
  via drift (ADR-0006 §2.9).
- 67/udp opened only when enabled; DHCPv6 is never enabled.
- README warning: two DHCP servers on one broadcast domain assign conflicting
  addresses.

**Acceptance**

- [x] Ordering asserted on the **pure `compute` output** — no mocks, which is
      precisely why the ordering lives in data.
- [x] Integration tests gated behind a pytest marker: on LXD port 67 is normally
      taken and an ungated test will crash-loop the daemon.
- [x] The servable DHCP test passes on LXD. —
      `test_dhcp_enabled_servable_reaches_active` (2026-09-23): with a pool in
      the unit's subnet, the charm converges to `Active` and `ss -lunp` names
      `pihole-FTL` on `0.0.0.0:67` — the owner, not the port, is the evidence.
      Answers F6. The enable is verified by a bounded bind wait
      (`WaitForDhcpBind`, ADR-0006 §2.9), so the test also exercises the wait
      live.
- [x] `charm-reviewer` clean (2026-09-22, fifth pass over the slice that
      closes this stage). Five passes, each finding what the previous one's
      fixes left: a Blocked reason that named a dead-end remedy, gates that
      fired on a snap that was never installed, a status handler that could
      Block on a gate that self-clears, a truth table with two missing rows —
      all fixed in this commit, and the fifth pass cleared the closure. The
      bounded bind wait (SF2) landed after the fifth pass and was reviewed as
      part of it; the user chose the wait over accepting the transient-Blocked
      window as debt.

---

## Stage 8 — TLS certificates for the admin UI

**Goal:** a certificate a browser accepts, from whichever CA the operator
integrates — and the snap's self-signed baseline when they integrate none.

**Reference:** [ADR-0011](adr/0011-tls-certificates-for-the-admin-ui.md),
[snap-constraints §5.3](snap-constraints.md),
[ADR-0006 §2.8](adr/0006-configuration-surface.md)

**Deliverables**

- `requires: certificates` — `interface: tls-certificates`, `limit: 1`,
  `optional: true` (ADR-0011 §4.1). The charm's first `requires` endpoint.
- `charmlibs-interfaces-tls-certificates` in `pyproject.toml` — PyPI, not
  `charm-libs`; the Charmhub v4 library is deprecated in its favour
  (ADR-0011 §4.2). Regenerate `uv.lock`.
- Requirer instantiated in `__init__` (`Mode.UNIT`), CSR identity = the unit's
  IP as SAN plus `pi.hole`, **zero config options** (ADR-0011 §4.3). The
  `certificates` relation events and `certificate_available` observed into
  `_reconcile` — all deferrable, no dedicated handlers.
- `TLSOff | TLSPending | TLSReady` nested ADT on the intent;
  `webserver.tls.cert` rides the existing config drift machinery;
  `WriteTLSCertificate` / `RemoveTLSCertificate` / `VerifyServedTLS` outcomes;
  **file before PATCH**; explicit `RestartFTL` on content-only drift
  (ADR-0011 §4.4).
- Charm-owned `$SNAP_DATA/etc/pihole/tls-charm.pem`, mode `0600` — never the
  launcher's `tls.pem` (ADR-0011 §4.4).
- Revert on relation removal: PATCH back to the default path, delete the file,
  FTL self-signs again — the unit stays `Active`.

**Tests**

- Pure: the TLS intent truth table — no relation / relation without a cert /
  path drift / content-only drift / converged / revert — as assertions on
  `compute` output. No mocks.
- Pure: `WriteTlsCertificate` precedes the config PATCH in the outcome
  sequence, and content-only drift emits `RestartFtl` — the no-hot-reload
  consequence (snap-constraints §5.3) encoded in data.
- Workload: the PEM lands `0600` with leaf+chain+key order and is read back;
  `VerifyServedTls` compares the served serial and raises on mismatch — the
  rule-6 gate.
- Charm: a `certificates` relation backed by a real mini-CA fixture (the
  requirer generates a real key and CSR; the fixture signs it) — status
  transitions, and idempotence: a second reconcile writes nothing.
- Charm: `TLSPending` → `Maintenance`, or `Blocked` naming the provider when
  the provider reports a request error (ADR-0011 §4.4, amended 2026-11-27);
  relation removed → revert outcomes and `Active`.
- Integration: deploy `self-signed-certificates-operator`, integrate, and
  assert the **served** certificate on 443 — serial via `openssl s_client`,
  not the file, not an exit code — matches the relation's. Then remove the
  relation and assert the served certificate is FTL's own again, unit `Active`.

**Acceptance**

- [ ] `tox -e lint,static,unit` green; `tox -e flaplint` shows no new
      high-confidence findings.
- [ ] The charm still reaches `ActiveStatus` with **zero relations**.
- [ ] The integration pair above green on LXD.
- [ ] `charm-reviewer` clean.

---

## Stage 9 — Local DNS domain

**Goal:** let the operator declare the local DNS suffix the charm owns, and stop
touching `dns.domain.name` when they do not.

**Reference:** [ADR-0006 §2.12](adr/0006-configuration-surface.md),
[snap-constraints §7.2.3](snap-constraints.md)

**Deliverables**

- `local-domain` string config option in `charmcraft.yaml` (default `""`), with
  pydantic normalisation and validation in `src/pihole_config.py`: empty means
  unmanaged, a non-empty value is a DNS domain normalised to lowercase (one
  trailing dot stripped, 1–253 characters, labels 1–63 characters), anything
  else blocks the unit via `load_config(errors="blocked")`.
- `LOCAL_DOMAIN_KEY` (`dns.domain.name`), the `local_domain` fact, intent field,
  and drift entry in `src/pihole_state.py`; `Pihole.local_domain()` reads the key
  from `pihole.toml` in `src/pihole.py`. Reconciles through the existing
  `SetFTLConfig` path — no new outcome (ADR-0006 §2.12).
- Unmanaged non-default local-domain status: `FTL_DEFAULT_LOCAL_DOMAIN` and a
  pure message helper in `src/pihole_state.py`; `status_plan` decorates a plain
  `Active` with a message that depends on the observed value while `Blocked`
  and `Maintenance` keep precedence: for a non-default domain the message names
  the domain and both remedies; for a disabled (empty) domain it says the
  option cannot disable a domain (ADR-0005 §2.3, ADR-0006 §2.12).
  The option descriptions in `charmcraft.yaml` and `src/pihole_config.py` say
  that clearing leaves the value and `local-domain=lan` restores FTL's default.
- `local-dns-records` string config option (default `""`), parsed and validated
  in `src/pihole_config.py` (one `<IP> <HOSTNAME>` per non-blank line; empty
  unmanaged; `[]` managed empty; short names expand with `local-domain`;
  exact-entry duplicate check) and `DNS_HOSTS_KEY`/`dns_hosts` fact, intent
  field, and drift entry in `src/pihole_state.py`; `Pihole.dns_hosts()` reads
  `pihole.toml`. Applied through `SetFTLConfig`; its unmanaged status note
  composes with the local-domain note (ADR-0006 §2.13, ADR-0005 §2.3).
- `conditional-forwarding` string config option (default `""`), parsed and
  validated in `src/pihole_config.py` (one `<CIDR>,<SERVER>,<DOMAIN>` per
  non-blank line; empty unmanaged; `[]` managed empty; canonical CIDR and
  server; optional port; lowercase domain; single-label domain allowed;
  duplicate network rejected naming both lines) and `REV_SERVERS_KEY`/
  `rev_servers` fact, intent field, and drift entry in `src/pihole_state.py`;
  `Pihole.rev_servers()` reads `pihole.toml`. Entries are applied as
  `true,<CIDR>,<SERVER>,<DOMAIN>` through `SetFTLConfig`; its unmanaged status
  note composes with the domain and records notes (ADR-0006 §2.14, ADR-0005
  §2.3). Changing the option restarts FTL in place; the client tolerates the
  transient outage (ADR-0004 §5.7).
- `dhcp-reservations` string config option (default `""`), parsed and validated
  in `src/pihole_config.py` (one `<MAC>,<IP>[,<HOSTNAME>]` per non-blank line;
  empty unmanaged; `[]` managed empty; six-octet colon/hyphen MAC canonicalised
  to lowercase colons; IPv4 with unspecified, multicast, loopback and limited
  broadcast rejected; when DHCP is enabled, reservations outside the pool's
  subnet rejected naming the remedy; optional ASCII lowercase single-label
  hostname with dots and dnsmasq lease-time/control forms rejected and no
  stored expansion; duplicate MAC, IP and lowercased hostname rejected naming
  both lines; written order preserved) and `DHCP_HOSTS_KEY`/`dhcp_hosts` fact,
  intent field, and drift entry in `src/pihole_state.py`;
  `Pihole.dhcp_hosts()` reads `pihole.toml`. Applied as the whole `dhcp.hosts`
  list through `SetFTLConfig` even while DHCP is disabled; reservations take
  effect only when DHCP is enabled, and its unmanaged status note composes with
  the domain, records, and forwarding notes (ADR-0006 §2.15, ADR-0005 §2.3).
  The key rides the existing `_drifted_config` PATCH, preserving the
  pool-before-active DHCP order; changing it restarts FTL in place
  (snap-constraints §7.2.11).
- `local-cnames` string config option (default `""`), parsed and validated in
  `src/pihole_config.py` (one `<ALIAS>,<TARGET>[,<TTL>]` per non-blank line;
  empty unmanaged; `[]` managed empty; non-ASCII names rejected, lowercased,
  one trailing dot stripped, same label rule as `local-domain`; optional ASCII
  digit TTL from 1 to 2147483647 normalised without leading zeros; repeated
  alias and alias-loop chains rejected naming lines; an alias equal to a full
  `local-dns-records` hostname rejected, and an alias equal to a
  `dhcp-reservations` hostname compared bare and under `local-domain` when
  set or `lan` when not, both after lowercasing, with unmanaged DHCP client
  names not checked; written order preserved)
  and `CNAME_RECORDS_KEY`/`cname_records` fact, intent field, and drift entry
  in `src/pihole_state.py`; `Pihole.cname_records()` reads `pihole.toml`.
  Applied through `SetFTLConfig`; its unmanaged status note composes with the
  domain, records, forwarding, and reservations notes (ADR-0006 §2.16,
  ADR-0005 §2.3). Changing it restarts FTL in place (snap-constraints
  §7.2.12).

**Tests**

- Pure: `tests/unit/test_pihole_config.py` accepts valid names (mixed case is
  normalised to lowercase) and rejects whitespace, empty labels,
  leading/trailing hyphens, over-long labels and names, underscores, URLs,
  single-label absolute hostnames, and non-ASCII (including the Kelvin sign),
  naming `local-domain` or `local-dns-records`.
- Pure: `tests/unit/test_pihole_state.py` asserts a set intent with drifted
  state emits `SetFTLConfig` for `dns.domain.name`, a matching state is
  converged, unmanaged intent never emits the key, and `fetch` populates the
  fact.
- Workload: `tests/unit/test_pihole.py` asserts `local_domain()` reads the key
  from `pihole.toml`, returns `None` when the key is absent from a readable
  file, and returns `None` when `pihole.toml` itself is missing.
- Charm: `tests/unit/test_charm.py` asserts `local-domain=home.arpa` flows to
  `apply_ftl_config`, an invalid value leaves the unit `BlockedStatus` naming
  the option, and an unset option never sends the key to the workload.
- Status note: `tests/unit/test_pihole_state.py` and
  `tests/unit/test_charm.py` prove the message appears only for an unmanaged
  non-default or disabled domain (the disabled wording at state level), yields
  to the DHCP and TLS `Blocked` and `Maintenance` statuses, and keeps
  snap-check running; `tests/integration/test_local_domain.py` proves clearing
  the option reports the message, keeps the value, and `local-domain=lan`
  restores the default with no `CHANGED` annotation.
- Local DNS records: `tests/unit/test_pihole_config.py`,
  `tests/unit/test_pihole_state.py`, `tests/unit/test_pihole.py`,
  `tests/unit/test_charm.py`, and `tests/integration/test_local_dns_records.py`
  cover parsing and validation, drift, fetch, status notes and composition,
  workload read-back, and DNS-level resolution.
- Conditional forwarding: `tests/unit/test_pihole_config.py`,
  `tests/unit/test_pihole_state.py`, `tests/unit/test_pihole.py`,
  `tests/unit/test_charm.py`, and `tests/integration/test_conditional_forwarding.py`
  cover parsing and validation, drift, fetch, status notes and composition,
  workload read-back, and DNS-level behavior. The two-Pi-hole scenario with a
  real DHCP client is not automated; `test_conditional_forwarding.py` proves the
  mechanism on one unit — a public name resolves while the general upstream is
  dead, reverse lookups answer, `[]` clears, and the change restarts FTL in
  place.
- DHCP reservations: `tests/unit/test_pihole_config.py`,
  `tests/unit/test_pihole_state.py`, `tests/unit/test_pihole.py`,
  `tests/unit/test_charm.py`, and `tests/integration/test_dhcp_reservations.py`
  cover parsing and validation (including dnsmasq lease-time/control hostname
  forms, rejected IPv4 addresses, repeated hostnames in either case, and the
  DHCP-enabled pool-subnet check), drift, fetch, status note composition,
  workload read-back, and apply. The DHCP-client scenario — a device without a
  DHCP hostname receiving the reserved name under the local domain — is not
  automated: it needs a shared bridge with port 67 free and a real DHCP client.
  The integration module keeps DHCP disabled and proves FTL accepts and stores
  reservations, `[]` clears, changes restart FTL in place, invalid values block
  preserving the previous list, an out-of-subnet reservation with DHCP enabled
  blocks before anything is applied, unmanaged reservations stay untouched with
  the note, and a converged reconcile applies nothing.
- Local CNAMEs: `tests/unit/test_pihole_config.py`,
  `tests/unit/test_pihole_state.py`, `tests/unit/test_pihole.py`,
  `tests/unit/test_charm.py`, and `tests/integration/test_local_cnames.py`
  cover parsing and validation including TTL, duplicates, loops, and shadowing
  managed record or reservation names, drift, fetch, status note composition,
  workload read-back, and DNS-level resolution including the served CNAME TTL.

**Acceptance**

- [x] `tox -e lint,static,unit` green; `tox -e flaplint` shows no new
      high-confidence findings.
- [x] `tests/unit/test_pihole_config.py` and `tests/unit/test_pihole_state.py`
      prove the validation matrix, drift, convergence when equal, and the
      unmanaged no-emission path.
- [x] `tests/unit/test_pihole.py` proves `local_domain()` reads `pihole.toml`
      and returns `None` both when the key is absent and when the file is
      missing; `tests/unit/test_charm.py` proves the option maps into intent,
      an invalid value blocks naming `local-domain`, and an unset option sends
      no key.
- [x] Integration — `test_local_domain.py` green on an LXD model on
      2026-12-16, reading `dns.domain.name` back from `pihole.toml` and proving
      the in-place restart through systemd `MainPID`, `FTL.log`, and `cli_pw`.
      > **Corrected 2026-12-18:** `MainPID` is only a service-level guard
      > (in-place restarts keep it); `FTL.log` and `cli_pw` are the restart
      > witnesses.
      The default suite was not green in a single run: the first run was green
      for `test_actions_and_diagnostics`, `test_config`, `test_cos_agent`, and
      the unmarked `test_dhcp` test (`-m "not dhcp"` excludes the DHCP-marked
      one), then stopped at a `test_lifecycle` `exec --machine 1` timeout on a
      newly added machine. `test_lifecycle` and `test_tls` each needed a rerun
      after a first-run stall on a new machine; both then passed on rerun.
- [x] `tests/unit/test_pihole_state.py` proves the unmanaged non-default note,
      plain `Active` for the default and unknown domains, no note for managed
      intent, and `Blocked`/`Maintenance` precedence; `tests/unit/test_charm.py`
      proves the collected `ops.ActiveStatus` carries the message and
      snap-check `Blocked` still wins.
- [x] Integration — `test_clearing_managed_domain_reports_it_and_lan_restores_default`
      in `tests/integration/test_local_domain.py` green on an LXD model on
      2026-12-17.
- [x] `tests/unit/test_pihole_config.py`, `tests/unit/test_pihole_state.py`,
      `tests/unit/test_pihole.py`, and `tests/unit/test_charm.py` prove the
      local-dns-records parsing and validation matrix, drift, fetch, status
      note composition, workload read-back, and charm mapping/blocking.
- [x] Integration — `test_local_dns_records.py` green on an LXD model on
      2026-12-17, including DNS-level `dig` resolution and no-restart evidence.
- [x] Local-domain and local-dns-records case-folding and interaction:
      `tests/unit/test_pihole_config.py`, `tests/unit/test_pihole_state.py`,
      and `tests/unit/test_charm.py` prove lowercase normalisation, non-ASCII
      rejection, single-label absolute rejection, re-expansion in one PATCH,
      and cleared-domain blocking naming both options.
- [x] Transient API outage tolerance: `tests/unit/test_ftl_api.py` and
      `tests/unit/test_pihole_state.py` prove bounded write retry, settled
      readiness read only when FTL is active, no retry of a 400, and the healthy
      path never sleeping; `tests/unit/test_pihole_state.py` proves the
      snap-check rule in `status_plan`, and `tests/unit/test_charm.py` proves
      the config-write fact reaches it.
- [x] Integration — the targeted run for `local_domain`, `local_dns_records`,
      `config`, and `actions_and_diagnostics` was green on an LXD model on
      2026-12-18 before the status-core follow-up.
- [x] Integration — the default `tox -e integration` suite was green in a
      single run on the current tree on 2026-12-18; no module stalled, so no
      retry was needed.
- [x] `tests/unit/test_pihole_config.py`, `tests/unit/test_pihole_state.py`,
      `tests/unit/test_pihole.py`, and `tests/unit/test_charm.py` prove the
      conditional-forwarding validation matrix, drift, fetch, status note
      composition, workload read-back, and charm mapping/blocking.
- [x] Integration — `test_conditional_forwarding.py` green in the targeted run
      alongside `local_domain`, `local_dns_records`, and `config` on an LXD
      model on 2026-12-19, proving forwarding with a dead general upstream,
      reverse lookups, restart on change, untouched default with note, `[]`
      clearing, invalid blocking, and converged no-op. The two-unit
      DHCP-client scenario remains deferred; this test covers the mechanism on
      one unit.
- [x] Integration — the default `tox -e integration` suite was green in a
      single run on the final tree (`169e0ca` plus the closure follow-up edits)
      on 2026-12-19; no module stalled, so no retry was needed.
- [x] `charm-reviewer` clean for conditional-forwarding — the final audit found
      nothing blocking; its one remaining item, a missing test comment, was
      added afterwards without touching any code under test.
- [x] `charm-reviewer` clean for the 2026-12-18 follow-up — the closure audit
      found nothing blocking; its last item, two corrections to ADR-0004 §5.7,
      was applied afterwards.
- [x] `charm-reviewer` clean for the local-dns-records follow-up — reopened
      2026-12-18 after an independent review, closed the same day by the
      follow-up above.
- [x] `charm-reviewer` clean — closure audit found nothing blocking.
- [x] `charm-reviewer` clean for the unmanaged local-domain status follow-up —
      closure audit found nothing blocking.
- [x] `tests/unit/test_pihole_config.py`, `tests/unit/test_pihole_state.py`,
      `tests/unit/test_pihole.py`, and `tests/unit/test_charm.py` prove the
      dhcp-reservations validation matrix (including dnsmasq lease-time/control
      hostname forms, unusable IPv4 addresses, and repeated hostnames in either
      case), drift, fetch, status note composition, workload read-back, and
      charm mapping/blocking (2026-12-20, working tree at `115f6f6` plus this
      uncommitted shared-hostname-rejection change).
- [x] Integration — `test_dhcp_reservations.py` green in the targeted
      `-k dhcp_reservations` run on an LXD model on 2026-12-20 (working tree at
      `115f6f6` plus this uncommitted shared-hostname-rejection change), with
      DHCP disabled throughout, proving reservations are accepted and stored in
      order, `[]` clears, changes restart FTL in place, invalid values block and
      preserve the list, unmanaged entries remain with the note, and converged
      reconcile applies nothing. The DHCP-client lease naming scenario is not
      automated (BACKLOG).
- [x] `tox -e fmt,lint,static,unit` green and `tox -e flaplint` shows no new
      high-confidence findings on 2026-12-20 (working tree at `115f6f6` plus
      this uncommitted shared-hostname-rejection change); unit coverage
      remained complete.
- [x] `charmcraft pack` succeeded on 2026-12-20 (working tree at `115f6f6` plus
      this uncommitted shared-hostname-rejection change), and the packed
      charm's `src/` files matched the working tree.
- [x] Integration — the default `tox -e integration` suite was green in a
      single run on the earlier 2026-12-20 tree before the shared-hostname
      rejection change (working tree at `115f6f6` plus the earlier uncommitted
      `dhcp-reservations` changes); no module stalled, so no retry was needed.
      It is not a run on the final shared-hostname-rejection tree.
- [x] `charm-reviewer` clean for dhcp-reservations — the final audit found
      nothing blocking; its two remaining items, a stale key list and a wording,
      were corrected afterwards. The last correction changed one character
      string in the validator's error message; the unit suite was rerun green
      and the integration module was not rerun.
- [x] `tests/unit/test_pihole_config.py`, `tests/unit/test_pihole_state.py`,
      `tests/unit/test_pihole.py`, and `tests/unit/test_charm.py` prove the
      local-cnames validation matrix, drift, fetch, status note composition,
      workload read-back, and charm mapping/blocking (2026-12-20, working tree
      at `68b265d` plus this uncommitted local-cnames change).
- [x] Integration — `test_local_cnames.py` green on an LXD model on 2026-12-20
      (working tree at `68b265d` plus this uncommitted local-cnames change),
      proving CNAME aliases resolve to IPv4 and IPv6 targets, the TTL is read
      back, changes restart FTL in place and DNS answers afterwards, the default
      leaves the key untouched with the note, `[]` clears, invalid values block
      preserving aliases, and a converged reconcile applies nothing.
- [x] `tox -e fmt,lint,static,unit` green and `tox -e flaplint` shows no new
      high-confidence findings on 2026-12-20 (working tree at `68b265d` plus
      this uncommitted local-cnames change); unit coverage remained complete.
- [x] `charmcraft pack` succeeded on 2026-12-20 (working tree at `68b265d` plus
      this uncommitted local-cnames change), and the packed charm's `src/`
      files matched the working tree.
- [x] Integration — the targeted run for `local_cnames` is green on an LXD
      model on 2026-12-20 (working tree at `68b265d` plus this uncommitted
      local-cnames change).
- [x] Integration — the default `tox -e integration` suite is green in a single
      run on 2026-12-20 (working tree at `68b265d` plus this uncommitted
      local-cnames change); no module stalled, so no retry was needed.
- [x] Local-cnames shadow-rule follow-up: `tests/unit/test_pihole_config.py`
      proves full-name and short expanded record matches, reservation hostname
      matches, different-case matching, non-matching names accepted, unmanaged
      DHCP client names not checked, and unset `local-domain` single-label
      comparison; the self-loop test pins the loop-chain wording. `tox -e
      fmt,lint,static,unit` is green and `tox -e flaplint` is clean on
      2026-12-20 (working tree at `68b265d` plus this uncommitted local-cnames
      follow-up), with coverage complete.
- [x] `charmcraft pack` succeeded on 2026-12-20 on the follow-up tree
      (working tree at `68b265d` plus this uncommitted local-cnames follow-up),
      and the packed charm's `src/` and `config.yaml` matched the working tree
      and `charmcraft.yaml`.
- [x] Integration — the targeted run for `local_cnames`, `local_dns_records`,
      and `dhcp_reservations` is green on the second attempt on an LXD model on
      2026-12-20 (working tree at `68b265d` plus this uncommitted local-cnames
      follow-up), including the served CNAME TTL check. The first attempt
      failed `test_default_local_cnames_leaves_key_untouched_and_reports_note`
      when `dig` timed out during the out-of-band FTL restart and the helper
      raised instead of retrying; the helper was fixed and the run repeated.
- [x] Integration — the default `tox -e integration` suite is green in a
      single run on the earlier follow-up tree on 2026-12-20 (working tree at
      `68b265d` plus the earlier uncommitted local-cnames follow-up changes,
      before the assumed-default and bare-hostname changes; it is not a run on
      the assumed-default or bare-hostname trees), with the DHCP-marked test
      deselected as usual; no module stalled, so no retry was needed.
- [x] Local-cnames assumed-default follow-up: `tests/unit/test_pihole_config.py`
      proves a short reservation hostname is compared under FTL's default `lan`
      when `local-domain` is unset (including different case and the assumed
      domain in the error), accepts a different first label or another domain,
      and uses the configured `local-domain` when set; this supersedes the
      earlier unset-domain single-label comparison. `tox -e fmt,lint,static,unit`
      is green and `tox -e flaplint` is clean on 2026-12-20 (working tree at
      `68b265d` plus this uncommitted local-cnames assumed-default follow-up),
      with coverage complete.
- [x] `charmcraft pack` succeeded on 2026-12-20 on the assumed-default tree
      (working tree at `68b265d` plus this uncommitted local-cnames
      assumed-default follow-up), and the packed charm's `src/` and
      `config.yaml` matched the working tree and `charmcraft.yaml`.
- [x] Integration — the targeted run for `local_cnames` is green on an LXD
      model on 2026-12-20 (working tree at `68b265d` plus this uncommitted
      local-cnames assumed-default follow-up); no module stalled and no retry
      was needed.
- [x] Local-cnames bare-hostname follow-up: `tests/unit/test_pihole_config.py`
      proves a bare alias equal to a reservation hostname is rejected with and
      without `local-domain` and in another letter case, and differing bare
      aliases are accepted; its assertion that a bare alias over a short record
      hostname is rejected was superseded by the later correction, which accepts
      bare aliases over full and short records. `tox -e
      fmt,lint,static,unit` is green and `tox -e flaplint` is clean on
      2026-12-20 (working tree at `68b265d` plus this uncommitted local-cnames
      bare-hostname follow-up), with coverage complete.
- [x] `charmcraft pack` succeeded on 2026-12-20 on the bare-hostname tree
      (working tree at `68b265d` plus this uncommitted local-cnames
      bare-hostname follow-up), and the packed charm's `src/` and `config.yaml`
      matched the working tree and `charmcraft.yaml`.
- [x] Integration — the targeted run for `local_cnames` is green on an LXD
      model on 2026-12-20 (working tree at `68b265d` plus this uncommitted
      local-cnames bare-hostname follow-up); no module stalled and no retry was
      needed.
- [x] Local-cnames final shadow-review correction: the shadow rule compares
      records under their full stored name and reservations under both bare
      and domain-qualified names; tests pin full-record rejection, bare-alias
      acceptance over full and short records, and the reservation cases.
      `tox -e fmt,lint,static,unit` is green and `tox -e flaplint` is clean on
      2026-12-20 (working tree at `68b265d` plus this uncommitted local-cnames
      follow-up), with coverage complete. `charmcraft pack` succeeded and the
      packed charm's `src/` and `config.yaml` matched the working tree and
      `charmcraft.yaml`. No integration run was made for this change.
- [x] Local-cnames raw-line and docs correction: shadow errors quote the raw
      input line, option descriptions and README state the narrowed rule, and
      snap-constraints cites the written-name record behaviour and TTL
      definition. `tox -e fmt,lint,static,unit` is green, coverage complete,
      and `tox -e flaplint` is clean on 2026-12-20 (working tree at `68b265d`
      plus this uncommitted local-cnames follow-up). `charmcraft pack`
      succeeded and the packed charm's `src/` and `config.yaml` matched the
      working tree and `charmcraft.yaml`; no integration run was made.
- [x] Local-cnames final citation/typing correction: wildcard citation and ADR
      wording corrected, raw-line mappings typed as `Mapping`, and the shadow
      validation explicitly named. `tox -e fmt,lint,static,unit` is green,
      coverage complete, and `tox -e flaplint` is clean on 2026-12-20 (working
      tree at `68b265d` plus this uncommitted local-cnames follow-up).
      `charmcraft pack` succeeded with matching `src/` and `config.yaml`; no
      integration run was made.
- [x] `charm-reviewer` clean for local-cnames and each of its follow-ups —
      the option, the shadow rule, the assumed-default domain, the bare
      hostname, the shadow-review correction and the raw-line and docs
      correction were each audited on 2026-12-20, with every finding closed.
- [x] `charm-reviewer` clean for the final citation and typing correction —
      the auditor found it non-blocking; the architect verified the gates and
      the three edits after it was applied.

---

## Per-stage verification checklist

No stage merges without all of these:

- [ ] `tox -e lint,static,unit` green — **but note this is not evidence of
      compliance** with non-negotiables 1, 2, 4, 5, 6, 7, or 8. Those are audited by
      `charm-reviewer`. A passing gate is not a review.
- [ ] `tox -e flaplint` shows no new high-confidence findings (advisory).
- [ ] Every new reconcile step answers **"what breaks if this runs twice?"** and
      **"what breaks if this never runs?"** with *nothing*.
- [ ] Every workload mutation is followed by a read-back of real state.
- [ ] `charm-reviewer` run and clean.
- [ ] The charm still reaches `ActiveStatus` with **zero relations**.
- [ ] `juju remove-application` still leaves the host with working DNS.
- [ ] Any ADR the stage settles is moved from Proposed to Accepted, with the
      evidence recorded in it.

---

## Open spikes

Blocking work, owned by the ADR that needs it. **Record answers in the ADR, not
here.**

| # | Question | Blocks | ADR |
|---|---|---|---|
| ~~1~~ | ~~Which mechanism sets an unreachable FTL key?~~ | — | **Resolved 2026-08-07** → [ADR-0004](adr/0004-ftl-configuration-mechanism.md) is Accepted |
| ~~2~~ | ~~Is `setpassword` cheap enough to run unconditionally?~~ | — | **Resolved 2026-08-07** → [ADR-0007 §4.2](adr/0007-admin-password-handling.md): use the `/api/auth` oracle |
| ~~3~~ | ~~Which DHCP key naming scheme lands in `pihole.toml`?~~ | — | **Resolved 2026-09-22** → flat scheme, [ADR-0006 §2.9](adr/0006-configuration-surface.md) |
| ~~4~~ | ~~Does DHCP work end-to-end under strict confinement with port 67 free?~~ | — | **Resolved 2026-09-22** → [ADR-0006 §2.9](adr/0006-configuration-surface.md) |
| 5 | Does the integration suite run on hosted runners — a Juju LXD bootstrap on arm64, inside the 6-hour job limit? | Enabling the scheduled snap bump with auto-merge | [ADR-0012 §6](adr/0012-automated-snap-revision-bump.md) |

No charm stage is blocked. Spike 5 blocks only the release automation.

Non-blocking, tracked in [BACKLOG.md](BACKLOG.md): the `core26` support matrix and
the `cos_agent` PyPI migration question.

---

## Practical notes for integration testing

- Environment: `sudo concierge prepare -p machine`. `jubilant` +
  `pytest-jubilant` on LXD.
- **Pack once by hand**, export `CHARM_PATH`, reuse. Never pack inside a test.
- **Use LXD containers.** The snapd bootstrap defect that once made snaps
  uninstallable in a 26.04 container (ADR-0002 §2.2.2) cleared 2026-09-23, and
  the suite moved to containers the same day. The DHCP servable test (port 67)
  — the piece the suite had never exercised in a container — **passed in a
  container on 2026-09-23**. The container move did uncover a divergence the
  VMs had hidden: with `process-control` connected, FTL still logs
  `CAP_SYS_NICE` warnings in a container (verified on the operator's
  production container, machine 7) — resolved 2026-12-02 by holding
  `misc.nice` at `-999` (ADR-0006 §2.3). Also: `dmesg` is unreadable inside a
  container, so a test cannot observe AppArmor denials from the unit.
- Gravity bootstrap is asynchronous and downloads a blocklist. Budget 900s and
  assert on `pihole api dns/blocking`, not on unit status alone.
- **Do not test `juju expose`.** The LXD provider implements no firewaller, so
  port 53 is reachable with or without it. Such a test passes for the wrong reason.
- `update-status` defaults to 5m; lower it in the test model fixture. But note the
  design signal: **if the charm only reaches `ActiveStatus` via `update-status`,
  some event that should trigger a reconcile is not observed.** Lowering the
  interval hides that bug rather than fixing it.
- Debugging a hanging reconcile: `juju show-status-log <unit>` (full transition
  history — invaluable for a flapping reconciler), `juju debug-log`,
  `juju debug-hooks`. Installing a snap holds the machine lock, which is a common
  reason hooks look stuck.
