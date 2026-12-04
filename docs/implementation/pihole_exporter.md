# `src/pihole_exporter.py` — the exporter workload module

**Module:** [`src/pihole_exporter.py`](../../src/pihole_exporter.py)
**Decided by:** [ADR-0008 §2.2](../adr/0008-cos-integration.md) (amended 2026-12-03)
**Related:** [ADR-0010: Snap revision is charm policy](../adr/0010-snap-revision-is-charm-policy.md),
[roadmap.md Stage 6](../roadmap.md)

---

## Purpose

Manages the `pihole-exporter` community snap — a Prometheus exporter for Pi-hole
v6 metrics. Installs, configures, starts, and removes it, converging its
presence from the `cos-agent` relation.

The module owns every effect on the exporter snap and every read-back. It
imports `charmlibs` (`snap`, `systemd`) and stdlib only; it never imports
`ops`.

## Design

### Constructor injection

Every collaborator the module reaches for — the snap cache, the filesystem
(`drop_in` path), the HTTP metrics probe (`read_url`), `platform.machine`, and
`time.monotonic`/`time.sleep` — is injectable, so tests fake the workload rather
than patching `subprocess` or `urllib` at module level. There is no `run` seam;
the module does not shell out.

```python
Exporter(
    cache_factory=snap.SnapCache,
    drop_in=EXPORTER_DROP_IN,
    machine=platform.machine,
    read_url=_urlopen_read,
    monotonic=time.monotonic,
    sleep=time.sleep,
)
```

### Facts delegated from `Pihole`

`fetch()` in `pihole_state.py` calls the exporter facts through the
`PiholeFacts` protocol: `exporter_revision`, `exporter_pinned_revision`,
`exporter_active`, `exporter_metrics_ready`, and `exporter_drop_in_matches`.
Those are delegated by `Pihole` to an `Exporter` instance (ADR-0008 §2.2 chose
separate modules; the protocol was extended rather than refactoring `fetch` to
take two providers).

### Drop-in configuration

The exporter snap has **no `snap set` surface and no configure hook**. Runtime
configuration is environment variables, delivered through a systemd drop-in at
`/etc/systemd/system/snap.pihole-exporter.daemon.service.d/override.conf`,
mode 0600.

The expected drop-in content is computed by the pure function
`expected_exporter_drop_in(password)` in `pihole_state.py` — the pure core
knows what the file *should* contain without importing the workload module.
This is used by `fetch()` to detect drop-in drift (B1) by calling
`exporter_drop_in_matches(expected)`.

Four environment variables, with the hostname/port/protocol as
module-level constants in `pihole_state` (S7):

| Variable | Value | Source |
|---|---|---|
| `PIHOLE_HOSTNAME` | `127.0.0.1` | `pihole_state.EXPORTER_PIHOLE_HOSTNAME` |
| `PIHOLE_PORT` | `80` | `pihole_state.EXPORTER_PIHOLE_PORT` |
| `PIHOLE_PROTOCOL` | `http` | `pihole_state.EXPORTER_PIHOLE_PROTOCOL` |
| `PIHOLE_PASSWORD` | the admin password from the Juju secret | Rotation-aware |

### Atomic drop-in write

The drop-in is written atomically at mode 0600 from creation: `os.open(tmp,
O_WRONLY | O_CREAT | O_TRUNC, 0o600)`, write, then `os.replace(tmp, drop_in)`.
The rename is atomic on the same filesystem, so the final file is never briefly
world-readable. The temporary file is created with the correct mode, not
written-then-chmodded (S6).

### Read-backs, never exit codes

- **After install**: revision pinned and held read back from the snap cache.
- **After enable/restart**: the daemon's `active` status read back from
  `snap services`.
- **Metrics readiness**: `GET http://127.0.0.1:9617/metrics` must return
  exposition-format text containing a Prometheus marker (`# HELP` or `# TYPE`
  — the `EXPOSITION_MARKERS` tuple in `pihole_state`). An HTTP 200 HTML error
  page or JSON response is not exposition text and returns False (S5).
- **Drop-in match**: the on-disk content is compared byte-for-byte against
  the expected content computed by the pure core.
- **After uninstall**: snap absent from the cache.

### Revision drift and pinning

The exporter snap revision is charm policy (ADR-0010). `Exporter.pinned_revision()`
resolves the architecture via `exporter_revision_for(machine)`, which maps
`platform.machine()` through `_SNAP_ARCH` into `EXPORTER_SNAP_REVISIONS`. When
the installed revision differs from the pinned one, `_exporter_steps` emits
`InstallExporterSnap` to re-pin (S4).

### Idempotency

- `write_drop_in` reads the file first and only writes when the content
  differs.
- `remove_drop_in` checks existence before unlinking.
- `install` uses `Snap.ensure(..., revision=pinned)` which is idempotent
  at the snapd level, plus a read-back of the installed revision.
- `remove` checks present state before calling `ensure(Absent)`, plus a
  read-back.
- `start` calls `snap start --enable` which is idempotent, plus a read-back
  of active state (S1).

