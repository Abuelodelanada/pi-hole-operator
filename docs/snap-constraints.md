# Pi-hole snap: verified constraints

**Snap:** `pihole-by-rajannpatel`
**Source:** [`rajannpatel/snap-pi-hole@main`](https://github.com/rajannpatel/snap-pi-hole)
**Wiki:** https://github.com/rajannpatel/snap-pi-hole/wiki
**Last verified:** 2026-09-23 — each section carries its own verification date; that, not this line, is the authority

Reference document. Every claim here was verified by reading the snap source or
by running the snap — not inferred from documentation. Anything unverified is
labelled **NOT VERIFIED**, and that distinction is load-bearing: the charm's
design depends on knowing which facts are solid.

Cited as authority by [ADR-0001](adr/0001-charm-scope-and-specification.md)
through [ADR-0008](adr/0008-cos-integration.md).

---

## 1. Identity and supply chain

| | |
|---|---|
| snap-id | `2jrR40wTkMgV4rH1ixNcpRNYCINMDe6t` |
| Publisher | `rajannpatel` — **unproven**, not a verified publisher |
| License | MIT |
| Confinement | `strict` |
| Base | **`core26`** |
| Channels | **only `latest/stable` and `latest/edge`** — no tracks, no candidate, no beta |
| Packages | Pi-hole **v6** — Core v6.4.3, Web v6.6, FTL v6.7 |

Three supply-chain facts the charm cannot design around:

1. **Unofficial.** The store listing itself says: *"The Pi-hole project
   maintainers do not yet support snap-based installations."* Workload bugs have
   no upstream escalation path.
2. **No version line to pin.** `--channel` distinguishes only stable from edge.
   Reproducibility requires `--revision`, which then stops receiving security
   updates. This is a genuine trade-off to expose to the operator, not one the
   charm can resolve.
3. **Architecture coverage is uneven.** `amd64`/`arm64` build on GitHub-hosted
   runners and feed the security gate. `armhf`/`ppc64el`/`riscv64`/`s390x` build
   on Launchpad, decoupled from that gate. The project's own words: *"Runtime
   validation depth can differ by architecture."*

**Verified 2026-08-07:** installs and runs on Ubuntu **26.04** (snapd
2.76+ubuntu26.04.3) and **24.04** (snapd 2.76+ubuntu24.04.1). On 26.04 the host
and the snap's `core26` base align natively.

**Verified limitation — Juju-created LXD containers on 26.04 (resolved 2026-09-23).**
Installing this snap used to fail there: snapd attempted a kernel squashfs mount
of `snapd_*.snap` and failed with `wrong fs type, bad option, bad superblock`,
because the container has no `/dev/loop*`. Note the scope: a plain
`lxc launch ubuntu:26.04` **succeeds**, because it arrives with the `snapd` snap
already seeded and mounted `fuse.snapfuse`. What broke was the *bootstrap* mount
of the `snapd` snap, which a Juju container must perform. Not a property of 26.04,
and not of this snap. **The defect was fixed in the snapd snap** (rev 27591 →
27738, package version unchanged `2.76.3+ubuntu26.04`): the bootstrap mount now
falls back to `fuse.snapfuse`, verified 2026-09-23 on a fresh container from the
`juju/ubuntu@26.04/amd64` image (no `snapd` seeded, no `/dev/loop*`) — `snap
install` succeeds, and this charm runs active in a Juju-created 26.04 container on
the operator's LXD host. The integration suite runs in LXD **containers**
(2026-09-23) — see
[ADR-0002 §2.2.2](adr/0002-tech-stack-and-repo-architecture.md).

**NOT VERIFIED:** whether `base: core26` resolves on Ubuntu 22.04 or older, or with
snapd older than 2.76.

---

### 1.4 Revisions move silently; holds are per-snap and verifiable

Verified 2026-09-05. A deployed unit held revision `1389` while `latest/stable`
carried `1400` — both reporting the identical version string
`v6.4.3+git.f47b8ed`. A store-side rebuild is invisible to every signal except
the revision number.

`snap refresh --hold=forever <snap>` holds one snap indefinitely (idempotent,
exit 0 on repeat), and `snap info <snap>` answers with a `hold:` line — absent
when not held. A machine-level global hold (concierge bootstrap leaves one) also
shows as `hold:` per-snap, so "held" is true by whatever mechanism; a charm
must still establish its own per-snap hold to hold on clean machines.

**Revisions are per architecture.** Verified 2026-09-05 through the store API:
`latest/stable` was revision **1400** on amd64 and **1398** on arm64 — both
`v6.4.3+git.f47b8ed`, both byte-identical in `bin/launcher-ftl` and
`bin/snap-check` to the post-PR-#15/#16 source. `latest/edge` the same day was
1413 and 1403. So a pin is one number *per platform*, and the numbers cannot be
derived from one another:

```bash
curl -s -H 'Snap-Device-Series: 16' -H 'Snap-Device-Architecture: arm64' \
  'https://api.snapcraft.io/v2/snaps/info/pihole-by-rajannpatel?fields=revision'
```

`charmlibs-snap` 1.0.1 exposes all three: `Snap.ensure(revision=...)`,
`Snap.hold()`, and the `Snap.held` property (which runs `snap info` and greps
`hold:`). Its `install` docstring prescribes the pairing: installing a revision
does not pin it — the next refresh moves the snap unless held.

## 2. Services

```
Service                             Startup   Current   Notes
pihole-by-rajannpatel.gravity-sync  enabled   inactive  timer-activated
pihole-by-rajannpatel.pihole-ftl    disabled  inactive  install-mode: disable
```

### 2.1 `pihole-ftl`

`snapcraft.yaml:238-247`:

```yaml
pihole-ftl:
  command: bin/launcher-ftl
  daemon: simple
  install-mode: disable
  restart-condition: on-failure
  refresh-mode: endure
  stop-timeout: 60s
```

Each line has a charm consequence:

- **`install-mode: disable`** — the daemon does **not** start after install. A
  charm that only calls `snap.ensure()` installs a Pi-hole that never runs. The
  charm must explicitly `snap start --enable pihole-by-rajannpatel.pihole-ftl`.
  The snap docs confirm this is deliberate: *"This prevents the service from
  starting before port 53 is available."*
- **`restart-condition: on-failure`** + the launcher no longer pre-checking port
  53 (`launcher-ftl.sh:20-24`: *"If port 53 is occupied, FTL will log a clear
  EADDRINUSE error and crash."*) = an **indefinite crash loop**, not a clean
  failure. Check the port before starting.
- **`refresh-mode: endure`** — DNS survives `snap refresh`. The old process keeps
  serving until the new revision's daemon starts.
- Unit name: `snap.pihole-by-rajannpatel.pihole-ftl.service`.

### 2.2 `gravity-sync`

`snapcraft.yaml:316-318`: `daemon: oneshot`, `timer: sun,03:00~05:00`, enabled by
default.

**The schedule is not configurable through the snap.** The configure hook rejects
any `timer.*` key and aborts the whole transaction (`hooks/configure:131-192`),
because *"Snap application timers are static: snapd has no mechanism to change
them at runtime."* Changing it requires a host-side systemd drop-in that the
**charm** must write:

```
/etc/systemd/system/snap.pihole-by-rajannpatel.gravity-sync.timer.d/override.conf
```

Note `OnCalendar=` must be cleared before being set, or the packaged value
remains in effect.

---

## 3. Interfaces

Auto-connected on install — enough for DNS and the web UI with no intervention:
`network`, `network-bind`, `network-observe`, `shared-memory` (private).

Require manual `snap connect`:

| Plug | Buys you |
|---|---|
| `network-control` | DHCP server mode |
| `firewall-control` | DHCP server mode |
| `system-observe` | per-process DNS attribution (`/proc/<pid>/comm`) |
| `time-control` | NTP client (`ntp.sync`, needs `CAP_SYS_TIME`) |
| `process-control` | `misc.nice` (needs `CAP_SYS_NICE`) |
| `hardware-observe` | hardware info on the diagnostics page |
| `mount-observe` | filesystem info on the diagnostics page |

Verified empirically: without `time-control`, `process-control`, and
`system-observe`, `FTL.log` emits `CAP_SYS_TIME required`, `CAP_SYS_NICE
required`, and `Could not fopen("/proc/<pid>/comm")`, plus AppArmor `DENIED`
lines in `dmesg`. Connecting those three and restarting makes all of them
disappear.

The `time-control` plug also serves the NTP **client**: `ntp.sync.active`
(default `true`) makes FTL sync against `pool.ntp.org` hourly and adjust the
system clock. In an LXD container that adjustment can never succeed — the
clock belongs to the host, and the kernel denies the change even with the
plug connected. Observed 2026-11-19 on the operator's production container
as FTL's UI error *"Failed to adjust time during NTP sync: Insufficient
permissions"*. The charm therefore holds `ntp.sync.active` at `false`
(ADR-0006 §2.3, amended 2026-11-19); the host's own time sync owns the clock.

`snap connect` is **idempotent** — reconnecting a connected plug is a no-op, so
it is safe on every reconcile.

**`process-control` does not deliver `CAP_SYS_NICE` in an LXD container.** The
"connecting them clears it" result above was observed on VMs. In a Juju-created
26.04 container, FTL keeps logging `Insufficient permissions to set process
priority to -10 (CAP_SYS_NICE required)` on every start with the plug connected.
First seen 2026-09-23; re-verified live 2026-12-02 on a deployed unit. The charm
therefore holds `misc.nice` at `-999` and no longer requests `process-control` or
`time-control` (ADR-0006 §2.3, amended 2026-12-02).

`dmesg` is not readable inside an unprivileged container (`read kernel buffer
failed: Operation not permitted`, verified 2026-12-02), so AppArmor denials
cannot be observed from the unit there. A check that pipes `dmesg` through
`|| true` passes without reading anything.

The snap's own security docs warn: *"Store auto-connection policy and local
`--dangerous` installs can produce different interface states."* So read
`snap connections` back rather than assuming.

---

## 4. Configuration via `snap set`

The snap proxies snapd config to `pihole-FTL --config`. Every FTL key is exposed
as `ftl.<upstream.key>`, written into `pihole.toml`.

**The configure hook already diffs against the TOML before applying**
(`local/runtime/pihole-config.sh:160-180`):

```sh
if [ -n "$toml_val" ] && [ "$norm_val" = "$norm_toml_val" ]; then
    continue
fi
"$pihole_ftl_bin" --config "$key" "$val" >/dev/null 2>&1 || {
    echo "Error applying ftl.$key=$val" >&2
    return 1
}
```

FTL is restarted **only if a value actually changed** (`hooks/configure:263-267`).
Verified by PID: setting the same value twice does not restart. So `snap set` is
genuinely idempotent and safe on every `config-changed` — **do not reimplement
the diff.**

`snap get` returns `has no configuration` until the daemon has started once;
`bin/config-sync` then syncs all 166 `pihole.toml` keys into snapd state.

### 4.1 Trap: 66 of 166 FTL keys are unreachable

snapd validates option names against

```
^(?:[a-z0-9]+-?)*[a-z](?:-?[a-z0-9])*$
```

([snapd `overlord/configstate/config/helpers.go`](https://github.com/canonical/snapd/blob/master/overlord/configstate/config/helpers.go)),
which **rejects camelCase, uppercase, and underscores**. FTL v6 uses all three
freely. This is a snapd limitation, not a snap bug, and there is **no workaround
through `snap set`** — the keys cannot even be *read*.

```
$ snap set pihole-by-rajannpatel ftl.dns.listeningMode=LISTEN_ALL
error: ... (invalid option name: "listeningMode")
```

The worst casualty is **`dns.listeningMode`**. Its values are
`LOCAL | SINGLE | BIND | ALL | NONE` (verified from the annotated `pihole.toml`, and
**not** `LISTEN_LOCAL`/`LISTEN_ALL` as previously recorded here). The default is
`LOCAL`; a Pi-hole serving a network needs `ALL`, so **the charm's primary use case
cannot be configured through `snap set` at all.** Resolved by using the HTTP API —
see [ADR-0004](adr/0004-ftl-configuration-mechanism.md).

Other notable unreachable keys: `dns.queryLogging`, `dns.blockTTL`,
`dns.revServers`, `dns.cnameRecords`, `dns.hostRecord`, `dns.bogusPriv`,
`dns.domainNeeded`, `dns.expandHosts`, `dns.rateLimit.count`,
`dns.rateLimit.interval`, `dns.reply.host.IPv4`/`IPv6`, `dns.specialDomains.*`,
`dhcp.leaseTime`, `dhcp.rapidCommit`, `dhcp.multiDNS`,
`dhcp.ignoreUnknownClients`, all of `resolver.*`, `database.maxDBdays`,
`database.DBinterval`, `database.useWAL`, `webserver.api.max_sessions`,
`webserver.api.totp_secret`, `webserver.api.allow_destructive`,
`webserver.serve_all`, `misc.etc_dnsmasq_d`, `misc.dnsmasq_lines`,
`misc.extraLogging`, `misc.readOnly`, `misc.delay_startup`.

Reachable keys covering the essentials: `dns.upstreams`, `dns.port`,
`dns.interface`, `dns.hosts`, `dns.domain.name`, `dns.cache.size`,
`dns.blocking.active`, `dns.blocking.mode`, `dhcp.active`, `dhcp.start`,
`dhcp.end`, `dhcp.router`, `dhcp.netmask`, `dhcp.ipv6`, `dhcp.logging`,
`dhcp.hosts`, `webserver.port`, `webserver.domain`, `webserver.acl`,
`webserver.threads`, `webserver.api.password`, `webserver.api.pwhash`,
`webserver.tls.cert`, `webserver.session.timeout`, `ntp.*`, `misc.privacylevel`,
`files.log.*`.

### 4.2 Trap: `ftl.dns.dnssec` is a silent no-op

```
$ snap set pihole-by-rajannpatel ftl.dns.dnssec=true   # exit 0, no warning
$ grep dnssec .../pihole.toml                          # dnssec = false — UNCHANGED
```

`hooks/configure:213` migrates `dns.dnssec` → `dns.dnssec_enabled`:

```
{"old": "dns.dnssec", "new": "dns.dnssec_enabled"}
```

FTL v6.7 still reads `dns.dnssec`, and `dnssec_enabled` is not a valid snapd
option name (underscore). The value is dropped and `snap set` reports success.

**Generalise this: the exit code of `snap set` is not evidence.** Always read
back, from `pihole.toml` or from snapd state.

### 4.3 Trap: array values are JSON, not CSV

The wiki is explicit: *"Comma-separated lists are not valid FTL v6 values."*
`dns.upstreams`, `dns.hosts`, `dns.revServers`, and `dhcp.hosts` all take JSON
array strings.

### 4.4 Trap: DHCP keys have a mandatory order

```
$ snap set ... ftl.dhcp.active=true            # with an empty pool
error: ... (run hook "configure": Error applying ftl.dhcp.active=true)
        # underlying: "DHCP start address is not valid" (exit 3)
```

Write `dhcp.start`, `dhcp.end`, `dhcp.router`, `dhcp.netmask` **before**
`dhcp.active`. And if
the bind on port 67 fails, FTL does not degrade — it crash-loops via
`restart-condition: on-failure`.

**VERIFIED 2026-09-22** (spike, Stage 7): DHCP works end-to-end under strict
confinement. On a scratch LXD container with port 67 free, `network-control` +
`firewall-control` connected, `dns.listeningMode=ALL`, and a pool matching the
interface's subnet, FTL bound `0.0.0.0:67` with no AppArmor denial and no
crash-loop, and a client on a dedicated LXD bridge (dnsmasq disabled) received a
lease (`10.99.0.172`, 3600s) from FTL. The earlier `EADDRINUSE` was indeed LXD's
host dnsmasq on `lxdbr0:67` — a port conflict, not confinement.

Further findings from the same spike:

- **The serving interface needs an address in the pool's subnet.** With the
  server's `eth1` unaddressed, FTL logged `dnsmasq: no address range available
  for DHCP request via eth1` and the client fell back to link-local. A static
  address on the interface fixed it. In a real deployment the Pi-hole host is on
  the LAN, so this is normally satisfied — but the charm must not silently
  enable DHCP on an interface it cannot serve.
- **`snap set` cannot move the pool in place.** Changing `start` or `end`
  individually creates an invalid intermediate range (crossing subnets, or
  `start > end`) and the whole transaction aborts — the error message lies
  ("DHCP router address should not be within DHCP range"). The working sequence
  is `active=false` → pool → `active=true`, each step restarting FTL (~60s).
- **The HTTP API applies the pool atomically.** One `PATCH /api/config` with
  `{"dhcp": {"start": ..., "end": ..., "router": ...}}` landed with no
  intermediate state and no error. The charm applies config through the API
  (ADR-0004), so Stage 7 does **not** need the disable/enable dance — a single
  PATCH is enough. The mandatory order still applies to the first enable
  (`active` false → true).

### 4.5 Known snap bug

`bin/snap-check:106` suggests `snap set <snap> webserver.port=8080` — **missing
the `ftl.` prefix**. The configure hook only reads the `ftl` and `timer`
namespaces (`configure:137,223`), so that command is accepted into snapd state
and does nothing. Always use `ftl.webserver.port`.
*(Verified by code inspection, not at runtime.)*

---

## 5. Ports

Verified with `ss -tulpn`:

| Port | Use | Notes |
|---|---|---|
| 53 tcp+udp | DNS | `ftl.dns.port` |
| 80 tcp | admin UI + API | default `webserver.port = "80o,443os,[::]:80o,[::]:443os"`; the `o` suffix means *optional* — it does not fail if taken |
| 443 tcp | HTTPS | the `s` suffix; the launcher self-signs `tls.pem` on first boot |
| **123 udp** | **NTP server — active by default** | `ntp.ipv4.active`/`ntp.ipv6.active` default `true`. Unexpected attack surface for a DNS appliance. Both keys are reachable, so the charm can decide. |
| 67 udp | DHCP | only when `dhcp.active=true`. DHCPv6 is not enabled: the charm manages no `dhcp.ipv6` key, so FTL's DHCPv6 server (547/udp) never binds. |
| 4711 | **not used** | that was FTL v5's telnet API. v6 serves the API over HTTP on `webserver.port`. |

### 5.1 The stock install serves the webserver, self-signed

**Fixed upstream 2026-08-25** (PR #15, `launcher-ftl` bootstraps `tls.pem` with
`--gen-x509`, falling back to staged OpenSSL; only when both fail does
`webserver.port` drop to HTTP-only). Byte-identical in the pinned revisions
(verified 2026-09-07 against 1400/1398, re-verified 2026-09-18 against
1417/1415 — unchanged), by diffing the snap's `bin/launcher-ftl` against the
post-merge source.
A stock install binds 80 and 443, with a self-signed certificate on 443.

Historical note: before that PR (revisions ≤ 1389 verified), the packaged TLS
request aborted the **entire** webserver — no port 80, no admin UI, no HTTP API,
while DNS kept working — and `snap-check` returned exit 0 through all of it.

### 5.2 The snap generates an admin password before serving an open API

**Fixed upstream 2026-09-04** (PR #16). On first boot, when no `pwhash` exists
and the webserver binds non-loopback, the launcher generates a random 20-char
password, applies it, and stores it root-only in `etc/pihole/web_pw`; `snap-check`
gains a WEB API section that fails non-zero on an unauthenticated, reachable
API. Byte-identical in the pinned revisions (re-verified 2026-09-18 against
1417/1415 — unchanged). The same unauthenticated
`PATCH /api/config` that returned 200 before now returns 401.

The charm still sets its own password before the first start (ADR-0007), so the
launcher's generation never fires on a charm-managed unit — and a two-password
collision cannot happen.

### 5.3 TLS serving: one combined PEM, restart to reload, no SNI

Verified 2026-11-27 against the FTL **v6.7** source (tag `v6.7`:
`src/config/config.c`, `src/webserver/webserver.c`, `src/api/config.c`),
then verified live the same day on the deployed unit (revision 1464) — the
snap-branch build that pin carries is newer than the v6.7 tag, and the two
live-verified bullets below are the ones that differ. The charm-driven flow
is pinned end-to-end by Stage 8's integration test
([ADR-0011](adr/0011-tls-certificates-for-the-admin-ui.md)).

- **One combined PEM file.** `webserver.tls.cert` (`config.c:1136-1142`) points
  at a single `*.pem` containing **both** a `CERTIFICATE` and a `PRIVATE KEY`
  section — there is no separate key file. Default `/etc/pihole/tls.pem`, the
  in-sandbox path whose host location is `$SNAP_DATA/etc/pihole/tls.pem` (§6).
  The documented recipe is `cp server.crt server.pem && cat server.key >>
  server.pem`. All directories along the path must be readable by the user
  running FTL — root, in this snap (§6).
- **TLS is activated by `webserver.port`, not by the cert key.** Port entries
  take suffixes: `s` = TLS, `r` = redirect to the first SSL port, `o` = optional
  (bind failure not fatal); they combine (`80or,443os`). Default
  `"80o,443os,[::]:80o,[::]:443os"` — HTTP and HTTPS are served simultaneously,
  with no redirect (`config.c:1072-1078`).
- **Both keys are API-settable and restart FTL.** Each carries only
  `FLAG_RESTART_FTL` (`config.c:1139`, `config.c:1075`) — not
  `FLAG_API_READ_ONLY` — so `PATCH /api/config` reaches them, and a changed
  value sets `dnsmasq_changed` (`api/config.c:810-811`), which restarts FTL
  once the write completes. **There is no hot reload**: a renewed certificate
  written to the same path is served only after an explicit restart.
- **No SNI.** CivetWeb receives exactly one `ssl_certificate` option
  (`webserver.c:788-789`) — one certificate per listening socket, no
  per-hostname selection. One certificate must cover every name and address
  the UI is reached by.
- **FTL never renews a certificate it did not generate.** It regenerates its own
  self-signed cert two days before expiry, recognising it by its issuer;
  a user-supplied certificate is served until replaced from outside
  (`webserver.tls.validity`, `config.c:1116-1120`). Renewal is the caller's
  job, not FTL's.
- **A cert/domain mismatch warns but serves.** If the certificate does not
  cover `webserver.domain`, FTL logs a mismatch warning and serves it anyway
  (`webserver.c:786`).
- **`webserver.tls.cert` must be an absolute path — verified live.** A
  relative value is rejected with HTTP 400 and the hint
  `webserver.tls.cert ("<path>") must be an absolute path` (observed
  2026-11-27 on the deployed revision 1464; the check is absent from the
  v6.7 tag and present in the newer snap-branch build that pin carries —
  `src/config/validator.c` on main). The config value must use the
  in-sandbox spelling — `/etc/pihole/tls-charm.pem` — while the host-side
  file the charm writes is `$SNAP_DATA/etc/pihole/tls-charm.pem` (§6): two
  spellings of one file, and only the sandbox one is accepted.
- **API error bodies nest the hint under `error` — verified live.** The 400
  above returned `{"error": {"key": "bad_request", "message": "Invalid
  configuration", "hint": "webserver.tls.cert (\"...\") must be an absolute
  path"}}` — the same nested shape as the 403 in §7.2.8. A client reading a
  top-level `hint` finds nothing; that absence is the client's bug, not the
  server's silence.

---

## 6. Paths

```
$SNAP        = /snap/pihole-by-rajannpatel/current
$SNAP_DATA   = /var/snap/pihole-by-rajannpatel/current    # revision-versioned!
$SNAP_COMMON = /var/snap/pihole-by-rajannpatel/common
```

| What | Host path |
|---|---|
| Main config | `$SNAP_DATA/etc/pihole/pihole.toml` |
| Blocklist DB | `$SNAP_DATA/etc/pihole/gravity.db` |
| Query DB | `$SNAP_DATA/etc/pihole/pihole-FTL.db` |
| Generated dnsmasq conf | `$SNAP_DATA/etc/pihole/dnsmasq.conf` |
| Local CLI password | `$SNAP_DATA/etc/pihole/cli_pw` (mode 0640) |
| Logs | `$SNAP_COMMON/var/log/pihole/{FTL,pihole,webserver,gravity-init}.log` |
| FTL daemon binary | `$SNAP/usr/bin/pihole-FTL` |
| Upstream `pihole` script | `$SNAP/opt/pihole/pihole` |
| Host-exposed wrapper | `/usr/local/bin/pihole` (via `layout: bind-file`) |

**`$SNAP_DATA` is versioned per revision** (`current` → `1348`); snapd copies the
tree on refresh. Resolve through `current`, **never hardcode the revision**.

FTL runs **as root** inside the sandbox, not as a `pihole` user.

---

## 7. Commands

The declared alias `pihole` **does not auto-register** — that needs a store
assertion this snap does not have. `snap aliases | grep pihole` is empty after
install. Use the fully qualified `pihole-by-rajannpatel.pihole`, or run
`snap alias pihole-by-rajannpatel.pihole pihole` during install.

Apps: `pihole`, `pihole-ftl`, `snap-check`, `snap-setup`, `snap-debug`, `sqlite3`,
`gravity-sync`.

### 7.1 Commands that lie

```
$ pihole-by-rajannpatel.pihole -a -p 'secret'
Usage: pihole [options] ...
exit=0                                  # <-- did nothing

$ pihole-by-rajannpatel.pihole restartdns
Usage: pihole [options] ...
exit=0                                  # <-- did nothing
```

Both are v5 syntax. **A charm that ports v5 logic will report `active/idle`
having done absolutely nothing.**

### 7.2 v6 equivalents (verified)

| Intent | Correct v6 command |
|---|---|
| Set password | `pihole setpassword '<pw>'` (see [ADR-0007](adr/0007-admin-password-handling.md)) |
| Restart DNS | `snap restart pihole-by-rajannpatel.pihole-ftl` |
| Reload lists + flush cache | `pihole-by-rajannpatel.pihole reloaddns` |
| Reload lists, keep cache | `pihole-by-rajannpatel.pihole reloadlists` |
| Status | `pihole-by-rajannpatel.pihole status` |
| Update gravity | `pihole-by-rajannpatel.pihole -g` |
| Health check | `pihole-by-rajannpatel.pihole snap-check` |
| Query the API | `pihole-by-rajannpatel.pihole api <endpoint>` → JSON |

`pihole api dns/blocking` → `{"blocking":"enabled","timer":null,"took":...}` is
the best readiness signal available — **but only once `webserver.port` has been
corrected (§5.1); on a stock install it returns
`Communication error. Is FTL running?`**

### 7.2.1 The `api` subcommand is GET-only

`opt/pihole/api.sh`: `GetFTLData` hardcodes `-X GET` (line 237). A `PostFTLData`
exists (line 264) but the `api` subcommand never calls it, and there is no PATCH
anywhere. To *write* configuration over HTTP the charm must issue its own request;
see [ADR-0004 §5](adr/0004-ftl-configuration-mechanism.md).

The wrapper discovers the API URL by a CHAOS TXT DNS query —
`dig +short -p <dns.port> chaos txt local.api.ftl @127.0.0.1` — which is a more
robust mechanism than assuming a port.

### 7.2.2 `cli_pw` rotates on every FTL restart

`$SNAP_DATA/etc/pihole/cli_pw`, mode `0640`, 44 characters, readable by root on the
host. **Verified: the value changes across `snap restart`.** Any code that
authenticates against the API must re-read it on every use and must never cache it.

### 7.2.3 `PATCH /api/config` restarts FTL in place for flagged keys

Verified: a `PATCH /api/config` that changes a key carrying
`FLAG_RESTART_FTL` makes FTL re-exec itself in place; the systemd `MainPID`
does not change and `cli_pw` rotates. Keys without the flag apply live, and a
PATCH that changes nothing does not restart FTL. Validation is good for values
and types (`400` with a precise `hint`) and **absent for key names: an unknown
key returns `200` and is silently ignored.**

**Source-verified 2026-12-16 against FTL tag v6.7:** a `PATCH /api/config`
that changes a key flagged `FLAG_RESTART_FTL` makes FTL re-exec itself in place —
`src/api/config.c` lines 696, 811, 835–841 set the restart unless the request
carries `?restart=false`, `src/api/api.c` calls `restart_ftl()`, `src/signals.c`
handles the signal, and `src/main.c` re-execs via `execvp` — so the PID does not
change and cannot witness a restart. `dns.domain.name` is such a key
(`src/config/config.c`, validated by `validate_dns_domain` in
`src/config/validator.c`). The "PID unchanged after applying twice" observation
above stands because a repeated apply changes nothing.

**Verified live 2026-12-16** by
`tests/integration/test_local_domain.py::test_changing_local_domain_restarts_ftl_in_place`:
the change left the systemd `MainPID` unchanged, added a new
`Restarting FTL: dnsmasq config changed` line to `FTL.log`, and rotated
`cli_pw` (§7.2.2).

**Source-verified 2026-12-17 against FTL tag v6.7:** `dns.domain.name` defaults
to `"lan"` (`src/config/config.c`, line 612), and FTL annotates a non-default
value inline with `### CHANGED` in `pihole.toml` (`src/config/toml_writer.c`,
line 137).

**Corrected 2026-12-18:** the original "PID unchanged after applying twice"
observation misled: the first application changed a `FLAG_RESTART_FTL` key and
restarted FTL in place, which keeps the PID, and the second changed nothing. The
restart re-creates `cli_pw` (`create_cli_password()` from
`src/webserver/webserver.c`). Of the keys the charm writes, these carry the flag
at FTL tag v6.7 (`src/config/config.c`): `dns.upstreams`, `dns.listeningMode`,
`dns.dnssec`, `dns.domain.name`, `dns.revServers`, `ntp.sync.active`,
`ntp.ipv4.active`, `ntp.ipv6.active`, `misc.nice`, `dhcp.start`, `dhcp.end`,
`dhcp.router`, `dhcp.netmask`, `dhcp.active`, and `webserver.tls.cert`;
`dns.blocking.active` and `dns.hosts` do not. `dhcp.hosts` carries the flag and
was added to this list on 2026-12-20, when the charm began to write it.

**Measured 2026-12-18 on LXD, snap revision 1495:** across in-place restarts in
`FTL.log`, `Restarting FTL:` to the new `FTL started on` line took 1.32–1.61 s,
DNS listening on port 53 followed within 0.03 s, and the `Web server ports:`
line followed within 0.02–0.20 s. No log line reliably marks API return; HTTP
readiness is the only proof the endpoint answers again.

### 7.2.4 The API caps concurrent sessions at 16, and answers 429

Verified 2026-08-07 on a live unit:

```
webserver.api.max_sessions = 16        # pihole.toml default

$ # POST /api/auth repeatedly without logging out
attempt 15 -> HTTP 429
```

Three consequences for the charm:

- **`429` means "no session slots", not "wrong password".** Any code that treats a
  non-200 from `/api/auth` as a credential failure will raise a false security
  alarm. Only `401` means the password is wrong.
- **Any polling loop that authenticates per attempt will exhaust the pool.**
  Authenticate once and reuse the `sid`. `DELETE /api/auth` is best effort and FTL
  does not free slots fast enough to keep up with a tight loop.
- **`max_sessions` cannot be raised via `snap set`** — the underscore makes it one
  of the unreachable keys (§4.1). Reduce consumption instead, or use
  `PATCH /api/config`.

### 7.2.5 `setpassword` reports success ~1s before the password works

Measured 2026-08-07 on a live unit. `pihole setpassword` exits **0** and prints
`[✓] New password set`, but FTL keeps validating against the *old* hash for about a
second:

```
setpassword rc=0 after 0.86s: [✓] New password set
  +0.91s  POST /api/auth -> 401
  +1.20s  POST /api/auth -> 401
  +1.49s  POST /api/auth -> 401
  +1.78s  POST /api/auth -> 200   <- first acceptance
```

FTL writes `pihole.toml` synchronously — the `pwhash` read-back passes immediately —
but does not reload its in-memory hash until slightly later.

**So a single `401` straight after a write is not evidence that the password is
wrong.** Any confirmation of a freshly applied password needs a bounded settle
window; concluding `PasswordRejected` on the first attempt produces a false security
alarm about a credential that is correct.

This is the same shape as every other trap in this file: **the workload reports
success before the state it claims to have produced is observable.**

### 7.2.6 Readiness requires authentication once a password is set

`GET /api/dns/blocking` returns **`401`** with no `sid` when `pwhash` is non-empty.
With `pwhash = ""` it answers unauthenticated — which is the §5.2 hole. So a charm
that sets a password (as it must) cannot use an unauthenticated readiness probe.

### 7.2.7 `snap unset` does not revert a key to its default

Verified on `ftl.webserver.port`: after `snap unset`, `pihole.toml` retains the
last applied value rather than returning to the FTL default. Relevant to any design
that assumes `unset` undoes a `set`.

### 7.2.8 A `cli_pw` session cannot modify config

Verified 2026-09-04 on a deployed unit (Core v6.4.3, FTL v6.7). `POST /api/auth`
with the `cli_pw` value opens a session that **reads but cannot write config**:

```
PATCH /api/config  (cli_pw session)   -> 403
{"error":{"key":"forbidden","message":"Unable to change configuration (read-only)",
 "hint":"The current CLI session is not allowed to modify Pi-hole config settings"}}
```

The same PATCH with a session authenticated by the **admin password** returns
`200` and the value lands in `pihole.toml`. The body shape is nested, mirroring
`pihole.toml` (ADR-0004 §5.3); the 403 is about the *session type*, not the body.

**Consequences:**
- Config application must authenticate with the admin password, which the charm
  already owns in its Juju secret. `cli_pw` remains valid for read-only probes.
- The 403 body is JSON with a `hint`, so it must not be parsed as "not JSON".
- ADR-0004 §5.2 recorded `cli_pw` for the PATCH from the spike; this section is
  the corrected, re-verified fact.

### 7.2.9 `dns.hosts` is a rewritable JSON list of host records

**Source-verified 2026-12-17 against FTL tag v6.7:** `dns.hosts` is a
`CONF_JSON_STRING_ARRAY` defaulting to an empty array, with no
`FLAG_RESTART_FTL` (`src/config/config.c` lines 499–504). When it changes, the
API handler rewrites the custom HOSTS file with `write_custom_list()` instead
of restarting FTL (`src/api/config.c`, lines 813–815, 862–864, 1026–1028,
1085–1087). Entries are validated by `validate_dns_hosts`
(`src/config/validator.c`): `<IP> <HOSTNAME> [<HOSTNAME> ...]`, an address by
`inet_pton`, hostnames by `valid_domain`; `#` starts a comment.
`sanitize_dns_hosts` (`src/config/validator.c` at tag v6.7, lines 645–763)
rewrites whitespace when the TOML is written, and FTL does not reorder the
array. The charm's accepted set is a strict subset of what FTL accepts: a
single hostname per entry (FTL accepts several), hostnames under the lowercase
label rule (within `valid_domain`), no comment or newline, and canonical
addresses that parse with `inet_pton` (no IPv6 scope id). The charm sends
single-space entries, so its byte-for-byte read-back holds across that
whitespace sanitisation.

### 7.2.10 `dns.revServers` is a restart-flagged JSON list of reverse servers

**Source-verified 2026-12-19 against FTL tag v6.7:** `dns.revServers` is a
`CONF_JSON_STRING_ARRAY` defaulting to an empty array, validated by
`validate_dns_revServers`, and flagged `FLAG_RESTART_FTL`
(`src/config/config.c` lines 598–604). Changing it therefore restarts FTL in
place, as `dns.domain.name` does. FTL's entry form is
`<enabled>,<ip-address>[/<prefix-len>],<server>[#<port>][,<domain>]`
(`src/config/validator.c`, `validate_dns_revServers` starts at line 443): it
checks the address with `inet_pton`, the port with a range from 0 to 65535, and
the domain with `valid_domain`; the server field also accepts a domain. The
charm's accepted set is a strict subset: always `true`, the CIDR prefix
required and non-zero, the server an IP address (not unspecified) with optional
`#port` from 1 to 65535, and a lowercase ASCII domain required. FTL's own
validator accepts prefix 0 (`src/config/validator.c` lines 529–535 reject
negative lengths and lengths above 32 for IPv4 or 128 for IPv6), but prefix 0 is
rejected by the charm because
dnsmasq's parser requires a prefix of at least 1 (`src/dnsmasq/option.c` lines
1169–1170 for IPv4 and 1255–1256 for IPv6), and FTL runs that syntax test in
`write_dnsmasq_config` before sending the PATCH response (`src/api/config.c`
line 838), returning 400 on failure. FTL stores the
strings exactly as sent: `src/config/toml_writer.c` sanitises only `dns.hosts`
(lines 113–117). The generated dnsmasq configuration
(`src/config/dnsmasq_config.c`, around lines 504–550) emits
`rev-server=<cidr>,<target>` and, when the entry has a domain,
`server=/<domain>/<target>`, so every query for that domain goes to that server;
it also emits `server=//<target>` unless `dns.domainNeeded` is set (lines
566–569), sending single-label names to the same server. Every entry emits
`server=//<target>` regardless of its domain; dnsmasq flags those servers with
`SERV_FOR_NODOTS` (`src/dnsmasq/option.c` lines 3132–3138) and sorts all such
servers into one group (`src/dnsmasq/domain-match.c` lines 536–540), so any of
the configured servers may answer any single-label query. Likewise, identical
domains sort together as one server group (`src/dnsmasq/domain-match.c` lines
542–549), so a domain configured on two networks may be answered by either
target for every client. When a forwarded domain equals `dns.domain.name`, the
generator stops marking that domain local around lines 643–668: it writes no
`local=/<domain>/`, so the unit forwards those names instead of answering
`NXDOMAIN`. This is the behaviour the conditional-forwarding option relies on,
and it does not require `local-domain` to be managed.

**Live-verified 2026-12-19 on a deployed unit (revision 1495):** the entry was
written out of band through the API (not through charm config), while the
unit's general upstream was set through the charm's `upstream-dns` option.
`PATCH /api/config` with
`dns.revServers = ["true,192.168.0.0/24,0.0.0.0,example.com"]` returned 200;
`pihole.toml` stored the entry verbatim; `dnsmasq.conf` emitted
`rev-server=192.168.0.0/24,0.0.0.0`, `server=/example.com/0.0.0.0`, and
`server=//0.0.0.0`; `FTL.log` recorded the dnsmasq-config restart with no
nameserver error. With `upstream-dns=1.1.1.1`, DNS still answered through the
general upstream; with `upstream-dns=192.0.2.1`, `example.com` and
`www.example.com` timed out. dnsmasq discards an IPv4 server of `0.0.0.0` at
startup (`src/dnsmasq/network.c` lines 1614–1620, "0.0.0.0 is nothing"), so the
stored entry is accepted and silently useless. The same out-of-band API check
with `true,192.168.0.0/24,::,example.com` returned 200, stored the entry
verbatim, and emitted `rev-server=192.168.0.0/24,::`,
`server=/example.com/::`, and `server=//::`; `FTL.log` recorded only the
dnsmasq-config restart. With `upstream-dns=1.1.1.1`, `example.org` and
`www.example.org` still answered through the general upstream while
`example.com` and `www.example.com` timed out; with `upstream-dns=192.0.2.1`,
`example.com` and `www.example.com` timed out. The charm rejects unspecified
server addresses (`0.0.0.0` and `::`); the cited dnsmasq source check is
IPv4-only.

### 7.2.11 `dhcp.hosts` is a restart-flagged JSON list of static DHCP hosts

**Source-verified 2026-12-20 against FTL tag v6.7:** `dhcp.hosts` is a
`CONF_JSON_STRING_ARRAY` defaulting to an empty array, validated by
`validate_array_no_newline`, and flagged `FLAG_RESTART_FTL`
(`src/config/config.c` lines 864–870). Its validator checks only that the value
is an array of strings without newline characters (`src/config/validator.c`
lines 810–854); FTL stores the strings verbatim (`src/config/toml_writer.c`
lines 113–119 sanitises only `dns.hosts`). A changed entry sets
`dnsmasq_changed`, runs `write_dnsmasq_config(..., true, ...)` before replying,
and restarts FTL with reason `dnsmasq config changed`
(`src/api/config.c` lines 809–811, 835–842). The generated dnsmasq
configuration emits `dhcp-host=<entry>` for each string, but only inside the
`if(conf->dhcp.active.v.b)` block (`src/config/dnsmasq_config.c` lines 681,
759–770): while DHCP is disabled the value is stored in `pihole.toml` and the
generated configuration carries no `dhcp-host` line.

dnsmasq parses `dhcp-host` in `src/dnsmasq/option.c` case `'G'` (lines
4009–4242): a colon-bearing token goes through `parse_hex` as a hardware
address (line 4125), an IPv4 address through `inet_pton` (line 4139), and a
duplicate IPv4 address is rejected while loading the configuration with
`duplicate dhcp-host IP address` (lines 4146–4157). The parser does not reject
unusable IPv4 classes there; FTL's array validator checks only the array shape
and newline characters, so rejecting the unspecified, multicast, loopback, and
limited broadcast (`255.255.255.255`) addresses is the charm's own usability
rule.

A third field is first tested as a lease time or control keyword: its trailing
`s`, `m`, `h`, `d`, or `w` (either case) is stripped, and if the remainder is
all digits the field sets a lease time and no hostname (lines 4164–4235).
`infinite` sets an infinite lease (lines 4202–4206), and `ignore` sets
`CONFIG_DISABLE` (lines 4207–4208). Otherwise the field reaches the hostname
branch and is checked with `legal_hostname` (`src/dnsmasq/util.c` lines
218–245, which accepts a leading digit and permits `-` and `_` after the first
character but only checks the first label when a dot is present); a field that
merely starts with a digit followed by a letter, such as `1a`, reaches that
branch and is accepted. `strip_hostname` splits at the first dot
(`src/dnsmasq/dhcp-common.c` lines 251–263); a single-label hostname therefore
has a NULL config domain, and the lease receives `get_domain(...)` as its
domain (`src/dnsmasq/domain.c` lines 245–253, `src/dnsmasq/rfc2131.c` lines
1713–1714) and forms `<hostname>.<domain>` (`src/dnsmasq/lease.c` lines
1062–1098). FTL writes `domain=<name>` only when `dns.domain.name` is non-empty
(`src/config/dnsmasq_config.c` around line 642); its default is `lan`
(`src/config/config.c` lines 607–613). A reservation with a short hostname
therefore gets whatever the unit holds in `dns.domain.name` (`lan` by default)
without the charm expanding the stored string; when `dns.domain.name` is empty,
FTL writes no `domain=` line.

The charm's accepted set is a strict subset of FTL plus dnsmasq: exactly a
six-octet hex MAC with one consistent colon or hyphen separator, canonicalised
to lowercase colons; an IPv4 address with the unspecified, multicast, loopback
and limited broadcast addresses rejected; an optional ASCII lowercase
single-label hostname with no dot (so the charm rejects underscores, wildcards,
hardware-type prefixes, other separators, dotted names, and the lease-time or
control forms `12`/`12h`/`12s`/`infinite`/`ignore`); and uniqueness by canonical
MAC, canonical IPv4, and lowercased hostname, which FTL's array validator does
not check. The charm rejects a repeated hostname because dnsmasq gives a name
to one client at a time, so one of the two clients would be left without a
name. The charm sends `<mac>,<ip>` or `<mac>,<ip>,<hostname>` in written order,
so the byte-for-byte read-back holds because FTL does not rewrite the list.

**Source-verified 2026-12-20 against FTL tag v6.7:** FTL emits no `dhcp-host=`
line unless `dhcp.active` is true (`src/config/dnsmasq_config.c` around line
681; the emission block is lines 759–770). dnsmasq skips a host entry whose
address is outside every range's subnet in `is_config_in_context`
(`src/dnsmasq/dhcp-common.c` around lines 361–366), which tests
`is_same_net(config->addr, context->start, context->netmask)` (line 362). A
reservation outside the pool's subnet is therefore not matched: the client gets
a dynamic lease and no name while the unit stays `active`. An address outside
the dynamic range but inside the subnet is still matched.

**Source-read 2026-12-20 against FTL tag v6.7 (not observed at runtime):** in
`lease_set_hostname` (`src/dnsmasq/lease.c` lines 1062–1154), a name arriving
with `auth` set — the configuration path passes `auth=1` in
`lease_update_from_configs` (line 271) and for `dhcp-host` names in
`src/dnsmasq/rfc2131.c` (lines 800–807, 1713–1714) — searches existing leases
for an equal hostname (lines 1101–1113) and calls `kill_name(lease_tmp)` on the
other lease (line 1136). `kill_name` blanks that lease's `hostname` and `fqdn`
(lines 1010–1030). A lease name therefore belongs to one client at a time and
moves to whichever client most recently requested or renewed its lease when
configured names collide. `lease_update_dns` (`src/dnsmasq/lease.c` lines
564–619) adds each lease's `fqdn` to the cache (lines 598–601) and, when
`OPT_DHCP_FQDN` is unset, also adds its bare `hostname` (lines 603–606); FTL
v6.7 writes no `dhcp-fqdn` line in `src/config/dnsmasq_config.c`, so a
reservation's bare hostname is also a DNS name dnsmasq answers. This is read
from the source, not observed at runtime.

**Live-verified 2026-12-20 on a deployed unit (revision 1495):** with
`dhcp.active = false`, a `PATCH /api/config` carrying the reservation list
returned 200 and `pihole.toml` stored it in order; changing the list restarted
FTL in place for `dnsmasq config changed` (`cli_pw` rotated, MainPID
unchanged); `[]` cleared the list; and an out-of-band value stayed in place
while the charm reported the `Active` note. FTL therefore does not refuse
`dhcp.hosts` while DHCP is disabled.

### 7.2.12 `dns.cnameRecords` is a restart-flagged JSON list of CNAME records

**Source-verified 2026-12-20 against FTL tag v6.7:** `dns.cnameRecords` is a
`CONF_JSON_STRING_ARRAY` defaulting to an empty array, validated by
`validate_dns_cnames`, and flagged `FLAG_RESTART_FTL`
(`src/config/config.c` lines 575–581). Changing it restarts FTL in place with
reason `dnsmasq config changed` through the API path that runs
`write_dnsmasq_config(..., true, ...)` before replying
(`src/api/config.c` lines 809–811, 835–842). FTL's validator checks only that
the value is an array of strings, splits each entry on commas, rejects empty
elements and fewer than two elements, and rejects newline characters
(`src/config/validator.c` lines 148–212); it does not validate names. FTL
stores the strings verbatim (`src/config/toml_writer.c` lines 113–119
sanitises only `dns.hosts`) and emits each entry verbatim as `cname=<entry>`
under the `User-defined custom CNAMEs` block (`src/config/dnsmasq_config.c`
lines 773–783).

dnsmasq parses `--cname` in `src/dnsmasq/option.c` case `LOPT_CNAME` (lines
4974–5024): the last field is a TTL only when there are at least three fields
and `atoi_check` accepts it as a whole number (numeric digits only, lines
748–770); in a two-field entry such as `web,300`, `300` is the target. The
target is the last field after any TTL is removed, and every earlier field is
an alias. Each name is canonicalised and checked, and a repeated alias is
refused with `duplicate CNAME` (lines 5006–5012); that check compares only
`daemon->cnames`, so a `dns.hosts` record whose name equals an alias does not
stop dnsmasq from starting. `dns.hosts` is written to `custom.list` under
`hostsdir` (`src/config/dnsmasq_config.c` line 343 and lines 1137–1205) and
inserted by `add_hosts_entry` (`src/dnsmasq/cache.c` lines 1339–1403), while
`cache_reload` adds configured CNAMEs first (`lines 1613–1626`) and
`cache_hash` keeps multiple entries for one name (`lines 329–359`). A
`dns.hosts` record is served only under the name as written: `read_hostsfile`
in `src/dnsmasq/cache.c` adds a domain-qualified version only when
`OPT_EXPAND` is set, a domain suffix exists and the name has no dot (lines
1509–1542); FTL writes `expand-hosts` only when `dns.expandHosts` is true
(`src/config/dnsmasq_config.c` lines 423–429), whose default is false
(`src/config/config.c` lines 513–518), and the charm never sets it. This
parser runs in the syntax test FTL performs before replying to a PATCH
(`src/api/config.c` line 838), so an invalid entry returns an error from FTL
rather than being applied. When a TTL is given it is stored on the CNAME and
copied to the cache record as `ttd` (`src/dnsmasq/cache.c` lines 1613–1620);
dnsmasq fills its default `local_ttl` only when the per-entry TTL is `-1`
(`src/dnsmasq/option.c` lines 6163–6169), so a given TTL overrides the value
otherwise used for local names. FTL writes no `local-ttl` line in
`src/config/dnsmasq_config.c`; dnsmasq zero-initialises `daemon`
(`src/dnsmasq/option.c` lines 5964–5965) and sets `local_ttl` only when
`--local-ttl` is parsed (line 3551), so a CNAME without a TTL is served with
TTL zero. The [dnsmasq manual](https://thekelleys.org.uk/dnsmasq/docs/dnsmasq-man.html)'s
`--cname` entry defines `<TTL>` as a positive integer and says that when given
it overrides the default, which is zero or `--local-ttl`. dnsmasq also detects
CNAME loops at startup and aborts with
`CNAME loop involving ...` (`src/dnsmasq/option.c` lines 6179–6195).

The charm's accepted set is a strict subset of dnsmasq: one alias per entry
with an optional TTL, validated DNS names, no repeated alias, no alias loop,
and no alias equal to a managed `local-dns-records` or `dhcp-reservations`
hostname. dnsmasq accepts multiple aliases in one entry (every field before the
target and TTL), does not validate that the target exists, and does not reject
an alias equal to a hosts record; the charm rejects the shadowing alias because
dnsmasq answers the alias instead of the managed address record. In
`answer_request` (`src/dnsmasq/rfc1035.c` lines 1719–1772), a configured CNAME
(`F_CONFIG`) sets the query answered (`lines 1753–1754`), adds the CNAME
record, and replaces the query name with its target (`line 1771`); the target
address is then looked up in the cache (`lines 2044–2148`) or local synthetic
names (`lines 2150–2157`), so dnsmasq answers the alias itself and never
forwards the target query. dnsmasq also accepts a TTL of 0 (`atoi_check` in
`src/dnsmasq/option.c` lines 764–770 accepts digits including zero, and
`LOPT_CNAME` accepts it at lines 4989–4990 and stores it at line 5018), names
containing `_` (`check_name` in `src/dnsmasq/util.c` lines 139–212 accepts
printable characters), and names starting with `*`. `cache.c` line 1615 tests
`a->alias[1] != '*'` before adding a configured CNAME to the cache: that checks
the second character, not whether the alias starts with `*`, so an alias such
as `*.example.com` is still added to the cache under its literal name. Only the
authoritative-zone reply path tests the first character
(`a->alias[0] == '*'`, `src/dnsmasq/auth.c` lines 536–555), not
`answer_request` for the local resolver. The charm does not check that the
target exists, because it may be a DHCP client name; a warning channel for a
missing target does not exist.

### 7.3 `snap-check` exit codes

Semantic, per `bin/snap-check:39,55,92,97,141`:

- `0` — OK
- `1` — config error (a required plug is disconnected, or the web API is
  reachable without a password — only `network-bind` is required and
  auto-connected, so the plug trigger is unreachable for this charm)
- `2` — runtime error (port conflict)

It checks plugs, ports 53/80/67/546, and AppArmor denials.

**The wiki documents no exit codes at all** — see §9. Pin this behaviour with an
integration test rather than trusting it silently.

Subcommands the launcher rejects with exit 1 (`launcher-pihole.sh:53-62`): `-up`,
`updatePihole`, `updatechecker`, `uninstall`, `checkout`. `-r`/`repair`
redirects to `snap-setup`.

Without root, only `""`, `-h`, `--help`, `help`, `-v`, `--version`, `version`,
`status`, `-q`, `query`, `snap-check` are allowed.

---

## 8. Host state the snap cannot manage

### 8.1 systemd-resolved and port 53

**Entirely the charm's job.** Strict confinement prevents the snap from writing to
`/etc/systemd/`. The snap's own architecture docs state it plainly: *"A strictly
confined snap cannot safely stop host services such as systemd-resolved or
dnsmasq to free port 53. For that reason, the Pi-hole daemon is installed
disabled."*

```
mkdir -p /etc/systemd/resolved.conf.d
printf '[Resolve]\nDNS=127.0.0.1\nDNSStubListener=no\n' \
  > /etc/systemd/resolved.conf.d/pihole.conf
systemctl restart systemd-resolved
```

`bin/snap-check:86-92` detects the conflict (`127.0.0.53:53`) and prints exactly
this remediation with exit 2.

### 8.2 The snap's `remove` hook cannot undo it

`snap/hooks/remove` reads, in full:

> *"Strict confinement prevents the snap from modifying host systemd settings or
> drop-ins due to AppArmor write/delete restrictions (though it can read the
> file, so the check passes). We cannot delete the drop-in conf ourselves, nor
> can we restart systemd-resolved. Instead, we print a warning and provide
> instructions for the operator."*

It only prints:

```
sudo sh -c 'rm -f /etc/systemd/resolved.conf.d/pihole.conf && systemctl restart systemd-resolved'
```

**Therefore the charm's `remove` handler is the only thing standing between an
operator and a machine with no DNS at all.** This single fact drives the status
strategy in [ADR-0005](adr/0005-status-semantics-and-failure-handling.md): a unit
in error state needs `--force` to remove, and `--force` skips the cleanup.

---

## 9. Where the official docs are wrong or absent

The wiki contradicts itself and observed behaviour. Recorded here so the charm's
choices are traceable.

| Topic | Conflict | Resolution |
|---|---|---|
| DHCP pool keys | `Reference: native-configuration` → `ftl.dhcp.start/end/router`. `How-to: configure-DHCP` → `ftl.dhcp.ipv4.range.start/end/router`. **Both cannot be right.** | **Resolved 2026-09-22** (spike): the flat set (`dhcp.start`, `dhcp.end`, `dhcp.router`, `dhcp.netmask`) lands in `pihole.toml`; the nested scheme is rejected by the configure hook (exit 1, transaction rolled back). See [ADR-0006 §2.9](adr/0006-configuration-surface.md). |
| Admin password | Operator runbook: *"Do not use `snap set` to change web passwords."* `Reference: native-configuration` documents `ftl.webserver.api.password` as an ordinary settable key **with no warning**. | Follow the runbook. See [ADR-0007](adr/0007-admin-password-handling.md). |
| `snap-check` exit codes | **Not documented anywhere in the wiki.** | Use the source-verified codes in §7.3 and pin them with a test. |
| Metrics / Prometheus | **No mention anywhere** in 25 wiki pages — no exporter, no `/metrics`, no observability integration. | Nothing exists to wire up. See [ADR-0008](adr/0008-cos-integration.md). |
| Content slots for logs | — | **Corrected 2026-09-18:** verified by grep on the pre-PR-18 snapcraft that there was no `slots:` key, which made `COSAgentProvider(log_slots=...)` impossible — and note that "forward by path" was never a real mechanism: cos_agent v0 has no path-based forwarding at all (ADR-0008 §1.2). Upstream PR #18 added a read-only `logs` content slot; it is present in the pinned revisions (1417/1415) and connected live. |

Also documented by the snap project as a self-declared weakness: the v5→v6 config
migration *"has not been fully tested for this snap workflow."* Do not automate
on top of it.

---

## 10. Readiness is not the same as active

`launcher-ftl.sh:67-121`: on first boot, if `gravity.db` is missing, the launcher
runs `pihole -g` synchronously to create the schema, inserts the default adlist,
then **forks a background child** that waits up to 90s for FTL to answer DNS
(`dig @127.0.0.1 . NS`) before downloading the list.

So `pihole-ftl` reports `active` long before blocking works. **The charm must not
go `active/idle` on `snap services` output.** Gate on `pihole api dns/blocking`
responding, and optionally on `gravity.db` exceeding a sane size.

---

## 11. Required install sequence

1. Free port 53 (systemd-resolved drop-in) — **charm's job**, §8.1.
2. `snap install pihole-by-rajannpatel`.
3. `snap connect` the manual plugs that apply.
4. `snap alias`, or commit to the fully qualified command name.
5. Apply config: `snap set ftl.*` for reachable keys, a fallback for the rest.
6. `snap start --enable pihole-by-rajannpatel.pihole-ftl`.
7. Poll readiness via the HTTP API, not via systemd.

**The charm deliberately swaps steps 1 and 2.** This list is what the snap's own
documentation prescribes, and it is recorded here unchanged because that is what
this file is for. But the *binding* constraint is §2.1's — port 53 must be free
before the **daemon starts**, and `install-mode: disable` means installing does not
start it. So the charm installs first, which keeps the host's resolver working
during the store fetch and means a store failure cannot strand a machine with
`DNSStubListener=no` and no Pi-hole. See
[ADR-0005 §2.9](adr/0005-status-semantics-and-failure-handling.md).

---

## 12. Blocklists are not declarative

Adlists live in the `adlist` table of `gravity.db`, not in config. The launcher
seeds Steven Black's list on first boot with `INSERT OR IGNORE`
(`launcher-ftl.sh:67-79`). Managing them requires the v6 HTTP API (`/api/lists`)
or `pihole-FTL sqlite3` plus `pihole -g`. Neither is idempotent or transactional.
Deferred — see [BACKLOG.md](BACKLOG.md).
