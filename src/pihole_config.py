"""Pydantic model for the charm's config options and action params.

See ADR-0006 §2.1 and §2.9.
"""

import ipaddress
import re
from collections.abc import Mapping
from enum import StrEnum
from typing import TypedDict, cast

import pydantic

import pihole_state

_DOMAIN_LABEL = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")
"""One lowercase DNS label: 1-63 characters, no edge hyphens."""


def _valid_domain(value: str) -> bool:
    """Whether ``value`` is a lowercase DNS name."""
    labels = value.split(".")
    return 1 <= len(value) <= 253 and all(_DOMAIN_LABEL.fullmatch(label) for label in labels)


_MAC_OCTET = re.compile(r"[0-9a-fA-F]{2}")
"""One two-hex-digit MAC octet."""

_DNSMASQ_LEASE_TIME = re.compile(r"[0-9]+[smhdw]?")
"""A dnsmasq dhcp-host lease-time field: digits plus optional unit."""

_IPV4_BROADCAST = ipaddress.IPv4Address("255.255.255.255")
"""The limited IPv4 broadcast address."""


def _parse_dhcp_mac(raw_mac: str, line: str) -> str:
    """Validate a MAC address and return lowercase colon form."""
    has_colon = ":" in raw_mac
    has_hyphen = "-" in raw_mac
    if has_colon and has_hyphen:
        raise ValueError(
            f"dhcp-reservations line {line!r}: MAC {raw_mac!r} must use one "
            "separator style (colons or hyphens, not both)"
        )
    if not has_colon and not has_hyphen:
        raise ValueError(
            f"dhcp-reservations line {line!r}: MAC {raw_mac!r} must be six hex "
            "octets separated by colons or hyphens"
        )
    separator = ":" if has_colon else "-"
    octets = raw_mac.split(separator)
    if len(octets) != 6 or not all(_MAC_OCTET.fullmatch(octet) for octet in octets):
        raise ValueError(
            f"dhcp-reservations line {line!r}: MAC {raw_mac!r} must be six hex "
            "octets separated by colons or hyphens"
        )
    return ":".join(octet.lower() for octet in octets)


def _parse_dhcp_ip(raw_ip: str, line: str) -> str:
    """Validate an IPv4 address and return canonical text."""
    try:
        address = ipaddress.IPv4Address(raw_ip)
    except ValueError:
        raise ValueError(
            f"dhcp-reservations line {line!r}: {raw_ip!r} is not a valid IPv4 address"
        ) from None
    if address.is_unspecified:
        raise ValueError(
            f"dhcp-reservations line {line!r}: address {raw_ip!r} must not be "
            "an unspecified address"
        )
    if address.is_multicast:
        raise ValueError(
            f"dhcp-reservations line {line!r}: address {raw_ip!r} must not be a multicast address"
        )
    if address.is_loopback:
        raise ValueError(
            f"dhcp-reservations line {line!r}: address {raw_ip!r} must not be a loopback address"
        )
    if address == _IPV4_BROADCAST:
        raise ValueError(
            f"dhcp-reservations line {line!r}: address {raw_ip!r} must not be "
            "the broadcast address"
        )
    return str(address)


def _parse_dhcp_hostname(raw_hostname: str, line: str) -> str:
    """Validate an optional single-label hostname and lowercase it."""
    if not raw_hostname.isascii():
        raise ValueError(
            f"dhcp-reservations line {line!r}: hostname {raw_hostname!r} must be ASCII"
        )
    hostname = raw_hostname.lower()
    if "." in hostname:
        raise ValueError(
            f"dhcp-reservations line {line!r}: hostname {raw_hostname!r} must be a "
            "single name; omit the domain because the local domain is added for "
            "DHCP clients"
        )
    if hostname in {"infinite", "ignore"} or _DNSMASQ_LEASE_TIME.fullmatch(hostname):
        raise ValueError(
            f"dhcp-reservations line {line!r}: hostname {raw_hostname!r} is "
            "rejected: the third field of a reservation is a name, so a bare "
            "number with an optional time unit, 'infinite' and 'ignore' are "
            "not names here"
        )
    if not _valid_domain(hostname):
        raise ValueError(
            f"dhcp-reservations line {line!r}: hostname {raw_hostname!r} is not "
            "a valid DHCP hostname"
        )
    return hostname


def _parse_cname_name(raw_name: str, line: str, role: str) -> str:
    """Validate a CNAME alias or target and return lowercase text."""
    if not raw_name.isascii():
        raise ValueError(f"local-cnames line {line!r}: {role} {raw_name!r} must be ASCII")
    name = raw_name.lower()
    if name.endswith("."):
        name = name[:-1]
    if not _valid_domain(name):
        raise ValueError(
            f"local-cnames line {line!r}: {role} {raw_name!r} is not a valid DNS name"
        )
    return name