### Drift-triggered restart (B1)

The Environment= drop-in is read at process start. A rotated password is
written to the drop-in, but the running daemon still uses the old password.
The fix: `fetch()` calls `exporter_drop_in_matches(expected)` using the pure
function `expected_exporter_drop_in(password)`. When the drop-in does not
match, `_exporter_steps` emits `WriteExporterDropIn + RestartExporter +
AwaitExporterMetrics` — a restart, not a cold start. When the daemon is not
active and the drop-in drifted, a `StartExporter` is emitted instead (S9d).
When the drop-in matches and the daemon is running and metrics are ready,
the drop-in write is idempotent at the workload level (content already
matches → skip) and no restart is emitted.

### Removal (B2)

`_on_remove` in `charm.py` cleans up the exporter in the remove handler
best-effort: first `remove_drop_in()` (the drop-in carries the admin
password), then `remove()` (the snap itself). Both are idempotent; a
failure is logged with a manual remedy and the handler continues. The
resolved drop-in restoration follows and is the only step that re-raises
on failure — losing host DNS leaves the machine unreachable.

## Edge Cases

| Case | Behaviour |
|---|---|
| Exporter installed but `cos-agent` removed | `_exporter_steps` emits `RemoveExporterSnap` + `RemoveExporterDropIn` |
| Password rotated while exporter running | Drift detected: `_exporter_steps` emits `WriteExporterDropIn` + `RestartExporter` (B1) |
| Password rotated, exporter down | `_exporter_steps` emits `WriteExporterDropIn` + `StartExporter` (S9d) |
| Exporter absent, FTL not running | Exporter steps skipped — exporter needs the Pi-hole API |
| Exporter running but `/metrics` not answering | `AwaitExporterMetrics` polls until timeout |
| Exporter running, `/metrics` returns HTML | `metrics_ready` returns False (S5 — `EXPOSITION_MARKERS` absent) |
| Exporter running, `/metrics` returns JSON | `metrics_ready` returns False (S5) |
| Exporter revision drifted from pin | Re-install at pinned revision (S4, ADR-0010) |
| Unsupported architecture | `install` raises `ExporterError` naming the architecture |
| Systemd reload failure | `ExporterError` with remedy directing to `systemctl status` |
| Drop-in written, content matches | No-op at workload level; no restart emitted (B1) |
| Unit removed | `_on_remove` cleans up drop-in + snap (B2) |

## Testing Strategy

### Unit (`tests/unit/test_exporter.py`)

- `FakeSnap` records ensure/start/hold/restart calls; fakes the snap cache.
- `FakeMetricsReader` returns exposition text, HTML, JSON, or connection
  errors on demand.
- `_mock_systemd` fixture (autouse) prevents `systemd.daemon_reload` from
  reaching the real systemctl.
- Every effect is verified by reading the fake's recorded calls, not by
  checking exit codes.
- Regression tests:
  - `test_metrics_ready_returns_false_on_html` / `_on_plain_text` /
    `_on_empty` / `_on_connection_error` (S5)
  - `test_write_drop_in_is_idempotent_and_skips_effects` (content match
    skip)
  - `test_write_drop_in_creates_with_mode_0600` (atomic write, S6)
  - `test_drop_in_matches_returns_true_on_match` / `_false_on_mismatch` /
    `_false_when_absent` (drift detection)
  - `test_remove_is_idempotent` (B2)
  - `test_exporter_error_survives_being_raised` (non-frozen exception)

### Pure core (`tests/unit/test_pihole_state.py`)

- Exporter compute tests cover every branch of `_exporter_steps`:
  absent, present+active+ready, present+not-active, present+metrics-not-ready,
  not-needed+present.
- `FactsStub` exporter fields exercised for both absent and present states.
- Regression tests:
  - `test_drop_in_drift_triggers_restart` (B1 — active, drift → restart)
  - `test_drop_in_drift_and_not_active_starts_not_restarts` (S9d — inactive,
    drift → start)
  - `test_exporter_revision_drift_reinstalls` (S4)
  - `test_exporter_no_pinned_revision_no_drift`
  - `test_exporter_converged_always_emits_drop_in`
  - `test_expected_exporter_drop_in_includes_password` (S7)

### Charm (`tests/unit/test_charm.py`)

- `mock_exporter` fixture replaces the `Exporter` class; charm tests assert
  the right workload calls reach it.
- `mock_pihole.exporter_revision` etc. control what `fetch()` sees.
- `metrics_endpoints` in the cos-agent databag verified against port 9617.
- Password rotation asserts the exporter drop-in is rewritten and daemon
  restarted.
- Idempotence: second reconcile emits no install/start/await.
- B1 apply arm: `test_drop_in_drift_triggers_restart_via_apply` proves that
  drop-in drift percolates through `_apply` to `Exporter.restart()` — the
  `RestartExporter` branch at `charm.py:202`.
- B2 remove handler: `test_remove_restores_host_dns` asserts exporter
  drop-in and snap are cleaned up, then resolved restored.
