---
name: pihole-snap
description: >-
  Use for anything touching the pihole-by-rajannpatel snap — snap set / snap get
  keys, snap connect plugs, snap services, pihole CLI subcommands, ports,
  pihole.toml, gravity.db, $SNAP_DATA paths, systemd-resolved port 53 conflicts,
  readiness checks, or DHCP. Read this BEFORE writing any code that shells out
  to snap or pihole, because several of those commands return exit 0 without
  doing anything.
metadata:
  verified: "2026-10-04"
  method: "installed on Ubuntu 24.04 / snapd 2.76.1, squashfs inspected, runtime-verified; re-verified against revisions 1417/1415 on 2026-09-18"
---

# The `pihole-by-rajannpatel` snap

Everything here was verified by installing the snap, running it, and inspecting
the squashfs — not inferred from docs. Where something was not verified it says
**NOT VERIFIED**. Treat that distinction as load-bearing.

Source repo is available as the `snap-pi-hole` reference
(`rajannpatel/snap-pi-hole`). Read `snap/snapcraft.yaml`, `meta/hooks/configure`,
`bin/launcher-ftl`, `bin/launcher-pihole`, `bin/snap-check`, and
`bin/pihole-config.sh` when this file is not specific enough.

## Identity

| | |
|---|---|
| Name | `pihole-by-rajannpatel` |
| snap-id | `2jrR40wTkMgV4rH1ixNcpRNYCINMDe6t` |
| Publisher | `rajannpatel` — **unproven**, not a verified publisher |
| License | MIT |
| Confinement | `strict` |
| Grade | `stable` |
| Base | **`core26`** |
| Epoch | `0` |
| Channels | **only `latest/stable` and `latest/edge`**. No candidate, no beta, no tracks. |
| Architectures | amd64, arm64, armhf, ppc64el, s390x, riscv64 |
| Packages | Pi-hole **v6** — Core v6.4.3, Web v6.6, FTL v6.7 |

Consequences for the charm:

- **There is no version line to pin.** `--channel` buys you nothing beyond
  stable/edge. Reproducibility requires pinning `--revision`, which then never
  gets security updates automatically. Surface this trade-off explicitly.
- **The charm pins store revisions per architecture** (ADR-0010): the map is
  `SNAP_REVISIONS` in `src/pihole_state.py`, bumped automatically
  (ADR-0012) — read it there, never copy the numbers here. This skill records
  snap *behaviour*, which revision pins do not change.
- The snap is explicitly **unofficial**: *"The Pi-hole project maintainers do not
  yet support snap-based installations"*.
- `base: core26` means snapd must be able to fetch `core26`. Verified on Ubuntu
  24.04 + snapd 2.76.1. **NOT VERIFIED** on 22.04/20.04 or older snapd.

## Services

```
Service                             Startup   Current   Notes
pihole-by-rajannpatel.gravity-sync  enabled   inactive  timer-activated
pihole-by-rajannpatel.pihole-ftl    disabled  inactive  -
```

### `pihole-ftl`

- `Type=simple`, `Restart=on-failure`, `TimeoutStopSec=60s`.
- **`install-mode: disable`** — it does **not** start after installation. This is
  deliberate, so the operator can free port 53 and review plugs first. The charm
  must explicitly `snap start --enable pihole-by-rajannpatel.pihole-ftl`.
- `refresh-mode: endure` — survives `snap refresh`, so DNS does not drop during
  a refresh.
- Unit name: `snap.pihole-by-rajannpatel.pihole-ftl.service`.

### `gravity-sync`

- `Type=oneshot`, driven by `snap.pihole-by-rajannpatel.gravity-sync.timer`
  (`OnCalendar=Sun *-*-* 04:25`, from `--timer="sun,03:00~05:00"`).
- **Enabled by default.**
- **The schedule is not configurable through the snap.** The configure hook
  rejects any `timer.*` key and aborts the whole transaction
  (`meta/hooks/configure:137-192`). Changing it requires a host-side systemd
  drop-in that the charm must write itself:
  `/etc/systemd/system/snap.pihole-by-rajannpatel.gravity-sync.timer.d/override.conf`.

## Interfaces

Auto-connected on install — enough to serve DNS and the web UI with no
intervention:

`network`, `network-bind`, `network-observe`, `shared-memory` (private)

**Require manual `snap connect`:**