def _parse_cname_ttl(raw_ttl: str, line: str) -> str:
    """Validate an optional TTL and return decimal text."""
    if not raw_ttl.isascii() or not raw_ttl.isdigit():
        raise ValueError(
            f"local-cnames line {line!r}: TTL {raw_ttl!r} must be ASCII digits "
            "from 1 to 2147483647"
        )
    ttl = int(raw_ttl)
    if not 1 <= ttl <= 2147483647:
        raise ValueError(
            f"local-cnames line {line!r}: TTL {raw_ttl!r} must be from 1 to 2147483647"
        )
    return str(ttl)


def _hidden_reservation_name(
    alias: str, hostname: str, local_domain: str | None
) -> tuple[str, str | None] | None:
    """Return the hidden reservation name and assumed domain, if any."""
    alias_name = alias.lower()
    hostname_name = hostname.lower()
    if alias_name == hostname_name:
        return hostname_name, None
    domain = local_domain.lower() if local_domain is not None else None
    assumed_domain: str | None = None
    if domain is None:
        domain = pihole_state.FTL_DEFAULT_LOCAL_DOMAIN
        assumed_domain = domain
    expanded = f"{hostname_name}.{domain}"
    if alias_name == expanded:
        return expanded, assumed_domain
    return None


def _raw_line_map(raw: object, entries: tuple[str, ...] | None) -> Mapping[str, str]:
    """Map each stored entry to the raw line it came from."""
    if not entries or not isinstance(raw, str):
        return {}
    lines = tuple(line.strip() for line in raw.splitlines() if line.strip())
    return dict(zip(entries, lines, strict=True))


def _shadow_message(
    alias: str, hidden: str, assumed_domain: str | None, option: str, line: str
) -> str:
    """Build the error for an alias shadowing a managed hostname."""
    message = (
        f"local-cnames alias {alias!r} would hide hostname {hidden!r} "
        f"managed by {option} line {line!r}"
    )
    if assumed_domain is not None:
        message += (
            f", assuming the unit's local domain is {assumed_domain!r}; "
            "name the unit's domain in local-domain or rename the alias"
        )
    return message


def _parse_conditional_network(raw_cidr: str, line: str) -> str:
    """Validate a CIDR and return canonical text."""
    if "/" not in raw_cidr:
        try:
            address = ipaddress.ip_address(raw_cidr)
        except ValueError:
            pass
        else:
            prefix = 128 if isinstance(address, ipaddress.IPv6Address) else 32
            raise ValueError(
                f"conditional-forwarding line {line!r}: CIDR {raw_cidr!r} must "
                f"carry a prefix length; write {raw_cidr}/{prefix} for one host"
            )
    try:
        network = ipaddress.ip_network(raw_cidr, strict=True)
    except ValueError:
        try:
            loose = ipaddress.ip_network(raw_cidr, strict=False)
        except ValueError:
            raise ValueError(
                f"conditional-forwarding line {line!r}: {raw_cidr!r} is not a valid CIDR network"
            ) from None
        raise ValueError(
            f"conditional-forwarding line {line!r}: {raw_cidr!r} has host bits set; "
            f"write {str(loose)!r}"
        ) from None
    if network.prefixlen == 0:
        raise ValueError(
            f"conditional-forwarding line {line!r}: CIDR {raw_cidr!r} must not use prefix length 0"
        )
    return str(network)


def _parse_conditional_server(raw_server: str, line: str) -> str:
    """Validate a server and return canonical text."""
    address_text = raw_server
    port_text: str | None = None
    if "#" in raw_server:
        address_text, port_text = raw_server.split("#", 1)
    try:
        address = ipaddress.ip_address(address_text)
    except ValueError:
        raise ValueError(
            f"conditional-forwarding line {line!r}: server {raw_server!r} must be "
            "an IPv4 or IPv6 address, optionally with #port"
        ) from None
    if isinstance(address, ipaddress.IPv6Address) and address.scope_id is not None:
        raise ValueError(
            f"conditional-forwarding line {line!r}: server {raw_server!r} must not "
            "carry an IPv6 scope id"
        )
    if address.is_unspecified:
        raise ValueError(
            f"conditional-forwarding line {line!r}: server {raw_server!r} must not be "
            "an unspecified address"
        )
    rendered = str(address)
    if port_text is None:
        return rendered
    if not port_text.isascii() or not port_text.isdigit():
        raise ValueError(
            f"conditional-forwarding line {line!r}: server port {port_text!r} must "
            "be digits from 1 to 65535"
        )
    port = int(port_text)
    if not 1 <= port <= 65535:
        raise ValueError(
            f"conditional-forwarding line {line!r}: server port {port_text!r} must "
            "be from 1 to 65535"
        )
    return f"{rendered}#{port}"


