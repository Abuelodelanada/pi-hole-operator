"""Pydantic model for the charm's config options and action params.

See ADR-0006 §2.1 and §2.9.
"""

import ipaddress
import re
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


class PiholeConfig(pydantic.BaseModel):
    """Schema for the charm's config options.

    Defaults match FTL's own except `ntp-server-enabled`
    (ADR-0006 §2.3).
    """

    model_config = pydantic.ConfigDict(frozen=True)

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

    @pydantic.model_validator(mode="after")
    def _validate_dhcp_pool(self) -> PiholeConfig:
        """Validate the DHCP pool when enabled.

        Requires all four pool fields, valid IPv4, contiguous netmask,
        ``start <= end``, same subnet, router inside it, and
        ``dns-listening-mode=ALL``. See ADR-0006 §2.9.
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

        # DHCP clients get Pi-hole as their DNS server; LOCAL binds
        # localhost only, so every lease would point at a resolver
        # that refuses them.
        if self.dns_listening_mode != ListeningMode.ALL:
            raise ValueError(
                "dhcp-enabled requires dns-listening-mode=ALL so DHCP clients can "
                "reach the DNS server; FTL's default LOCAL binds localhost only"
            )

        return self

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
        }


class UpdateGravityParams(pydantic.BaseModel):
    """Parameters for the update-gravity action."""

    model_config = pydantic.ConfigDict(frozen=True)

    force: bool = pydantic.Field(
        default=False,
        description="Rebuild gravity.db from scratch rather than incrementally.",
    )
