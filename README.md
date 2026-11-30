# Pi-hole charm

[![CI](https://github.com/Abuelodelanada/pi-hole-operator/actions/workflows/ci.yaml/badge.svg?branch=main)](https://github.com/Abuelodelanada/pi-hole-operator/actions/workflows/ci.yaml)
[![Get it from the Charmhub](https://charmhub.io/static/images/badges/en/charmhub-black.svg)](https://charmhub.io/pi-hole)

A Juju **machine charm** that deploys and operates [Pi-hole](https://pi-hole.net)
v6 on Ubuntu machines — LXD, MAAS, or a public cloud.

## Pi-hole and the snap

[Pi-hole](https://pi-hole.net) ([source](https://github.com/pi-hole/pi-hole)) is
a network-wide DNS sinkhole: it answers DNS for a whole network and refuses to
resolve the domains that serve advertisements and trackers, so every device
behind it is filtered without installing anything on the device itself.

The charm uses the
[`pihole-by-rajannpatel`](https://snapcraft.io/pihole-by-rajannpatel) snap
([source](https://github.com/rajannpatel/snap-pi-hole)) as the packaging of its
workload. The snap packages Pi-hole v6 — the FTL DNS daemon, the web admin UI,
and the `pihole` CLI — as a strictly confined snap, a self-contained unit that
does not touch the rest of the system. The snap is **unofficial**: the Pi-hole
project does not support snap-based installations.

The charm then manages that workload's whole lifecycle: it prepares the host,
applies your configuration and verifies it landed, integrates with other
charms (certificates, observability), reports health from the Pi-hole API, keeps
the snap at the revision its release defines, and restores the host on removal.

## Install

You need a Juju machine model; the charm runs on Ubuntu 26.04 (amd64 or arm64).

```sh
juju deploy pi-hole
```

By default FTL answers only the machine it runs on. To serve DNS to your
network, listen on every interface — and optionally choose the upstream
resolvers:

```sh
juju config pi-hole dns-listening-mode=ALL upstream-dns=1.1.1.1,9.9.9.9
```

The charm generates the admin password and keeps it in a Juju secret. Retrieve
it, then log in at `http://<unit-address>/admin`:

```sh
juju run pi-hole/0 get-admin-password
```

Every other option is listed by `juju config pi-hole`.

### Optional integrations

**HTTPS with a managed certificate.** The UI also serves 443 with a self-signed
certificate. To replace it with one from a certificate authority charm — for
example a private CA, so you can trust it on your clients:

```sh
juju deploy self-signed-certificates
juju integrate pi-hole:certificates self-signed-certificates:certificates
```

**Observability.** Relate the `opentelemetry-collector` subordinate to ship the
Pi-hole logs and host metrics to the Canonical Observability Stack:

```sh
juju integrate pi-hole:cos-agent opentelemetry-collector:cos-agent
```

### Things to know

- **Pi-hole takes over host DNS.** The charm frees port 53 from
  `systemd-resolved` and gives it back when the application is removed.
  Force-removing a unit in error state skips that cleanup.
- **The snap revision is fixed by the charm release** and held against
  auto-refresh; updating Pi-hole means refreshing the charm.
- **The NTP server is off by default.** The snap enables one on 123/udp; the
  charm disables it unless you set `ntp-server-enabled=true`.
- **DHCP is opt-in** (`dhcp-enabled` plus a complete pool). Disable any other
  DHCP server on the same network first: two servers assign conflicting
  addresses.
- **`juju expose` does nothing on LXD**, which has no firewaller; on MAAS and
  public clouds it does.