def _parse_conditional_domain(raw_domain: str, line: str) -> str:
    """Validate a domain and return lowercase text."""
    if not raw_domain.isascii():
        raise ValueError(
            f"conditional-forwarding line {line!r}: domain {raw_domain!r} must be ASCII"
        )
    domain = raw_domain.lower()
    if domain.endswith("."):
        domain = domain[:-1]
    if not _valid_domain(domain):
        raise ValueError(
            f"conditional-forwarding line {line!r}: domain {raw_domain!r} "
            "is not a valid DNS domain"
        )
    return domain


class ListeningMode(StrEnum):
    """The `dns.listeningMode` values this charm can honour.

    Narrower than FTL's five. See ADR-0006 §2.11.
    """

    LOCAL = "LOCAL"
    ALL = "ALL"
    NONE = "NONE"


def _parse_upstream_csv(value: str) -> tuple[str, ...]:
    """Split a CSV string into a tuple of stripped, non-empty entries.

    An empty string yields an empty tuple (unmanaged). See
    ADR-0006 §2.4.
    """
    if not value.strip():
        return ()
    return tuple(entry for raw in value.split(",") if (entry := raw.strip()))


class IntentFields(TypedDict):
    """The `PiholeIntent` fields a config value can set.

    Mirrors `PiholeIntent` minus `admin_password`.
    """

    upstream_dns: tuple[str, ...] | None
    listening_mode: str | None
    blocking_enabled: bool
    dnssec_enabled: bool
    ntp_server_enabled: bool
    gravity_schedule: str | None
    dhcp_enabled: bool
    dhcp_pool: pihole_state.DhcpPool | None
    local_domain: str | None
    local_dns_records: tuple[str, ...] | None
    conditional_forwarding: tuple[str, ...] | None
    dhcp_reservations: tuple[str, ...] | None
    local_cnames: tuple[str, ...] | None


