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

### Local DNS names

The options in this section give the devices on your network stable names. Each
one manages its setting only while it has a value: an empty option leaves what is
on the unit untouched, and clearing it never restores a default.

**The local domain** (`local-domain`). Names of DHCP clients and of the records
below end in this domain. It replaces Pi-hole's default `lan`:

```sh
juju config pi-hole local-domain=home.arpa
```

**Local records** (`local-dns-records`). Static names for machines with fixed
addresses, one `<IP> <HOSTNAME>` pair per line:

```sh
juju config pi-hole local-dns-records=$'192.168.1.165 manolito.lan\n192.168.1.54 susanita.lan'
```

A hostname with no dot is completed with `local-domain`, so with
`local-domain=lan` the line `192.168.1.50 nas` becomes `nas.lan`. A hostname
without a dot is rejected when `local-domain` is empty. One name can have
several addresses, which is how a machine gets both its IPv4 and its IPv6
record. The literal `[]` removes every record.

**Local CNAMEs** (`local-cnames`). Aliases for names the unit holds locally and
not names learned from upstream: a record in `local-dns-records`, a DHCP client,
or another alias. dnsmasq answers a configured alias itself and looks the target
up only in its own cache, so it never forwards the target query. One
`<ALIAS>,<TARGET>[,<TTL>]` entry per line. An alias is rejected when it equals
the full name of a record in `local-dns-records`, or the hostname of a
reservation in `dhcp-reservations`, compared both as the bare name and under
the domain in effect, because it would hide that name; a short hostname is
compared under `local-domain` when set or under `lan` when not. A unit whose
domain was set out of band to another domain is compared under the wrong
domain, so the check may miss or reject too much; name the unit's real domain
in `local-domain` for an exact check. Names of DHCP clients the charm does not
manage are not checked.

```sh
juju config pi-hole local-cnames=$'grafana.lan,traefik.lan\nprometheus.lan,traefik.lan,300'
```

The literal `[]` removes every alias.

**Conditional forwarding** (`conditional-forwarding`). Sends the queries of a
network range, or of a domain, to another DNS server, one
`<CIDR>,<SERVER>,<DOMAIN>` entry per line. This is how a second Pi-hole resolves
the names of the clients of the Pi-hole that serves DHCP:

```sh
juju config pi-hole conditional-forwarding=$'192.168.1.0/24,192.168.1.165,lan'
```

The server can carry a port, as in `192.168.1.165#5353`. The literal `[]`
removes every entry.

**DHCP reservations** (`dhcp-reservations`). Pins a DHCP client to an IPv4
address and an optional name, one `<MAC>,<IP>[,<HOSTNAME>]` entry per line:

```sh
juju config pi-hole dhcp-reservations=$'aa:bb:cc:dd:ee:ff,192.168.1.50,pirunas\n11:22:33:44:55:66,192.168.1.51'
```

MAC addresses use six hex octets with colons or hyphens, and the address is an
IPv4 address (the unspecified, multicast, loopback and limited broadcast
addresses are rejected). A hostname is a single name without a domain, not a
bare number with an optional time unit, `infinite`, or `ignore`: the local
domain in `dns.domain.name` is added for DHCP clients (whatever the unit holds,
`lan` by default). Each MAC, IP and hostname may appear once. Reservations take
effect only when DHCP is enabled; with DHCP enabled, each address must be inside
the pool's subnet. The literal `[]` removes every reservation.

Setting any of these options replaces everything the unit holds for that
setting, including entries added by hand in the web interface. After you clear
one and entries remain on the unit, the unit stays active and its status says
so; `juju status` shows the message with the way to resolve it.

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
