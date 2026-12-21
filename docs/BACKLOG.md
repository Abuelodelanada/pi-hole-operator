# Backlog

Open research questions, feature ideas, and deferred work. When an item here
matures into a concrete design choice, it graduates to an ADR.

Blocking spikes are **not** here — they live in the ADR that needs them and are
listed in [roadmap.md](roadmap.md#open-spikes).

## Research

- **Does the snap work on Ubuntu 22.04?** The snap is `base: core26`, now verified
  on 24.04 and 26.04. Whether snapd on 22.04 can fetch `core26` is unknown. Only
  relevant if a 22.04 platform is ever requested. (ADR-0002)
- **snapd's bootstrap mount of the `snapd` snap fails in a Juju-created 26.04 LXD
  container.** A kernel squashfs mount is attempted and fails for lack of loop
  devices, with no fallback to `snapfuse` — even though `/usr/bin/snapfuse` is
  present and snapd uses it happily for every *later* mount. A plain
  `lxc launch ubuntu:26.04` is unaffected because it ships the `snapd` snap
  pre-seeded. Forced integration tests and manual deployments onto LXD VMs. **Worth
  reporting to snapd**; check whether it is already tracked first. Open question:
  why the fallback applies to later mounts but not the bootstrap one.
  (ADR-0002 §2.2.2) — **RESOLVED 2026-09-23**: the defect was fixed in the snapd
  snap (rev 27591 → 27738, package version unchanged `2.76.3+ubuntu26.04`); the
  bootstrap mount now falls back to `fuse.snapfuse`. Verified on a fresh container
  from the `juju/ubuntu@26.04/amd64` image (no `snapd` seeded, no `/dev/loop*`):
  `snap install hello-world` succeeds. Nothing to report upstream — it was fixed
  before we filed it. The integration suite now runs in LXD containers
  (2026-09-23); the DHCP servable test (port 67) is the first thing to prove
  there.
- **Is `cos_agent` migrating to PyPI?** The library is Charmhub-hosted and
  Charmhub library hosting is being retired, but no PyPI replacement exists and no
  migration has been announced. Re-check the interface library index periodically
  rather than assuming. If Charmhub freezes updates first, we inherit whatever
  version we last fetched. (ADR-0008)
- **Config drift caused by the admin UI.** An operator editing a value in the web
  UI writes `pihole.toml` directly; the charm overwrites it on the next reconcile.
  Correct convergence, but it will surprise people. **Now cheap to surface** as an
  `ActiveStatus` message, since `GET /api/config` returns the whole tree in one
  request. (ADR-0004 §7)
- **CHAOS TXT API discovery.** The `pihole api` wrapper locates the API with
  `dig +short -p <dns.port> chaos txt local.api.ftl @127.0.0.1` rather than assuming
  a port. **The recorded trigger has fired** (2026-09-05): the charm stopped
  managing `webserver.port`, so `API_ORIGIN` now assumes the snap's stock port 80
  without observing it. Either adopt discovery, or keep `webserver.port` as an
  observed fact so a moved port produces a status that names the real remedy.
  (ADR-0004 §5.1)
- **`webserver.acl` as defence in depth.** Restricting the API to known addresses
  would harden a deployment beyond merely requiring a password — but a restrictive
  ACL also blocks the admin UI the operator wants to reach. Needs a design that
  separates "who may read the UI" from "who may write config", possibly driven by a
  Juju space rather than a config option. (ADR-0007 §4.1)
- **Kebab-case aliases as an upstream contribution.** The snap's configure hook
  could expose kebab-case aliases mapping to camelCase FTL keys, eliminating the
  66-key gap. **No longer on our critical path**, since `PATCH /api/config` covers
  every key (ADR-0004), but still a worthwhile upstream improvement. (ADR-0004)
- **Balloon-hash comparison for password idempotency.** Whether comparing intent
  against the stored `pwhash` is worth writing security-sensitive crypto code in a
  charm, versus applying `setpassword` unconditionally. (ADR-0007)
- **Is there a canonical DNS-as-a-service interface?** Check
  `charm-relation-interfaces` before inventing one. Today there is none, so
  exposing Pi-hole as a resolver to other charms has no standard shape. (ADR-0006)

## Features

Ordered by estimated value — user impact against implementation risk.

1. **Blocklist / adlist management** — the most visible Pi-hole feature and the
   most likely source of user disappointment in the first release. Adlists live in
   the `adlist` table of `gravity.db`, not in config; the launcher seeds Steven
   Black's list with `INSERT OR IGNORE`. Managing them needs the v6 HTTP API
   (`/api/lists`) or `pihole-FTL sqlite3` plus `pihole -g`. **Neither is idempotent
   or transactional**, which is why it is deferred rather than scheduled: we will
   not add a permanent config option whose reconcile step is unproven. Needs a
   proven idempotent design first. (ADR-0006)
2. **Pi-hole-specific metrics via an exporter** — **DECIDED 2026-12-03**: the
   deferral's premises expired upstream, ADR-0008 §2.2 was amended to choose
   the community exporter, and the work graduated to
   [Stage 6](roadmap.md#stage-6--metrics), now open. (ADR-0008)
3. **Upstream resolver relation** — would let Pi-hole learn a recursive resolver's
   address instead of the operator copying it by hand. **Blocked on two things that
   do not exist** (checked 2026-08-08): there is no `unbound` charm on Charmhub, and
   `charm-relation-interfaces` has no resolver-discovery interface — `dns_record` is
   for *creating* DNS records, a different concern. Trigger: a recursive-resolver
   charm exists **and** an interface is standardised. Decide relation-versus-config
   precedence explicitly at that point. (ADR-0006 §2.4)
4. **Prometheus alert rules** — follows metrics; inert without them. (ADR-0008)
5. **A logs-driven Grafana dashboard** — feasible without metrics, but most
   Pi-hole dashboards people expect are metric-based, so the value is limited.
   (ADR-0008)
6. **Peer relation** — needed only if units must agree on something: a
   leader-elected password, or a coordinated gravity refresh. Note `leader_elected`
   is already in the reconciler's event list, so the wiring cost is small.
7. **TOTP / 2FA** (`webserver.api.totp_secret`) — unreachable via `snap set` and
   **write-only**, so it can never be reconciled. Would have to be an action.
   (ADR-0007)
8. **Password rotation on a schedule** via `secret_rotate` — non-deferrable, so it
   needs its own handler. (ADR-0007)
9. **`app_pwhash`** for non-2FA-aware API clients. No demand yet. (ADR-0007)
10. **Local DNS naming options** — remaining follow-up configuration for the
    local DNS domain: an extra-dnsmasq-lines escape hatch. DHCP hostname
    reservations and local CNAMEs landed separately as `dhcp-reservations`
    and `local-cnames` (ADR-0006 §2.15, §2.16). Deferred rather than added
    alongside `local-domain`, which is the input it still needs. **Trigger:**
    [Abuelodelanada/pi-hole-operator#20](https://github.com/Abuelodelanada/pi-hole-operator/issues/20)
    (`local-domain`) has landed. (ADR-0006 §2.12)

## Accepted debt — reviewed, tracked, not blocking

Items reviewers raised and stages shipped with, each with what would make it
worth doing:

- **The COS alert-rule directories cannot carry placeholder files, so they
  are not in git.** A `.gitkeep` in `src/prometheus_alert_rules/` or
  `src/loki_alert_rules/` breaks the vendored `COSAgentProvider`: the
  empty-rules path feeds a stray value through `DatabagModel`'s json-decoding
  validators, the publish dies inside the library's own `except`, and the
  `config` databag key never lands — `test_cos_agent_databag_publication`
  catches it (discovered 2026-10-04; a file in `src/grafana_dashboards/` is
  harmless, the wart is specific to the alert-rule dirs). Those two
  directories therefore exist empty on the working tree but are untracked,
  so a fresh clone does not have them;
  `src/grafana_dashboards/` no longer shares that state — it carries the
  exporter dashboard (Stage 6, 2026-12-04) and is tracked with real
  content. **Trigger:** the first real `.rules` file lands (the alert-rule
  dirs become tracked then, with real content), or a `charmcraft fetch-libs`
  refresh brings a vendored `cos_agent` that tolerates non-rule files in an
  empty rules dir.
- **The read-back verifier in `pihole.py` is 54 lines with six near-identical
  `raise` blocks**, and re-parses `pihole.toml` once per key. **Trigger:** the
  next key whose comparison is not string/bool/array, or the first time someone
  has to change the failure message in six places. The shape it wants is a pure
  `_mismatch(key, expected, actual) -> str | None` called from a three-line loop,
  with `_read_toml()` hoisted out.
- **`pinned_revision` is derived twice** — once as a fact for the plan, once
  inside `install()` for the effect. They cannot diverge today (both call
  `revision_for(self._machine())` on the same instance), but the plan and the
  effect consult the same policy independently. **Trigger:** the pin becoming
  anything but a pure function of the architecture.
- **ADR-0003's illustrative union still shows `ApplyFtlConfig(via_snap_set,
  via_ftl_config)`** and a bootstrap order that ADR-0005 §2.9 later inverted. It
  is an illustration inside an Accepted ADR, so correcting it is a judgement call
  about how much history to rewrite. **Trigger:** the next reader who is confused
  by it, or a new ADR that supersedes 0003.
- **The two-Pi-hole conditional-forwarding scenario with a real DHCP client is
  not automated.** One unit with a dead general upstream proves the forwarding
  route; a second Pi-hole serving DHCP and a client receiving its lease need a
  multi-machine LXD model with a shared bridge. **Trigger:** a test topology
  that can attach two units and a DHCP client to one LXD bridge is available.
  (ADR-0006 §2.14)
- **DHCP reservations are exercised with DHCP disabled in the integration
  suite.** A real DHCP client receiving a reserved lease with its name under
  the local domain needs a multi-machine LXD model with a shared bridge and port
  67 free; the unit tests cover parsing, while the integration module covers
  storage and the in-place restart, and hostname completion is source
  verification. The same topology should also exercise a
  repeated configured hostname (or a client name colliding with a reservation)
  to confirm at runtime that the name moves to the most recent client and the
  other lease is left without it. **Trigger:** a test topology that can attach
  a DHCP client to a bridge with port 67 free is available. (ADR-0006 §2.15)
- **The DHCP plugs stay connected after DHCP is disabled** — a retained
  capability on machines that once served DHCP, accepted by decision because a
  connected plug is passive and re-enabling reconnects via drift (ADR-0006
  §2.9). **Trigger:** a least-privilege review, or a real conflict where the
  retained `network-control`/`firewall-control` capability matters.

## Deferred from ADRs

- **A `dns_record` provider relation for local DNS records.** A `dns_record/v0`
  interface specification exists in the charmlibs reference, but no requirer is
  deployed here and local records stay as `local-dns-records` config.
  **Trigger:** a charm that owns record registration and speaks `dns_record/v0`
  is integrated with Pi-hole's deployment. (ADR-0006 §2.13)

- **Extending ADR-0012's automated snap bump to the exporter snap.** The bump
  automation compares against `SNAP_REVISIONS` only; the new
  `EXPORTER_SNAP_REVISIONS` map (Stage 6) is pinned and bumped by hand.
  **Trigger:** the exporter snap's pinned revision actually needs bumping more
  than once, or the upstream ships a second track worth tracking.
  (ADR-0008 §2.2, amended 2026-12-03)

- **`tls-dns-names` — DNS SANs for the certificate (the domain case).** The CSR
  carries the unit's IP and `pi.hole` only; an operator reaching the UI by DNS
  name needs the name in the SANs, and no other charm owns that name — rule 4's
  residue, to be justified against ADR-0006 §2.1 when it lands. Deferred by
  operator decision 2026-11-27. **Trigger:** an operator reaches the UI by DNS
  name. (ADR-0011 §5)

- **HTTP→HTTPS redirect** (`webserver.port = "80r,443s"`). Breaks the charm's own
  API client on `127.0.0.1:80` unless it moves to HTTPS with the relation's CA
  trusted. **Trigger:** a security requirement for redirect-only serving.
  (ADR-0011 §5)

- **Multi-space SANs.** The CSR carries the `certificates` binding's address; a
  unit reachable on several spaces may need more SANs. **Trigger:** a real
  multi-space deployment. (ADR-0011 §5)

- **`extra-bindings: dns` and `dns.interface`.** ADR-0006 §2.2 rejects
  `listen-interface`/`bind-address` as config options in favour of a Juju space,
  and that rejection stands. But the binding was declared without a consumer —
  public surface promising something the charm does not do — so it was withdrawn
  on 2026-09-05. **Trigger:** the work that manages `dns.interface`, the FTL key
  the bind address feeds. That key is also what would make
  `dns-listening-mode`'s `SINGLE` and `BIND` mean anything; until then the enum
  rejects both and the unit goes `Blocked` (ADR-0006 §2.11), so widening the enum
  belongs in the same change.

- **Operator-supplied admin password.** The charm always generates one (ADR-0007 §3);
  there is deliberately no config option. If a real requirement appears — integrating
  an external password manager, or restoring a known credential after a rebuild — the
  vehicle is a `type: secret` config option. Note Juju does not validate the secret
  when the config is set, so a missing `juju grant-secret` surfaces later as
  `SecretNotFoundError`; the `BlockedStatus` must name that command. A pydantic model
  holding an `ops.Secret` field needs `arbitrary_types_allowed`. (ADR-0007 §5)

Items explicitly scoped out. Add when there is demand.

- **High availability.** Two Pi-holes are two independent resolvers with
  independently drifting blocklists, **not a cluster**. Real HA needs
  `keepalived`/anycast and is a different charm. Should be designed as its own
  document, not bolted on. (ADR-0001 §2.3)
- **Bundling or managing Unbound.** The snap project has a standing architectural
  decision against it, treating a recursive resolver as an external companion.
  Aligning with that means a separate charm plus a relation, never a bundled
  binary. (ADR-0001)
- **Migrating an existing non-snap `/etc/pihole`.** The snap's own documentation
  says the v5→v6 path *"has not been fully tested for this snap workflow."* Do not
  automate on top of a migration its authors do not trust. (ADR-0001)
- **`lxd-profile.yaml`.** Charms carrying one are subject to a Charmhub allow-list,
  and `--force` exists partly to bypass that check. Add only if a stage proves a
  kernel module or privileged container is genuinely required. (ADR-0001)
- **A 24.04 platform.** The charm is single-base `ubuntu@26.04` (ADR-0002 §2.1).
  Multi-base is supported but doubles revisions per release and would force the code
  to stay correct on 3.12 and 3.14 permanently. Add only if real users cannot move —
  which, with no installed base, nobody currently is. (ADR-0002)
- **`web-port` config option.** FTL's default `"80o,443os,..."` already fails soft
  (the `o` suffix means optional), so there is nothing to fix yet. (ADR-0006)
- **Timeout tuning options** (`install-timeout`, `readiness-timeout`). A permanent
  public API for a transient problem. Constants in `pihole.py` instead. (ADR-0006)

## Upstream issues — filed and fixed

- **Webserver dead on a stock install** — filed as issue #13, fixed by PR #15
  (merged 2026-08-25): the launcher self-signs `tls.pem`, with an OpenSSL
  fallback. (snap-constraints §5.1)
- **Unauthenticated, network-reachable config API** — filed as issue #14, fixed by
  PR #16 (merged 2026-09-04): the launcher generates an admin password on first
  boot when the webserver binds non-loopback. (snap-constraints §5.2)
- **No content slot for logs** — filed 2026-09-07, merged as
  [PR #18](https://github.com/rajannpatel/snap-pi-hole/pull/18), published in
  the pinned revisions (1417/1415): a read-only `logs` content slot exposing
  `$SNAP_COMMON/var/log/pihole`. The PR is the record of the request.

Each is byte-identical across the pinned revisions where that applies
(re-verified 2026-09-18 against 1417/1415 — unchanged), which is what allowed
the charm's corresponding defences to be deleted (ADR-0010 guarantees the
revision).

## Housekeeping

- **`charmcraft analyse` reports `language: unknown` and `framework: unknown`** for
  this charm, and will for any `plugin: uv` charm. Two charmcraft 4.3.1 defects, both
  verified by reading `charmcraft/dispatch.py` and `charmcraft/linters.py`: the
  `entrypoint` linter does not expand `${dispatch_path}` from the generated dispatch,
  and the `framework` linter looks for a flat `venv/ops` directory that the `uv`
  plugin never creates. `charmcraft pack` is unaffected. **File upstream.** Do not
  vendor a hand-written `dispatch` as a workaround without reading the `uv` plugin
  first — it removes `venv/bin/python*`, so the template's symlink and
  `LD_LIBRARY_PATH` setup are load-bearing. Details in the `machine-charm-scaffold`
  skill. (Stage 0)
- **No `LICENSE` file.** The README deliberately claims no license because the tree
  carries none. Decide and add one. (Stage 0)

- **`charm-reviewer` audit at every stage boundary.** A green
  `tox -e lint,static,unit` is **not** evidence of compliance with non-negotiables
  1, 2, 4, 5, 6, 7, or 8. Do not treat a passing gate as a review.
- **Watch the `opentelemetry-collector` channel pointer.** The 26.04 builds
  exist in track `0.130` but the channel's amd64 recommendation serves the 22.04
  build, so deploys pin the revision by hand. When the pointer serves 26.04, the
  pin in `test_cos_agent.py` can go. (ADR-0002's header `Amended:` lines,
  ADR-0008 §3)
- **`docs/implementation/`** — one document per module as it lands, following the
  house format: header metadata (module, ADR link), Purpose, Design, Edge Cases
  table, Testing Strategy. Documents code that exists, not code we intend to write.
- **README support-matrix section** — must state plainly: the snap is unofficial
  and unproven, revision pinning trades reproducibility against security updates,
  `juju expose` does nothing on LXD but matters on MAAS/EC2, NTP is off by default
  which **diverges from the workload's own default**, and (if ADR-0004 approach A
  is chosen) `snap get` is not a reliable source of truth for a third of the FTL
  keys.
- **Loki alert rules, and logs observed in a deployed Loki.** The machine-side
  chain is verified (databag, slot connection, receiver with our topology, files
  readable in the subordinate's namespace); what remains needs a real Loki
  backend, and no machine Loki charm exists — COS's Loki runs on Kubernetes,
  reached via cross-model offers. The rules must key on
  `juju_application`/`juju_unit` (never `filename` — it is the subordinate's
  mount path and embeds its snap revision; never `juju_charm` — the subordinate
  mislabels it, an upstream bug). **Trigger:** someone deploys COS with Loki
  against this charm and wants the pipeline proven — author the rules against
  the observed labels and watch them fire. (ADR-0008 §2.1)
- **Re-check the `dns.dnssec` workaround whenever the snap bumps FTL.** It is a
  hard-coded exception for a specific FTL version. (ADR-0004)
- **Security review of the removal path.** The charm's `remove` handler is the only
  thing that restores host DNS. Worth deliberately testing the ugly cases: hook
  failure mid-removal, `--force` removal, and machine reboot with the drop-in in
  place. (ADR-0001 §1.3, ADR-0005 §1.1)