class PiholeConfig(pydantic.BaseModel):
    """Schema for the charm's config options.

    Defaults match FTL's own except `ntp-server-enabled`
    (ADR-0006 §2.3).
    """

    model_config = pydantic.ConfigDict(frozen=True)

    _raw_local_dns_records: Mapping[str, str] = pydantic.PrivateAttr(default_factory=dict)
    _raw_dhcp_reservations: Mapping[str, str] = pydantic.PrivateAttr(default_factory=dict)

    upstream_dns: str = pydantic.Field(
        default="",
        description=(
            "Comma-separated upstream DNS resolvers (e.g. 1.1.1.1,9.9.9.9). Empty means unmanaged."
        ),
    )
    dns_listening_mode: ListeningMode | None = pydantic.Field(
        default=None,
        description=(
            "FTL listening mode: LOCAL, ALL, or NONE. Unset means unmanaged. "
            "FTL's SINGLE and BIND need an interface the charm does not manage."
        ),
    )
    blocking_enabled: bool = pydantic.Field(
        default=True,
        description="Whether DNS-based ad blocking is active.",
    )
    dnssec_enabled: bool = pydantic.Field(
        default=False,
        description="Whether DNSSEC validation is enabled.",
    )
    ntp_server_enabled: bool = pydantic.Field(
        default=False,
        description="Whether the FTL NTP server on 123/udp is enabled. Charm default is false.",
    )
    gravity_schedule: str | None = pydantic.Field(
        default=None,
        description=(
            "A systemd OnCalendar expression for the weekly gravity update timer. "
            "Unset means the charm does not manage the schedule (the snap's randomised "
            "default applies). Example: 'Sun *-*-* 03:00'."
        ),
    )
    dhcp_enabled: bool = pydantic.Field(
        default=False,
        description=(
            "Whether the FTL DHCP server on 67/udp is enabled. "
            "Requires a complete pool (dhcp-range-start, dhcp-range-end, "
            "dhcp-router, dhcp-netmask) and dns-listening-mode=ALL, so "
            "DHCP clients can reach the resolver. The serving interface "
            "must have an address in the pool's subnet."
        ),
    )
    dhcp_range_start: str = pydantic.Field(
        default="",
        description="DHCP pool start address (IPv4, e.g. 192.168.1.10). Required when enabled.",
    )
    dhcp_range_end: str = pydantic.Field(
        default="",
        description="DHCP pool end address (IPv4, e.g. 192.168.1.50). Required when enabled.",
    )
    dhcp_router: str = pydantic.Field(
        default="",
        description="DHCP router/gateway address (IPv4, e.g. 192.168.1.1). Required when enabled.",
    )
    dhcp_netmask: str = pydantic.Field(
        default="",
        description=(
            "DHCP subnet netmask, dotted-quad only (e.g. 255.255.255.0; "
            "prefix-length forms like 24 are rejected). Required when enabled."
        ),
    )
    local_domain: str | None = pydantic.Field(
        default=None,
        description=(
            "The local DNS domain the charm manages (e.g. lan or home.arpa). "
            "Empty means the charm does not manage dns.domain.name. Clearing "
            "the option does not change the domain on the unit; set "
            "local-domain=lan to restore FTL's default. Must be a DNS domain "
            "(letters, digits, hyphens); letters are converted to lowercase. "
            "Changing it restarts the DNS resolver briefly and re-expands "
            "short hostnames in local-dns-records; records, CNAMEs, and DHCP "
            "hostnames set outside the charm are not rewritten. Clearing "
            "local-domain while local-dns-records has short hostnames blocks "
            "the unit until those records use full names."
        ),
    )
    local_dns_records: tuple[str, ...] | None = pydantic.Field(
        default=None,
        description=(
            "Local DNS A/AAAA records, one per line as '<IP> <HOSTNAME>'. "
            "Empty means the charm does not manage dns.hosts; the literal [] "
            "removes all records. Setting this option replaces every dns.hosts "
            "entry on the unit, including entries added by hand. A short "
            "hostname (no dot) is expanded with local-domain when that option "
            "is set and is invalid otherwise. Hostname letters are converted "
            "to lowercase. Clearing the option does not change the records on "
            "the unit."
        ),
    )
    local_cnames: tuple[str, ...] | None = pydantic.Field(
        default=None,
        description=(
            "Local DNS CNAME records, one per line as '<ALIAS>,<TARGET>[,<TTL>]'. "
            "ALIAS and TARGET are DNS names; letters are converted to lowercase and "
            "one trailing dot is stripped. TTL, when present, is a whole number from "
            "1 to 2147483647. Empty means the charm does not manage dns.cnameRecords; "
            "the literal [] removes every alias. Setting this option replaces all "
            "aliases on the unit, including ones added by hand. The target must be a "
            "name the unit holds locally and not one learned from upstream: a record "
            "in local-dns-records, a DHCP client, or another alias. Each alias may "
            "appear once and alias loops are rejected. An alias is rejected when it "
            "equals the full name of a record in local-dns-records, or the hostname "
            "of a reservation in dhcp-reservations, compared both as the bare name "
            "and under the domain in effect, because it would hide that name; a "
            "short hostname is compared under local-domain when set or under lan when "
            "not. A unit whose domain was set out of band to another domain is "
            "compared under the wrong domain, so the check may miss or reject too "
            "much; name the unit's real domain in local-domain for an exact check. "
            "Names of DHCP clients not managed by the charm are not checked. Changing "
            "it restarts the DNS resolver briefly."
        ),
    )
    conditional_forwarding: tuple[str, ...] | None = pydantic.Field(
        default=None,
        description=(
            "Conditional forwarding entries, one per line as '<CIDR>,<SERVER>,<DOMAIN>'. "
            "<CIDR> must include the prefix length, and the prefix length must not be 0; "
            "<SERVER> is an IP address, optionally followed by '#<port>' where the port is "
            "from 1 to 65535, and must not be the unspecified address (0.0.0.0 or ::). Empty "
            "means the charm does not manage dns.revServers; the literal [] removes every "
            "entry. Setting this option replaces all entries on the unit, including entries "
            "added by hand. Every entry also sends single-label names to its server; with "
            "several entries any of the configured servers may answer them. Changing it "
            "restarts the DNS resolver briefly."
        ),
    )
    dhcp_reservations: tuple[str, ...] | None = pydantic.Field(
        default=None,
        description=(
            "DHCP reservations, one per line as '<MAC>,<IP>[,<HOSTNAME>]'. MAC uses six "
            "hex octets separated by colons or hyphens, using one separator style; MAC "
            "letters are converted to lowercase and stored with colon separators. IP is "
            "an IPv4 address; the unspecified, multicast, loopback and limited broadcast "
            "addresses are rejected. Empty means the charm does not manage dhcp.hosts; "
            "the literal [] removes every reservation. Setting this option replaces all "
            "reservations on the unit, including ones added by hand. Reservations take "
            "effect only when DHCP is enabled; with DHCP enabled, each address must be "
            "inside the pool's subnet. HOSTNAME is a single name, not a bare number with "
            "an optional time unit, 'infinite', or 'ignore'; hostname letters are "
            "converted to lowercase. The local domain in dns.domain.name (whatever the "
            "unit holds, 'lan' by default) is added to it. Each MAC, IP and HOSTNAME may "
            "appear once. Changing it restarts the DNS resolver briefly."
        ),
    )

    @pydantic.field_validator("upstream_dns", mode="before")
    @classmethod
    def _normalise_upstream(cls, value: str | None) -> str:
        """Accept None as empty, normalise whitespace."""
        if value is None:
            return ""
        return value.strip()

    @pydantic.field_validator("dns_listening_mode", mode="before")
    @classmethod
    def _normalise_listening_mode(cls, value: str | None) -> str | None:
        """Accept empty string as None."""
        if value is None or value == "":
            return None
        return value

    @pydantic.field_validator("gravity_schedule", mode="before")
    @classmethod
    def _normalise_gravity_schedule(cls, value: str | None) -> str | None:
        """Accept empty string as None."""
        if value is None or value == "":
            return None
        return value

    @pydantic.field_validator("local_domain", mode="before")
    @classmethod
    def _normalise_local_domain(cls, value: str | None) -> str | None:
        """Empty means unmanaged; validate a DNS domain."""
        if value is None or value == "":
            return None
        original = value
        if not value.isascii():
            raise ValueError(f"local-domain ({original!r}) is not a valid DNS domain")
        value = value.lower()
        if value.endswith("."):
            value = value[:-1]
        if not _valid_domain(value):
            raise ValueError(f"local-domain ({original!r}) is not a valid DNS domain")
        return value

    @pydantic.field_validator("local_dns_records", mode="before")
    @classmethod
    def _parse_local_dns_records(
        cls, value: str | None, info: pydantic.ValidationInfo
    ) -> tuple[str, ...] | None:
        """Parse records; empty is unmanaged, [] is an empty list."""
        if value is None:
            return None
        if not value.strip():
            return None
        if value.strip() == "[]":
            return ()
        lines = tuple(line.strip() for line in value.splitlines() if line.strip())
        has_local_domain = "local_domain" in info.data
        local_domain = cast("str | None", info.data["local_domain"]) if has_local_domain else None
        entries: list[str] = []
        seen: list[tuple[str, str]] = []
        for line in lines:
            fields = line.split()
            if len(fields) != 2:
                raise ValueError(f"local-dns-records line {line!r} must be '<IP> <HOSTNAME>'")
            raw_address, raw_hostname = fields
            try:
                parsed_address = ipaddress.ip_address(raw_address)
            except ValueError:
                raise ValueError(
                    f"local-dns-records line {line!r}: {raw_address!r} is not a valid IP address"
                ) from None
            if isinstance(parsed_address, ipaddress.IPv6Address) and (
                parsed_address.scope_id is not None
            ):
                raise ValueError(
                    f"local-dns-records line {line!r}: {raw_address!r} must not "
                    "carry an IPv6 scope id"
                )
            address = str(parsed_address)
            if not raw_hostname.isascii():
                raise ValueError(
                    f"local-dns-records line {line!r}: {raw_hostname!r} is not an ASCII hostname"
                )
            hostname = raw_hostname.lower()
            if hostname.endswith("."):
                without_dot = hostname[:-1]
                if "." not in without_dot:
                    raise ValueError(
                        f"local-dns-records line {line!r}: single-label absolute "
                        f"hostname {raw_hostname!r} is not supported; write "
                        f"{without_dot!r} to expand it with local-domain, or a "
                        "full hostname"
                    )
                hostname = without_dot
            if "." not in hostname:
                if not has_local_domain:
                    # local-domain failed; do not add a second error.
                    pass
                elif local_domain is None:
                    raise ValueError(
                        f"local-dns-records line {line!r}: short hostname "
                        f"{raw_hostname!r} requires local-domain to be set"
                    )
                else:
                    hostname = f"{hostname}.{local_domain}"
            if not _valid_domain(hostname):
                raise ValueError(
                    f"local-dns-records line {line!r}: "
                    f"{raw_hostname!r} is not a valid DNS hostname"
                )
            key = (address, hostname)
            if key in seen:
                raise ValueError(f"local-dns-records has a duplicate record: {address} {hostname}")
            seen.append(key)
            entries.append(f"{address} {hostname}")
        return tuple(entries)

    @pydantic.field_validator("conditional_forwarding", mode="before")
    @classmethod
    def _parse_conditional_forwarding(cls, value: str | None) -> tuple[str, ...] | None:
        """Parse forwarding; empty unmanaged, [] empty."""
        if value is None or not value.strip():
            return None
        if value.strip() == "[]":
            return ()
        lines = tuple(line.strip() for line in value.splitlines() if line.strip())
        entries: list[str] = []
        seen_networks: dict[str, str] = {}
        for line in lines:
            fields = [field.strip() for field in line.split(",")]
            if len(fields) != 3:
                raise ValueError(
                    f"conditional-forwarding line {line!r} must be '<CIDR>,<SERVER>,<DOMAIN>'"
                )
            raw_cidr, raw_server, raw_domain = fields
            cidr = _parse_conditional_network(raw_cidr, line)
            server = _parse_conditional_server(raw_server, line)
            domain = _parse_conditional_domain(raw_domain, line)
            if cidr in seen_networks:
                raise ValueError(
                    f"conditional-forwarding lines {seen_networks[cidr]!r} and "
                    f"{line!r} repeat network {cidr}"
                )
            seen_networks[cidr] = line
            entries.append(f"true,{cidr},{server},{domain}")
        return tuple(entries)

    @pydantic.field_validator("dhcp_reservations", mode="before")
    @classmethod
    def _parse_dhcp_reservations(cls, value: str | None) -> tuple[str, ...] | None:
        """Parse reservations; empty unmanaged, [] empty."""
        if value is None or not value.strip():
            return None
        if value.strip() == "[]":
            return ()
        lines = tuple(line.strip() for line in value.splitlines() if line.strip())
        entries: list[str] = []
        seen_macs: dict[str, str] = {}
        seen_ips: dict[str, str] = {}
        seen_hostnames: dict[str, str] = {}
        for line in lines:
            fields = [field.strip() for field in line.split(",")]
            if len(fields) not in (2, 3):
                raise ValueError(
                    f"dhcp-reservations line {line!r} must be '<MAC>,<IP>[,<HOSTNAME>]'"
                )
            raw_mac, raw_ip = fields[0], fields[1]
            raw_hostname = fields[2] if len(fields) == 3 else None
            mac = _parse_dhcp_mac(raw_mac, line)
            ip = _parse_dhcp_ip(raw_ip, line)
            hostname = (
                _parse_dhcp_hostname(raw_hostname, line) if raw_hostname is not None else None
            )
            if mac in seen_macs:
                raise ValueError(
                    f"dhcp-reservations lines {seen_macs[mac]!r} and {line!r} repeat MAC {mac}"
                )
            if ip in seen_ips:
                raise ValueError(
                    f"dhcp-reservations lines {seen_ips[ip]!r} and {line!r} repeat IP {ip}"
                )
            if hostname is not None and hostname in seen_hostnames:
                raise ValueError(
                    f"dhcp-reservations lines {seen_hostnames[hostname]!r} and "
                    f"{line!r} repeat hostname {hostname}; dnsmasq gives a name to "
                    "one client at a time, so one of the two clients would be "
                    "left without a name"
                )
            seen_macs[mac] = line
            seen_ips[ip] = line
            if hostname is not None:
                seen_hostnames[hostname] = line
            entries.append(f"{mac},{ip},{hostname}" if hostname is not None else f"{mac},{ip}")
        return tuple(entries)

    @pydantic.field_validator("local_cnames", mode="before")
    @classmethod
    def _parse_local_cnames(cls, value: str | None) -> tuple[str, ...] | None:
        """Parse CNAME records; empty unmanaged, [] empty."""
        if value is None or not value.strip():
            return None
        if value.strip() == "[]":
            return ()
        lines = tuple(line.strip() for line in value.splitlines() if line.strip())
        entries: list[str] = []
        alias_targets: dict[str, tuple[str, str]] = {}
        for line in lines:
            fields = [field.strip() for field in line.split(",")]
            if len(fields) not in (2, 3):
                raise ValueError(f"local-cnames line {line!r} must be '<ALIAS>,<TARGET>[,<TTL>]'")
            raw_alias, raw_target = fields[0], fields[1]
            alias = _parse_cname_name(raw_alias, line, "alias")
            target = _parse_cname_name(raw_target, line, "target")
            ttl = _parse_cname_ttl(fields[2], line) if len(fields) == 3 else None
            if alias in alias_targets:
                raise ValueError(
                    f"local-cnames lines {alias_targets[alias][1]!r} and {line!r} "
                    f"repeat alias {alias!r}; dnsmasq refuses to start with a "
                    "repeated alias"
                )
            alias_targets[alias] = (target, line)
            chain_lines = [line]
            chain_names = [alias]
            current = target
            while current in alias_targets:
                next_target, next_line = alias_targets[current]
                if current == alias:
                    chain_names.append(alias)
                    rendered_lines = ", ".join(repr(chain_line) for chain_line in chain_lines)
                    raise ValueError(
                        f"local-cnames lines {rendered_lines}: CNAME loop "
                        f"{' -> '.join(chain_names)}; dnsmasq refuses to start with "
                        "a CNAME loop"
                    )
                chain_names.append(current)
                chain_lines.append(next_line)
                current = next_target
            entries.append(f"{alias},{target},{ttl}" if ttl is not None else f"{alias},{target}")
        return tuple(entries)

    @pydantic.model_validator(mode="after")
    def _validate_dhcp_pool(self) -> PiholeConfig:
        """Validate the DHCP pool when enabled.

        Requires all four pool fields, valid IPv4, contiguous netmask,
        ``start <= end``, same subnet, router inside it, reservations
        inside it when set, and ``dns-listening-mode=ALL``. See
        ADR-0006 §2.9.
        """
        if not self.dhcp_enabled:
            return self

        missing: list[str] = []
        for name in ("dhcp_range_start", "dhcp_range_end", "dhcp_router", "dhcp_netmask"):
            if not getattr(self, name):
                missing.append(name.replace("_", "-"))
        if missing:
            raise ValueError(
                f"dhcp-enabled is true but these pool fields are empty: {', '.join(missing)}"
            )

        # Validate each is a valid IPv4 address.
        for name in ("dhcp_range_start", "dhcp_range_end", "dhcp_router"):
            try:
                ipaddress.IPv4Address(getattr(self, name))
            except ValueError:
                raise ValueError(
                    f"{name.replace('_', '-')} is not a valid IPv4 address: "
                    f"{getattr(self, name)!r}"
                ) from None

        # Validate the netmask is a dotted-quad contiguous netmask.
        # IPv4Address rejects the prefix-length form ("24"), and the
        # contiguity check rejects 255.0.255.0. 0.0.0.0 is rejected
        # explicitly: a /0 pool would match every address and disable
        # the unservable gate.
        try:
            ipaddress.IPv4Address(self.dhcp_netmask)
        except ValueError:
            raise ValueError(
                f"dhcp-netmask is not a valid netmask: {self.dhcp_netmask!r}"
            ) from None
        if self.dhcp_netmask == "0.0.0.0":
            raise ValueError("dhcp-netmask must not be 0.0.0.0 (a /0 pool cannot be served)")
        # A dotted-quad netmask always starts with 255 (except /0,
        # rejected above). ipaddress accepts host masks like 0.0.0.255
        # and normalizes them to /24, but FTL would receive the raw
        # string — reject the shape before it can be PATCHed.
        if not self.dhcp_netmask.startswith("255."):
            raise ValueError(f"dhcp-netmask is not a contiguous netmask: {self.dhcp_netmask!r}")
        try:
            network = ipaddress.IPv4Network(f"0.0.0.0/{self.dhcp_netmask}", strict=False)
        except ValueError:
            raise ValueError(
                f"dhcp-netmask is not a contiguous netmask: {self.dhcp_netmask!r}"
            ) from None

        start = ipaddress.IPv4Address(self.dhcp_range_start)
        end = ipaddress.IPv4Address(self.dhcp_range_end)

        if start > end:
            raise ValueError(
                f"dhcp-range-start ({self.dhcp_range_start}) must be <= "
                f"dhcp-range-end ({self.dhcp_range_end})"
            )

        # Both must be in the same subnet. The addresses and netmask
        # were validated above, so IPv4Network cannot raise here.
        prefixlen = network.prefixlen
        start_net = ipaddress.IPv4Network(f"{self.dhcp_range_start}/{prefixlen}", strict=False)
        end_net = ipaddress.IPv4Network(f"{self.dhcp_range_end}/{prefixlen}", strict=False)
        if start_net != end_net:
            raise ValueError(
                f"dhcp-range-start ({self.dhcp_range_start}) and "
                f"dhcp-range-end ({self.dhcp_range_end}) are not in the same subnet"
            )

        # The router must be reachable from the pool's subnet — the
        # spike's misleading FTL error was specifically about the
        # router (snap-constraints §4.4).
        pool = pihole_state.DhcpPool(
            start=self.dhcp_range_start,
            end=self.dhcp_range_end,
            router=self.dhcp_router,
            netmask=self.dhcp_netmask,
        )
        if not pihole_state.in_pool_subnet(self.dhcp_router, pool):
            raise ValueError(f"dhcp-router ({self.dhcp_router}) is not inside the pool's subnet")

        # dnsmasq skips a host entry outside every range's subnet,
        # so the client would get a dynamic lease and no name
        # (snap-constraints §7.2.11).
        for entry in self.dhcp_reservations or ():
            address = entry.split(",")[1]
            if not pihole_state.in_pool_subnet(address, pool):
                raise ValueError(
                    f"dhcp-reservations line {entry!r}: address {address} is "
                    f"outside the pool's subnet {start_net}; move the reservation "
                    "into the pool's subnet"
                )

        # DHCP clients get Pi-hole as their DNS server; LOCAL binds
        # localhost only, so every lease would point at a resolver
        # that refuses them.
        if self.dns_listening_mode != ListeningMode.ALL:
            raise ValueError(
                "dhcp-enabled requires dns-listening-mode=ALL so DHCP clients can "
                "reach the DNS server; FTL's default LOCAL binds localhost only"
            )

        return self

    @pydantic.model_validator(mode="wrap")
    @classmethod
    def _capture_raw_lines_and_validate_cname_shadowing(
        cls,
        data: object,
        handler: pydantic.ModelWrapValidatorHandler[PiholeConfig],
    ) -> PiholeConfig:
        """Keep raw lines and validate CNAME shadows."""
        raw_dns: object = None
        raw_reservations: object = None
        if isinstance(data, dict):
            values = cast("dict[str, object]", data)
            raw_dns = values.get("local_dns_records")
            raw_reservations = values.get("dhcp_reservations")
        model = handler(data)
        model._raw_local_dns_records = _raw_line_map(raw_dns, model.local_dns_records)
        model._raw_dhcp_reservations = _raw_line_map(raw_reservations, model.dhcp_reservations)
        model._validate_cname_shadowing()
        return model

    def _validate_cname_shadowing(self) -> None:
        """Reject an alias shadowing a managed record or reservation."""
        if not self.local_cnames:
            return
        for entry in self.local_cnames:
            alias = entry.split(",", 1)[0]
            for record in self.local_dns_records or ():
                hostname = record.split(" ", 1)[1]
                if alias.lower() == hostname.lower():
                    raw_record = self._raw_local_dns_records.get(record, record)
                    raise ValueError(
                        _shadow_message(
                            alias,
                            hostname.lower(),
                            None,
                            "local-dns-records",
                            raw_record,
                        )
                    )
            for reservation in self.dhcp_reservations or ():
                fields = reservation.split(",")
                if len(fields) != 3:
                    continue
                hostname = fields[2]
                hidden = _hidden_reservation_name(alias, hostname, self.local_domain)
                if hidden is not None:
                    hidden_name, assumed_domain = hidden
                    raw_reservation = self._raw_dhcp_reservations.get(reservation, reservation)
                    raise ValueError(
                        _shadow_message(
                            alias,
                            hidden_name,
                            assumed_domain,
                            "dhcp-reservations",
                            raw_reservation,
                        )
                    )

    def intent_fields(self) -> IntentFields:
        """Return the kwargs for PiholeIntent, minus admin_password.

        Empty upstream_dns and None listening_mode are mapped to None
        (unmanaged).
        """
        upstreams = _parse_upstream_csv(self.upstream_dns)
        return {
            "upstream_dns": upstreams if upstreams else None,
            "listening_mode": self.dns_listening_mode.value if self.dns_listening_mode else None,
            "blocking_enabled": self.blocking_enabled,
            "dnssec_enabled": self.dnssec_enabled,
            "ntp_server_enabled": self.ntp_server_enabled,
            "gravity_schedule": self.gravity_schedule,
            "dhcp_enabled": self.dhcp_enabled,
            "dhcp_pool": (
                pihole_state.DhcpPool(
                    start=self.dhcp_range_start,
                    end=self.dhcp_range_end,
                    router=self.dhcp_router,
                    netmask=self.dhcp_netmask,
                )
                if self.dhcp_enabled
                else None
            ),
            "local_domain": self.local_domain,
            "local_dns_records": self.local_dns_records,
            "conditional_forwarding": self.conditional_forwarding,
            "dhcp_reservations": self.dhcp_reservations,
            "local_cnames": self.local_cnames,
        }


class UpdateGravityParams(pydantic.BaseModel):
    """Parameters for the update-gravity action."""

    model_config = pydantic.ConfigDict(frozen=True)

    force: bool = pydantic.Field(
        default=False,
        description="Rebuild gravity.db from scratch rather than incrementally.",
    )