| Plug | Buys you |
|---|---|
| `network-control` | DHCP server mode |
| `firewall-control` | DHCP server mode |
| `system-observe` | per-process DNS attribution (`/proc/<pid>/comm`) |
| `time-control` | NTP client (`ntp.sync`, needs CAP_SYS_TIME) |
| `process-control` | `misc.nice` (needs CAP_SYS_NICE) |
| `hardware-observe` | hardware info on the diagnostics page |
| `mount-observe` | filesystem info on the diagnostics page |

Verified empirically: without `time-control`, `process-control`, and
`system-observe`, `FTL.log` emits `CAP_SYS_TIME required`, `CAP_SYS_NICE
required`, and `Could not fopen("/proc/<pid>/comm")` warnings, plus AppArmor
`DENIED` lines in `dmesg`. Connecting those three and restarting makes all of
them disappear — **on a VM**. In an LXD container `process-control` does not
deliver `CAP_SYS_NICE` (re-verified 2026-12-02), and `dmesg` is not readable
from the unit at all. The charm therefore holds `misc.nice = -999` and
`ntp.sync.active = false`, and does not request `time-control` or
`process-control` (ADR-0006 §2.3). `UNCONDITIONAL_PLUGS` in
`src/pihole_state.py` is the list it does request.

`snap connect` is idempotent — reconnecting an already-connected plug is a no-op,
so it is safe to run on every reconcile:

```
snap connect pihole-by-rajannpatel:network-control
snap connect pihole-by-rajannpatel:firewall-control
snap connect pihole-by-rajannpatel:system-observe
snap connect pihole-by-rajannpatel:hardware-observe
snap connect pihole-by-rajannpatel:mount-observe
```

## Configuration: `snap set`

The snap proxies snapd config to `pihole-FTL --config`. Every FTL key is exposed
as `ftl.<upstream.key>`, written into `pihole.toml`, and FTL is restarted **only
if the value actually changed** (`meta/hooks/configure:263-267`).

Idempotency verified by PID: setting the same value twice does not restart.
Safe to apply on every `config-changed`.

`snap get` returns `has no configuration` until the daemon has started once;
`bin/config-sync` then syncs every `pihole.toml` key into snapd state.

### Trap 1: many FTL keys are unreachable via `snap set`

snapd validates option names with
`^(?:[a-z0-9]+-?)*[a-z](?:-?[a-z0-9])*$`
([snapd `overlord/configstate/config/helpers.go`](https://github.com/canonical/snapd/blob/master/overlord/configstate/config/helpers.go)),
which **rejects camelCase, uppercase, and underscores**. FTL v6 uses both freely.
This is a snapd limitation, not a snap bug, and there is **no workaround through
`snap set`** — the keys cannot even be *read*.

```
$ snap set pihole-by-rajannpatel ftl.dns.listeningMode=LISTEN_ALL
error: ... (invalid option name: "listeningMode")
```

Notable unreachable keys:

- **`dns.listeningMode`** — the worst one. Default is `LOCAL`; a Pi-hole
  serving a network needs `ALL`. **The charm's primary use case cannot be
  configured declaratively.** The accepted values are `LOCAL`, `SINGLE`,
  `BIND`, `ALL`, `NONE` — *not* the `LISTEN_LOCAL`/`LISTEN_ALL` spellings the
  wiki uses (verified 2026-09-22: `pihole-FTL --config dns.listeningMode
  LISTEN_ALL` is rejected as invalid).
- `dns.queryLogging`, `dns.blockTTL`, `dns.revServers`, `dns.cnameRecords`,
  `dns.hostRecord`, `dns.bogusPriv`, `dns.domainNeeded`, `dns.expandHosts`,
  `dns.rateLimit.count`, `dns.rateLimit.interval`,
  `dns.reply.host.IPv4`/`IPv6`, `dns.specialDomains.*`
- `dhcp.leaseTime`, `dhcp.rapidCommit`, `dhcp.multiDNS`,
  `dhcp.ignoreUnknownClients`
- all of `resolver.*` (`resolveIPv4`, `resolveIPv6`, `macNames`, `networkNames`,
  `refreshNames`)
- `database.maxDBdays`, `database.DBinterval`, `database.useWAL`
- `webserver.api.max_sessions`, `webserver.api.totp_secret`,
  `webserver.api.allow_destructive`, `webserver.serve_all`
- `misc.etc_dnsmasq_d`, `misc.dnsmasq_lines`, `misc.extraLogging`,
  `misc.readOnly`, `misc.delay_startup`

Reachable keys that cover the essentials:

`dns.upstreams`, `dns.port`, `dns.interface`, `dns.hosts`, `dns.domain.name`,
`dns.cache.size`, `dns.blocking.active`, `dns.blocking.mode`,
`dhcp.active`, `dhcp.start`, `dhcp.end`, `dhcp.router`, `dhcp.netmask`,
`dhcp.ipv6`, `dhcp.logging`, `dhcp.hosts`,
`webserver.port`, `webserver.domain`, `webserver.acl`, `webserver.threads`,
`webserver.api.password`, `webserver.api.pwhash`, `webserver.tls.cert`,
`webserver.session.timeout`, `ntp.*`, `misc.privacylevel`, `files.log.*`

**Design consequence.** `snap set` cannot be the charm's config mechanism — not
even with a fallback: the unreachable set includes `dns.listeningMode`, the
primary use case. The charm applies configuration through the FTL HTTP API
instead (`PATCH /api/config`, ADR-0004/0009), which never passes through snapd's
option-name validation and lands the whole config object atomically. The regex
fact above stays load-bearing for anything that does shell out to `snap set`.

### Trap 2: `ftl.dns.dnssec` is a silent no-op

```
$ snap set pihole-by-rajannpatel ftl.dns.dnssec=true   # exit 0, no warning
$ grep dnssec .../pihole.toml                          # dnssec = false — UNCHANGED
```

The configure hook migrates `dns.dnssec` to `dns.dnssec_enabled`
(`meta/hooks/configure:212-214`), but FTL v6.7 still reads `dns.dnssec`, and
`dnssec_enabled` is not a valid snapd option name (underscore). The value is
dropped and `snap set` reports success.

**Generalise this: the exit code of `snap set` is not evidence.** Always read
back — either `pihole.toml` or the snapd state.

### Trap 3: DHCP keys have a mandatory order

```
$ snap set ... ftl.dhcp.active=true            # with empty pool
error: ... (run hook "configure": Error applying ftl.dhcp.active=true)
        # underlying: pihole-FTL --config dhcp.active true
        #   -> "DHCP start address is not valid" (exit 3)
```

Write `dhcp.start`, `dhcp.end`, `dhcp.router`, `dhcp.netmask` **before**
`dhcp.active`. And if
the bind on port 67 fails, FTL does not degrade — it crash-loops via
`Restart=on-failure`.

**VERIFIED 2026-09-22** (Stage 7 spike): DHCP works end-to-end under strict
confinement. On a scratch LXD container with port 67 free, `network-control` +
`firewall-control` connected, `dns.listeningMode=ALL`, and a pool matching the
interface's subnet, FTL bound `0.0.0.0:67` with no AppArmor denial and no
crash-loop, and a client on a dedicated LXD bridge (dnsmasq disabled) received a
lease from FTL. The earlier `EADDRINUSE` was LXD's host dnsmasq on `lxdbr0:67` —
a port conflict, not confinement.

Further findings from the same spike:

- **The serving interface needs an address in the pool's subnet.** Unaddressed,
  FTL logs `dnsmasq: no address range available for DHCP request via <iface>`
  and clients fall back to link-local.
- **`snap set` cannot move the pool in place** — each single-key change creates
  an invalid intermediate range and the transaction aborts (the error message
  lies: "DHCP router address should not be within DHCP range"). Sequence:
  `active=false` → pool → `active=true`, each restarting FTL (~60s).
- **The HTTP API applies the pool atomically** — one `PATCH /api/config` with
  the whole `dhcp` object lands with no intermediate state. The charm applies
  config through the API, so Stage 7 needs no disable/enable dance; the
  mandatory order still applies to the first enable.

### Admin password

Declarative:

```
snap set pihole-by-rajannpatel ftl.webserver.api.password='<plaintext>'
```

FTL hashes it into `webserver.api.pwhash` (`$BALLOON-SHA256$...`) and restarts.

**But the plaintext persists in snapd state** — `GET /v2/snaps/.../conf` returns
it verbatim. Anyone with snapd access can read it. Options:

1. Read the password from a Juju secret, apply it, then
   `snap unset pihole-by-rajannpatel ftl.webserver.api.password` since the hash
   is already in the TOML. **NOT VERIFIED**: whether the unset triggers a pwhash
   reset. Prove it before relying on it.
2. Use the imperative path instead:
   `pihole-by-rajannpatel.pihole setpassword '<pw>'` → `[✓] New password set`.
   Verified to rewrite `pwhash`; the new hash propagates into snapd state on the
   next daemon start.

### Blocklists / adlists are not declarative

They live in the `adlist` table of `gravity.db`, not in config. The launcher
seeds Steven Black's list on first boot with `INSERT OR IGNORE`
(`bin/launcher-ftl:67-79`). Managing them requires the v6 HTTP API
(`/api/lists`) or `pihole-FTL sqlite3` plus `pihole -g`. Neither is idempotent or
transactional — design the reconcile step defensively.

## Ports

Verified with `ss -tulpn`:

| Port | Use | Notes |
|---|---|---|
| 53 tcp+udp | DNS | `ftl.dns.port` |
| 80 tcp | admin UI + API | default `webserver.port = "80o,443os,[::]:80o,[::]:443os"`; the `o` suffix means *optional* — it does not fail if taken |
| 443 tcp | HTTPS | self-signed: the launcher generates `tls.pem` on first boot (PR #15; verified in the 1400/1398 pins, re-verified unchanged in 1417/1415 on 2026-09-18); `webserver.tls.cert` overrides |
| **123 udp** | **NTP server — active by default** | `ntp.ipv4.active` / `ntp.ipv6.active` default `true`. Unexpected attack surface. Both keys are reachable, so the charm should either open it deliberately or set them `false`. |
| 67 udp | DHCP | only when `dhcp.active=true`. DHCPv6 (547/udp) is not enabled by this charm — it manages no `dhcp.ipv6` key. |
| 4711 | **not used** | that was FTL v5's telnet API. v6 serves the API over HTTP on `webserver.port`. |

## Content slot: `logs`

The snap exposes a read-only `logs` content slot (PR #18, published in revisions
1417/1415):

```yaml
slots:
  logs:
    interface: content
    source:
      read:
        - $SNAP_COMMON/var/log/pihole
```

The charm uses it as `log_slots=["pihole-by-rajannpatel:logs"]` in
`COSAgentProvider` so the `opentelemetry-collector` subordinate can tail the
snap's log files and forward them to Loki. Full detail in ADR-0008 §1.2
(`docs/adr/0008-cos-integration.md`).

## Paths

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

**`$SNAP_DATA` is versioned per revision** (`current` → `1348`). snapd copies the
tree on refresh. Never hardcode the revision number.

FTL runs **as root** inside the sandbox, not as a `pihole` user.

## Commands

The declared alias `pihole` **does not auto-register** — that needs a store
assertion this snap does not have. `snap aliases | grep pihole` is empty after
install. Use the fully qualified name `pihole-by-rajannpatel.pihole`, or run
`snap alias pihole-by-rajannpatel.pihole pihole` during install.

Apps: `pihole`, `pihole-ftl` (daemon), `snap-check`, `snap-setup`, `snap-debug`,
`sqlite3`, `gravity-sync`.

### Commands that lie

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

### v6 equivalents (verified)

| Intent | Correct v6 command |
|---|---|
| Set password | `snap set ... ftl.webserver.api.password='<pw>'` or `pihole setpassword '<pw>'` |
| Restart DNS | `snap restart pihole-by-rajannpatel.pihole-ftl` |
| Reload lists + flush cache | `pihole-by-rajannpatel.pihole reloaddns` |
| Reload lists, keep cache | `pihole-by-rajannpatel.pihole reloadlists` |
| Status | `pihole-by-rajannpatel.pihole status` |
| Update gravity | `pihole-by-rajannpatel.pihole -g` |
| Health check | `pihole-by-rajannpatel.pihole snap-check` |
| Query the API | `pihole-by-rajannpatel.pihole api <endpoint>` → JSON |

`pihole api dns/blocking` → `{"blocking":"enabled","timer":null,"took":...}` is
the best signal available for charm status.

`snap-check` has **semantic exit codes** (`bin/snap-check:39,55,92,97,141`):

- `0` — OK
- `1` — config error (a required plug is disconnected)
- `2` — runtime error (port conflict)

It checks plugs, ports 53/80/67/546, and AppArmor denials. Use it in
`collect_unit_status`.

Subcommands the launcher intercepts and rejects with exit 1
(`bin/launcher-pihole:53-62`): `-up`, `updatePihole`, `updatechecker`,
`uninstall`, `checkout`. `-r`/`repair` redirects to `snap-setup`.

Without root, only `""`, `-h`, `--help`, `help`, `-v`, `--version`, `version`,
`status`, `-q`, `query`, `snap-check` are allowed.

## systemd-resolved and port 53

**The snap cannot handle this. It is entirely the charm's job.** Strict
confinement prevents the snap from writing to `/etc/systemd/`.

```
mkdir -p /etc/systemd/resolved.conf.d
printf '[Resolve]\nDNS=127.0.0.1\nDNSStubListener=no\n' \
  > /etc/systemd/resolved.conf.d/pihole.conf
systemctl restart systemd-resolved
```

`bin/snap-check:86-92` detects the conflict (`127.0.0.53:53`) and prints exactly
this remediation with exit 2.

**And the charm must undo it on removal.** `bin/launcher-pihole:40-48` warns that
*"snap confinement cannot restore it during removal"*. Delete the drop-in in the
`remove` hook and restart `systemd-resolved`.

The launcher **no longer pre-flight-checks port 53** (`bin/launcher-ftl:20-24`):
*"If port 53 is occupied, FTL will log a clear EADDRINUSE error and crash."*
Combined with `Restart=on-failure`, that is an indefinite crash loop. **Check the
port before starting** — `snap-check` returning 2 is the cheapest way.

## Readiness is not the same as active

`bin/launcher-ftl:67-121`: on first boot, if `gravity.db` is missing, the
launcher runs `pihole -g` synchronously to create the schema, inserts the default
adlist, then **forks a background child** that waits up to 90s for FTL to answer
DNS (`dig @127.0.0.1 . NS`) before downloading the list.

So `pihole-ftl` is `active` long before blocking works. The charm must not go
`active/idle` on `snap services` output. Gate on `pihole api dns/blocking`
responding, and optionally on `gravity.db` exceeding a sane size.

## Required install sequence

1. Free port 53 (systemd-resolved drop-in).
2. `snap install pihole-by-rajannpatel`.
3. `snap connect` the manual plugs that apply.
4. `snap alias`, or commit to the fully qualified command name.
5. Apply config through the FTL HTTP API (`PATCH /api/config`) with read-back —
   not `snap set`, which cannot reach the camelCase keys (Trap 1). (Nothing is
   *required* before the first start any more: the webserver self-signs and
   serves from boot — PR #15.)
6. `snap start --enable pihole-by-rajannpatel.pihole-ftl`.
7. Poll readiness via the HTTP API, not via systemd.

## Known snap bug worth remembering

`bin/snap-check:106` suggests `snap set <snap> webserver.port=8080` — **missing
the `ftl.` prefix**. The configure hook only reads the `ftl` and `timer`
namespaces (`configure:137,223`), so that command is accepted into snapd state
and does nothing. Always use `ftl.webserver.port`.
*(Verified by code inspection, not at runtime.)*

## Additional constraints the code implements

These are documented in full in `docs/snap-constraints.md`; the charm's code
already handles them:

- **§4.3 — Array values via API are JSON arrays, not CSV.** `dns.upstreams` sent
  through `PATCH /api/config` must be a JSON array (`["1.1.1.1","9.9.9.9"]`),
  not a comma-separated string.
- **§7.2.1 — `pihole api` is GET-only.** The `pihole api <endpoint>` subcommand
  only does GET; it cannot apply config. The charm uses the FTL HTTP API client
  (`src/ftl_api.py`) for writes.
- **§7.2.5 — `pihole setpassword` reports success ~1s before FTL reloads the
  hash.** There is a settle window where a `401` is not a verdict. `ftl_api.py`
  models this with a bounded retry loop.
- **§7.2.6 — Once a password is set, readiness requires an authenticated
  session.** The API readiness check must carry a valid session ID; anonymous
  requests are rejected.
- **§7.2.7 — `snap unset` does not revert to the factory default.** Unsetting a
  key leaves the last-written value in `pihole.toml`; there is no "reset to
  default" through snapd.
- **§7.2.8 — A `cli_pw` session cannot modify config.** The local CLI password
  grants read-only access. `SetFtlConfig` carries the admin password for writes.
