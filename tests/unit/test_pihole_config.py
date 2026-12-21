"""Tests for the pydantic config model.

No mocks: the model is pure data and validation, so testing it is
construction and `==`. See ADR-0006 section 2.1.
"""

from typing import cast

import pydantic
import pytest

import pihole_state
from pihole_config import ListeningMode, PiholeConfig


def test_defaults_match_the_adr():
    """Every default is the one the ADR specifies."""
    config = PiholeConfig()
    assert config.upstream_dns == ""
    assert config.dns_listening_mode is None
    assert config.blocking_enabled is True
    assert config.dnssec_enabled is False
    assert config.ntp_server_enabled is False


def test_upstream_dns_parses_csv():
    # GIVEN an upstream-dns with spaces and commas
    config = PiholeConfig(upstream_dns="1.1.1.1, 9.9.9.9 , 8.8.8.8")

    # WHEN intent_fields is called
    fields = dict(config.intent_fields())

    # THEN the result is a tuple of stripped entries
    assert fields["upstream_dns"] == ("1.1.1.1", "9.9.9.9", "8.8.8.8")


def test_empty_upstream_dns_maps_to_none():
    # GIVEN an empty upstream-dns
    config = PiholeConfig(upstream_dns="")

    # WHEN intent_fields is called
    fields = dict(config.intent_fields())

    # THEN upstream_dns is None (unmanaged)
    assert fields["upstream_dns"] is None


def test_whitespace_only_upstream_dns_maps_to_none():
    # GIVEN a whitespace-only upstream-dns
    config = PiholeConfig(upstream_dns="   ")

    # WHEN intent_fields is called
    fields = dict(config.intent_fields())

    # THEN upstream_dns is None (unmanaged)
    assert fields["upstream_dns"] is None


def test_none_upstream_dns_normalises_to_empty():
    # GIVEN None as upstream_dns (Juju may send None for unset)
    config = PiholeConfig.model_validate({"upstream_dns": None})

    # WHEN the model is constructed
    # THEN it normalises to empty string
    assert config.upstream_dns == ""


def test_comma_only_upstream_dns_yields_empty_tuple():
    # GIVEN an upstream-dns with only commas and spaces
    config = PiholeConfig(upstream_dns=",  ,")

    # WHEN intent_fields is called
    fields = dict(config.intent_fields())

    # THEN upstream_dns is None (empty tuple maps to None)
    assert fields["upstream_dns"] is None


def test_listening_mode_accepts_the_modes_the_charm_can_honour():
    # GIVEN each mode the charm offers
    # WHEN it is parsed
    # THEN it is accepted
    for mode in ("LOCAL", "ALL", "NONE"):
        config = PiholeConfig.model_validate({"dns_listening_mode": mode})
        assert config.dns_listening_mode == ListeningMode(mode)


def test_listening_mode_rejects_the_modes_that_need_an_interface():
    # GIVEN FTL's SINGLE and BIND, which need `dns.interface`
    # WHEN either is offered
    # THEN it is refused, rather than accepted and silently unable to
    # work. FTL in SINGLE with no interface can stop answering DNS
    # while the charm's readiness gate still reports Active.
    for mode in ("SINGLE", "BIND"):
        with pytest.raises(pydantic.ValidationError):
            PiholeConfig.model_validate({"dns_listening_mode": mode})


def test_listening_mode_accepts_none():
    # GIVEN no listening mode
    config = PiholeConfig(dns_listening_mode=None)

    # WHEN intent_fields is called
    fields = dict(config.intent_fields())

    # THEN listening_mode is None (unmanaged)
    assert fields["listening_mode"] is None


def test_listening_mode_rejects_invalid():
    # GIVEN an invalid listening mode
    # WHEN the model is constructed
    # THEN pydantic rejects it
    with pytest.raises(pydantic.ValidationError):
        PiholeConfig.model_validate({"dns_listening_mode": "INVALID"})


def test_listening_mode_empty_string_yields_none():
    # GIVEN an empty string for listening_mode
    config = PiholeConfig.model_validate({"dns_listening_mode": ""})

    # WHEN intent_fields is called
    fields = dict(config.intent_fields())

    # THEN listening_mode is None
    assert fields["listening_mode"] is None


def test_blocking_enabled_defaults():
    config = PiholeConfig()
    assert config.blocking_enabled is True
    assert dict(config.intent_fields())["blocking_enabled"] is True


def test_blocking_disabled():
    config = PiholeConfig(blocking_enabled=False)
    assert dict(config.intent_fields())["blocking_enabled"] is False


def test_dnssec_enabled_defaults():
    config = PiholeConfig()
    assert config.dnssec_enabled is False
    assert dict(config.intent_fields())["dnssec_enabled"] is False


def test_ntp_server_enabled_defaults():
    config = PiholeConfig()
    assert config.ntp_server_enabled is False
    assert dict(config.intent_fields())["ntp_server_enabled"] is False


def test_intent_fields_does_not_expose_admin_password():
    """intent_fields is for PiholeIntent kwargs, not admin."""
    config = PiholeConfig()
    fields = dict(config.intent_fields())
    assert "admin_password" not in fields
    assert "snap_channel" not in fields
    assert "snap_revision" not in fields


def test_model_is_frozen():
    """PiholeConfig is immutable, like the rest of the pure core."""
    config = PiholeConfig()
    with pytest.raises((ValueError, TypeError, AttributeError)):
        config.blocking_enabled = False


def test_gravity_schedule_normalised():
    # GIVEN a non-empty gravity-schedule string
    config = PiholeConfig.model_validate({"gravity_schedule": "Sun *-*-* 03:00"})

    # WHEN the model is constructed
    # THEN the value passes through the normaliser unchanged
    assert config.gravity_schedule == "Sun *-*-* 03:00"
    assert dict(config.intent_fields())["gravity_schedule"] == "Sun *-*-* 03:00"


def test_gravity_schedule_empty_maps_to_none():
    # GIVEN an empty gravity-schedule
    config = PiholeConfig.model_validate({"gravity_schedule": ""})

    # WHEN intent_fields is called
    fields = dict(config.intent_fields())

    # THEN gravity_schedule is None (unmanaged)
    assert fields["gravity_schedule"] is None


def test_gravity_schedule_none_maps_to_none():
    # GIVEN None as gravity_schedule
    config = PiholeConfig.model_validate({"gravity_schedule": None})

    # WHEN intent_fields is called
    fields = dict(config.intent_fields())

    # THEN gravity_schedule is None (unmanaged)
    assert fields["gravity_schedule"] is None


# -- Stage 9: local-domain validation. ---------------------------------

VALID_LABEL_63 = "a" * 63
"""A 63-character label: the DNS maximum."""

VALID_NAME_253 = ".".join(["a" * 63, "b" * 63, "c" * 63, "d" * 61])
"""A 253-character name built from maximum-length labels."""

INVALID_LABEL_64 = "a" * 64
"""A 64-character label: one over the DNS maximum."""

INVALID_NAME_254 = ".".join(["a" * 63, "b" * 63, "c" * 63, "d" * 62])
"""A 254-character name: one over the DNS maximum."""


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("lan", "lan"),
        ("home.arpa", "home.arpa"),
        ("Home.Arpa", "home.arpa"),
        ("LAN", "lan"),
        ("a-b.c1", "a-b.c1"),
        ("lan.", "lan"),
        (VALID_LABEL_63, VALID_LABEL_63),
        (VALID_NAME_253, VALID_NAME_253),
    ],
)
def test_local_domain_accepts_valid_names(raw: str, expected: str):
    # GIVEN a valid DNS domain, possibly uppercase or one trailing dot
    config = PiholeConfig.model_validate({"local_domain": raw})

    # WHEN intent_fields is called
    fields = dict(config.intent_fields())

    # THEN the domain is normalised and carried in the intent
    assert config.local_domain == expected
    assert fields["local_domain"] == expected


def test_local_domain_default_is_unmanaged():
    # GIVEN the default configuration (an empty local-domain)
    config = PiholeConfig()

    # WHEN intent_fields is called
    fields = dict(config.intent_fields())

    # THEN the charm manages no domain
    assert config.local_domain is None
    assert fields["local_domain"] is None


def test_local_domain_none_is_unmanaged():
    # GIVEN None as local_domain (Juju may send None for unset)
    config = PiholeConfig.model_validate({"local_domain": None})

    # WHEN the model is constructed
    # THEN it normalises to unmanaged
    assert config.local_domain is None


@pytest.mark.parametrize(
    "raw",
    [
        "home arpa",
        "a..b",
        "-a",
        "a-",
        ".",
        "..",
        "lan..",
        INVALID_LABEL_64,
        INVALID_NAME_254,
        "under_score",
        "http://x",
        "münchen.de",
    ],
    ids=[
        "space",
        "empty-label",
        "leading-hyphen",
        "trailing-hyphen",
        "single-dot",
        "double-dot",
        "double-trailing-dot",
        "label-64",
        "name-254",
        "underscore",
        "url",
        "non-ascii",
    ],
)
def test_local_domain_rejects_invalid_names(raw: str):
    # GIVEN an invalid local-domain value
    # WHEN the model is constructed
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"local_domain": raw})

    # THEN validation fails and names the option
    assert "local-domain" in str(exc_info.value)


def test_local_domain_rejects_non_ascii_before_lowercasing():
    # GIVEN a Kelvin sign that lowercases to ASCII "k"
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"local_domain": "\u212a-home.arpa"})

    # THEN validation fails before lowercasing can accept it
    assert "local-domain" in str(exc_info.value)


# -- Stage 7.b: DHCP config validation. --------------------------------


def test_dhcp_disabled_defaults():
    """When dhcp-enabled is false, the pool fields are ignored."""
    # GIVEN the default config (dhcp-enabled false)
    config = PiholeConfig()
    # THEN the pool fields are empty and the intent carries no pool
    assert config.dhcp_enabled is False
    assert config.dhcp_range_start == ""
    assert config.dhcp_range_end == ""
    assert config.dhcp_router == ""
    assert config.dhcp_netmask == ""
    fields = dict(config.intent_fields())
    assert fields["dhcp_enabled"] is False
    assert fields["dhcp_pool"] is None


def test_dhcp_enabled_with_complete_valid_pool():
    """Enabled with a complete, valid pool passes validation."""
    # GIVEN a complete pool with dns-listening-mode=ALL
    config = PiholeConfig.model_validate(
        {
            "dhcp_enabled": True,
            "dns_listening_mode": "ALL",
            "dhcp_range_start": "192.168.1.10",
            "dhcp_range_end": "192.168.1.50",
            "dhcp_router": "192.168.1.1",
            "dhcp_netmask": "255.255.255.0",
        }
    )
    # THEN it validates and the intent carries the pool
    assert config.dhcp_enabled is True
    fields = dict(config.intent_fields())
    assert fields["dhcp_enabled"] is True
    pool = cast(pihole_state.DhcpPool, fields["dhcp_pool"])
    assert pool.start == "192.168.1.10"
    assert pool.end == "192.168.1.50"
    assert pool.router == "192.168.1.1"
    assert pool.netmask == "255.255.255.0"


def test_dhcp_enabled_without_all_listening_mode_raises():
    """Enabled without dns-listening-mode=ALL raises.

    FTL's default LOCAL binds localhost only, so every lease would
    point at a resolver that refuses the client.
    """
    # GIVEN a complete pool but no dns-listening-mode
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {
                "dhcp_enabled": True,
                "dhcp_range_start": "192.168.1.10",
                "dhcp_range_end": "192.168.1.50",
                "dhcp_router": "192.168.1.1",
                "dhcp_netmask": "255.255.255.0",
            }
        )
    # THEN validation fails naming the remedy
    assert "dns-listening-mode=ALL" in str(exc_info.value)


def test_dhcp_enabled_with_local_listening_mode_raises():
    """Enabled with dns-listening-mode=LOCAL raises."""
    # GIVEN a complete pool but dns-listening-mode=LOCAL
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {
                "dhcp_enabled": True,
                "dns_listening_mode": "LOCAL",
                "dhcp_range_start": "192.168.1.10",
                "dhcp_range_end": "192.168.1.50",
                "dhcp_router": "192.168.1.1",
                "dhcp_netmask": "255.255.255.0",
            }
        )
    # THEN validation fails naming the remedy
    assert "dns-listening-mode=ALL" in str(exc_info.value)


@pytest.mark.parametrize(
    "missing_field",
    ["dhcp-range-start", "dhcp-range-end", "dhcp-router", "dhcp-netmask"],
)
def test_dhcp_enabled_missing_field_raises(missing_field: str):
    """Enabled with a missing pool field raises ValueError."""
    # GIVEN a complete pool with one field emptied
    fields = {
        "dhcp_enabled": True,
        "dns_listening_mode": "ALL",
        "dhcp_range_start": "192.168.1.10",
        "dhcp_range_end": "192.168.1.50",
        "dhcp_router": "192.168.1.1",
        "dhcp_netmask": "255.255.255.0",
    }
    fields[missing_field.replace("-", "_")] = ""
    # WHEN the config is validated
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(fields)
    # THEN the message names the missing option in its Juju spelling
    assert missing_field in str(exc_info.value)


def test_dhcp_invalid_ipv4_raises():
    """An invalid IPv4 address in a pool field raises."""
    # GIVEN a pool whose start is not an IP address
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {
                "dhcp_enabled": True,
                "dns_listening_mode": "ALL",
                "dhcp_range_start": "not-an-ip",
                "dhcp_range_end": "192.168.1.50",
                "dhcp_router": "192.168.1.1",
                "dhcp_netmask": "255.255.255.0",
            }
        )
    # THEN validation fails naming the offending field
    assert "not a valid IPv4 address" in str(exc_info.value)


def test_dhcp_non_contiguous_netmask_raises():
    """A non-contiguous netmask (e.g. 255.0.255.0) raises."""
    # GIVEN a non-contiguous netmask
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {
                "dhcp_enabled": True,
                "dns_listening_mode": "ALL",
                "dhcp_range_start": "192.168.1.10",
                "dhcp_range_end": "192.168.1.50",
                "dhcp_router": "192.168.1.1",
                "dhcp_netmask": "255.0.255.0",
            }
        )
    # THEN validation fails
    assert "not a contiguous netmask" in str(exc_info.value)


def test_dhcp_prefix_length_netmask_raises():
    """A prefix-length netmask (e.g. 24) raises; use dotted-quad."""
    # GIVEN a prefix-length netmask
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {
                "dhcp_enabled": True,
                "dns_listening_mode": "ALL",
                "dhcp_range_start": "192.168.1.10",
                "dhcp_range_end": "192.168.1.50",
                "dhcp_router": "192.168.1.1",
                "dhcp_netmask": "24",
            }
        )
    # THEN validation fails
    assert "not a valid netmask" in str(exc_info.value)


def test_dhcp_zero_netmask_raises():
    """A 0.0.0.0 netmask raises — a /0 pool would disable the gate."""
    # GIVEN a 0.0.0.0 netmask
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {
                "dhcp_enabled": True,
                "dns_listening_mode": "ALL",
                "dhcp_range_start": "192.168.1.10",
                "dhcp_range_end": "192.168.1.50",
                "dhcp_router": "192.168.1.1",
                "dhcp_netmask": "0.0.0.0",
            }
        )
    # THEN validation fails
    assert "0.0.0.0" in str(exc_info.value)


def test_dhcp_host_mask_netmask_raises():
    """A host mask (e.g. 0.0.0.255) raises.

    ipaddress accepts 0.0.0.255 and normalizes it to /24, but FTL
    would receive the raw string — the shape must be rejected before
    it can be PATCHed.
    """
    # GIVEN a host mask that ipaddress would silently normalize
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {
                "dhcp_enabled": True,
                "dns_listening_mode": "ALL",
                "dhcp_range_start": "192.168.1.10",
                "dhcp_range_end": "192.168.1.50",
                "dhcp_router": "192.168.1.1",
                "dhcp_netmask": "0.0.0.255",
            }
        )
    # THEN validation fails
    assert "not a contiguous netmask" in str(exc_info.value)


def test_dhcp_router_outside_subnet_raises():
    """A router outside the pool's subnet raises."""
    # GIVEN a router in a different subnet than the pool
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {
                "dhcp_enabled": True,
                "dns_listening_mode": "ALL",
                "dhcp_range_start": "192.168.1.10",
                "dhcp_range_end": "192.168.1.50",
                "dhcp_router": "10.0.0.1",
                "dhcp_netmask": "255.255.255.0",
            }
        )
    # THEN validation fails
    assert "not inside the pool's subnet" in str(exc_info.value)


def test_dhcp_start_after_end_raises():
    """Start > end raises."""
    # GIVEN a pool whose start is after its end
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {
                "dhcp_enabled": True,
                "dns_listening_mode": "ALL",
                "dhcp_range_start": "192.168.1.50",
                "dhcp_range_end": "192.168.1.10",
                "dhcp_router": "192.168.1.1",
                "dhcp_netmask": "255.255.255.0",
            }
        )
    # THEN validation fails
    assert "must be <=" in str(exc_info.value)


def test_dhcp_different_subnets_raises():
    """Start and end in different subnets raises."""
    # GIVEN a pool whose start and end are in different subnets
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {
                "dhcp_enabled": True,
                "dns_listening_mode": "ALL",
                "dhcp_range_start": "192.168.1.10",
                "dhcp_range_end": "192.168.2.50",
                "dhcp_router": "192.168.1.1",
                "dhcp_netmask": "255.255.255.0",
            }
        )
    # THEN validation fails
    assert "not in the same subnet" in str(exc_info.value)


def test_dhcp_disabled_with_partial_pool_passes():
    """Disabled with partial pool passes — pool is None."""
    # GIVEN dhcp-enabled false with a partial pool
    config = PiholeConfig.model_validate(
        {
            "dhcp_enabled": False,
            "dhcp_range_start": "192.168.1.10",
            "dhcp_range_end": "",
            "dhcp_router": "",
            "dhcp_netmask": "",
        }
    )
    # THEN the intent carries no pool
    fields = dict(config.intent_fields())
    assert fields["dhcp_enabled"] is False
    assert fields["dhcp_pool"] is None


def test_dhcp_reservation_inside_subnet_outside_range_is_accepted():
    # GIVEN a reservation inside the pool's subnet but outside its range
    config = PiholeConfig.model_validate(
        {
            "dhcp_enabled": True,
            "dns_listening_mode": "ALL",
            "dhcp_range_start": "192.168.1.10",
            "dhcp_range_end": "192.168.1.50",
            "dhcp_router": "192.168.1.1",
            "dhcp_netmask": "255.255.255.0",
            "dhcp_reservations": "aa:bb:cc:dd:ee:ff,192.168.1.99,pirunas",
        }
    )

    # THEN the reservation is accepted
    assert config.dhcp_reservations == ("aa:bb:cc:dd:ee:ff,192.168.1.99,pirunas",)


def test_dhcp_reservation_outside_pool_subnet_is_rejected_with_remedy():
    # GIVEN a reservation outside the pool's subnet
    line = "aa:bb:cc:dd:ee:ff,10.0.0.50,pirunas"
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {
                "dhcp_enabled": True,
                "dns_listening_mode": "ALL",
                "dhcp_range_start": "192.168.1.10",
                "dhcp_range_end": "192.168.1.50",
                "dhcp_router": "192.168.1.1",
                "dhcp_netmask": "255.255.255.0",
                "dhcp_reservations": line,
            }
        )

    # THEN validation names the option, line, address, subnet and remedy
    message = str(exc_info.value)
    assert "dhcp-reservations" in message
    assert line in message
    assert "10.0.0.50" in message
    assert "192.168.1.0/24" in message
    assert "move the reservation into the pool's subnet" in message


def test_dhcp_reservation_outside_pool_subnet_is_accepted_when_disabled():
    # GIVEN the same outside-subnet reservation with DHCP disabled
    line = "aa:bb:cc:dd:ee:ff,10.0.0.50,pirunas"
    config = PiholeConfig.model_validate(
        {
            "dhcp_enabled": False,
            "dhcp_range_start": "192.168.1.10",
            "dhcp_range_end": "192.168.1.50",
            "dhcp_router": "192.168.1.1",
            "dhcp_netmask": "255.255.255.0",
            "dhcp_reservations": line,
        }
    )

    # THEN the address is not checked against the pool
    assert config.dhcp_reservations == (line,)


def test_dhcp_pool_change_leaving_reservation_outside_subnet_is_rejected():
    # GIVEN a reservation valid in the original pool's subnet
    line = "aa:bb:cc:dd:ee:ff,192.168.1.99,pirunas"
    original = PiholeConfig.model_validate(
        {
            "dhcp_enabled": True,
            "dns_listening_mode": "ALL",
            "dhcp_range_start": "192.168.1.10",
            "dhcp_range_end": "192.168.1.50",
            "dhcp_router": "192.168.1.1",
            "dhcp_netmask": "255.255.255.0",
            "dhcp_reservations": line,
        }
    )
    assert original.dhcp_reservations == (line,)

    # WHEN the pool moves to another subnet
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {
                "dhcp_enabled": True,
                "dns_listening_mode": "ALL",
                "dhcp_range_start": "192.168.2.10",
                "dhcp_range_end": "192.168.2.50",
                "dhcp_router": "192.168.2.1",
                "dhcp_netmask": "255.255.255.0",
                "dhcp_reservations": line,
            }
        )

    # THEN validation rejects the stale reservation naming the new
    # subnet
    message = str(exc_info.value)
    assert "dhcp-reservations" in message
    assert line in message
    assert "192.168.2.0/24" in message
    assert "move the reservation into the pool's subnet" in message


# -- Stage 9: local-dns-records validation. ----------------------------


def test_local_dns_records_default_empty_is_none():
    # GIVEN the default local-dns-records (empty)
    config = PiholeConfig()

    # WHEN intent_fields is called
    fields = dict(config.intent_fields())

    # THEN the charm manages no records
    assert config.local_dns_records is None
    assert fields["local_dns_records"] is None


def test_local_dns_records_none_is_none():
    # GIVEN None as local_dns_records (Juju may send None)
    config = PiholeConfig.model_validate({"local_dns_records": None})

    # WHEN the model is constructed
    # THEN it normalises to unmanaged
    assert config.local_dns_records is None


def test_local_dns_records_blank_lines_only_is_none():
    # GIVEN a value with no non-blank lines
    config = PiholeConfig.model_validate({"local_dns_records": "\n  \n"})

    # WHEN the model is constructed
    # THEN it is unmanaged
    assert config.local_dns_records is None


def test_local_dns_records_empty_list_literal_is_managed_empty():
    # GIVEN the literal [] with surrounding whitespace
    config = PiholeConfig.model_validate({"local_dns_records": "  []  "})

    # WHEN intent_fields is called
    fields = dict(config.intent_fields())

    # THEN the charm manages an empty list
    assert config.local_dns_records == ()
    assert fields["local_dns_records"] == ()


def test_local_dns_records_accepts_ipv4_and_ipv6():
    # GIVEN one IPv4 and one IPv6 record
    config = PiholeConfig.model_validate(
        {"local_dns_records": ("192.168.1.10 host4.lan\n2001:db8::10 host6.lan")}
    )

    # WHEN intent_fields is called
    fields = dict(config.intent_fields())

    # THEN both entries are kept in order
    assert config.local_dns_records == (
        "192.168.1.10 host4.lan",
        "2001:db8::10 host6.lan",
    )
    assert fields["local_dns_records"] == config.local_dns_records


def test_local_dns_records_canonicalises_addresses():
    # GIVEN an IPv6 address with leading zeros
    config = PiholeConfig.model_validate({"local_dns_records": "2001:0db8:0000::1 host6.lan"})

    # WHEN the records are parsed
    # THEN the address is canonical text
    assert config.local_dns_records == ("2001:db8::1 host6.lan",)


def test_local_dns_records_accepts_tabs_and_extra_spaces():
    # GIVEN a line with tabs and extra spaces and blank lines
    config = PiholeConfig.model_validate(
        {"local_dns_records": ("\n192.168.1.10\t  host.lan\n\n  192.168.1.11   other.lan  \n")}
    )

    # WHEN the records are parsed
    # THEN each entry uses a single space and blank lines are ignored
    assert config.local_dns_records == (
        "192.168.1.10 host.lan",
        "192.168.1.11 other.lan",
    )


def test_local_dns_records_strips_one_trailing_dot():
    # GIVEN a hostname with a trailing dot
    config = PiholeConfig.model_validate({"local_dns_records": "192.168.1.10 host.lan."})

    # WHEN the records are parsed
    # THEN the trailing dot is stripped
    assert config.local_dns_records == ("192.168.1.10 host.lan",)


def test_local_dns_records_rejects_double_trailing_dot():
    # GIVEN a hostname ending with two dots
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"local_dns_records": "192.168.1.10 host.lan.."})

    # THEN validation fails naming the option
    assert "local-dns-records" in str(exc_info.value)


def test_local_dns_records_rejects_ipv6_scope_id():
    # GIVEN an IPv6 address carrying a scope id
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"local_dns_records": "fe80::1%eth0 host.lan"})

    # THEN validation fails naming the option
    assert "local-dns-records" in str(exc_info.value)


def test_local_dns_records_expands_short_name_with_local_domain():
    # GIVEN a short hostname and local-domain set
    config = PiholeConfig.model_validate(
        {
            "local_domain": "home.arpa",
            "local_dns_records": "192.168.1.10 host",
        }
    )

    # WHEN the records are parsed
    # THEN the short name is expanded
    assert config.local_dns_records == ("192.168.1.10 host.home.arpa",)


def test_local_dns_records_expands_with_normalised_uppercase_domain():
    # GIVEN uppercase domain and hostname
    config = PiholeConfig.model_validate(
        {
            "local_domain": "Home.Arpa",
            "local_dns_records": "192.168.1.10 NAS",
        }
    )

    # WHEN the records are parsed
    # THEN both are lowercased before expansion
    assert config.local_domain == "home.arpa"
    assert config.local_dns_records == ("192.168.1.10 nas.home.arpa",)


def test_local_dns_records_short_name_without_domain_names_both():
    # GIVEN a short hostname and no local-domain
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"local_dns_records": "192.168.1.10 host"})

    # THEN validation fails naming both options
    message = str(exc_info.value)
    assert "local-dns-records" in message
    assert "local-domain" in message


def test_local_dns_records_normalises_uppercase_hostname():
    # GIVEN an uppercase hostname
    config = PiholeConfig.model_validate({"local_dns_records": "192.168.1.10 NAS.lan"})

    # WHEN the records are parsed
    # THEN the hostname is lowercased
    assert config.local_dns_records == ("192.168.1.10 nas.lan",)


def test_local_dns_records_rejects_non_ascii_before_lowercasing():
    # GIVEN a Kelvin sign that lowercases to ASCII "k"
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"local_dns_records": "192.168.1.10 \u212aas.lan"})

    # THEN validation fails before lowercasing can accept it
    assert "local-dns-records" in str(exc_info.value)


def test_local_dns_records_rejects_single_label_absolute_name():
    # GIVEN a single label ending in a dot with local-domain set
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {
                "local_domain": "home.arpa",
                "local_dns_records": "192.168.1.10 nas.",
            }
        )

    # THEN it is rejected rather than expanded
    message = str(exc_info.value)
    assert "local-dns-records" in message
    assert "nas" in message


def test_local_dns_records_cleared_local_domain_with_short_name_names_both():
    # GIVEN local-domain cleared and a short-name record
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {
                "local_domain": "",
                "local_dns_records": "192.168.1.10 nas",
            }
        )

    # THEN the error names both options
    message = str(exc_info.value)
    assert "local-dns-records" in message
    assert "local-domain" in message


def test_local_dns_records_does_not_duplicate_error_when_local_domain_invalid():
    # GIVEN an invalid local-domain and a short-name record
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {
                "local_domain": "bad_domain",
                "local_dns_records": "192.168.1.10 nas",
            }
        )

    # THEN only the local-domain error is reported
    assert len(exc_info.value.errors()) == 1
    assert exc_info.value.errors()[0]["loc"] == ("local_domain",)


def test_local_dns_records_rejects_invalid_address():
    # GIVEN an invalid address
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"local_dns_records": "999.1.1.1 host.lan"})

    # THEN validation fails naming the option
    assert "local-dns-records" in str(exc_info.value)


@pytest.mark.parametrize(
    "line",
    ["192.168.1.10", "192.168.1.10 host.lan extra"],
    ids=["one-field", "three-fields"],
)
def test_local_dns_records_rejects_wrong_field_count(line: str):
    # GIVEN a line without exactly two fields
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"local_dns_records": line})

    # THEN validation fails naming the option
    assert "local-dns-records" in str(exc_info.value)


def test_local_dns_records_rejects_exact_duplicate():
    # GIVEN the same address and hostname twice
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {"local_dns_records": ("192.168.1.10 host.lan\n192.168.1.10 host.lan")}
        )

    # THEN validation fails naming the option
    assert "local-dns-records" in str(exc_info.value)


def test_local_dns_records_rejects_duplicate_after_normalisation():
    # GIVEN two records that differ only by hostname case
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {"local_dns_records": "192.0.2.1 Host.lan\n192.0.2.1 host.lan"}
        )

    # THEN validation sees the duplicate after lowercasing
    assert "duplicate" in str(exc_info.value)
    assert "local-dns-records" in str(exc_info.value)


def test_local_dns_records_allows_same_hostname_with_two_addresses():
    # GIVEN one hostname with an IPv4 and an IPv6 address
    config = PiholeConfig.model_validate(
        {"local_dns_records": ("192.168.1.10 host.lan\n2001:db8::10 host.lan")}
    )

    # WHEN the records are parsed
    # THEN both are accepted
    assert config.local_dns_records == (
        "192.168.1.10 host.lan",
        "2001:db8::10 host.lan",
    )


# -- Stage 9: conditional-forwarding validation. ------------------

FORWARDING_V4 = "true,192.168.1.0/24,192.168.1.1,lan"
FORWARDING_V6 = "true,2001:db8::/32,2001:4860:4860::8888,example.com"


def test_conditional_forwarding_default_empty_is_none():
    # GIVEN the default conditional-forwarding (empty)
    config = PiholeConfig()

    # WHEN intent_fields is called
    fields = dict(config.intent_fields())

    # THEN the charm manages no forwarding entries
    assert config.conditional_forwarding is None
    assert fields["conditional_forwarding"] is None


def test_conditional_forwarding_none_is_none():
    # GIVEN None as conditional_forwarding (Juju may send None)
    config = PiholeConfig.model_validate({"conditional_forwarding": None})

    # WHEN the model is constructed
    # THEN it normalises to unmanaged
    assert config.conditional_forwarding is None


def test_conditional_forwarding_blank_lines_only_is_none():
    # GIVEN a value with no non-blank lines
    config = PiholeConfig.model_validate({"conditional_forwarding": "\n  \n"})

    # WHEN the model is constructed
    # THEN it is unmanaged
    assert config.conditional_forwarding is None


def test_conditional_forwarding_empty_list_literal_is_managed_empty():
    # GIVEN the literal [] with surrounding whitespace
    config = PiholeConfig.model_validate({"conditional_forwarding": "  []  "})

    # WHEN intent_fields is called
    fields = dict(config.intent_fields())

    # THEN the charm manages an empty list
    assert config.conditional_forwarding == ()
    assert fields["conditional_forwarding"] == ()


def test_conditional_forwarding_accepts_ipv4_and_ipv6_networks():
    # GIVEN one IPv4 and one IPv6 forwarding entry
    config = PiholeConfig.model_validate(
        {
            "conditional_forwarding": (
                "192.168.1.0/24,192.168.1.1,lan\n2001:db8::/32,2001:4860:4860::8888,example.com"
            )
        }
    )

    # WHEN intent_fields is called
    fields = dict(config.intent_fields())

    # THEN both entries are kept in order, always enabled
    assert config.conditional_forwarding == (FORWARDING_V4, FORWARDING_V6)
    assert fields["conditional_forwarding"] == config.conditional_forwarding


def test_conditional_forwarding_accepts_optional_server_port():
    # GIVEN a server carrying a port
    config = PiholeConfig.model_validate(
        {"conditional_forwarding": "192.168.1.0/24,192.168.1.1#5353,lan"}
    )

    # WHEN the entry is parsed
    # THEN the port is preserved
    assert config.conditional_forwarding == ("true,192.168.1.0/24,192.168.1.1#5353,lan",)


def test_conditional_forwarding_trims_fields_and_ignores_blank_lines():
    # GIVEN whitespace around fields and blank lines
    config = PiholeConfig.model_validate(
        {"conditional_forwarding": ("\n  192.168.1.0/24 ,  192.168.1.1#53 ,  Example.LAN.  \n\n")}
    )

    # WHEN the entries are parsed
    # THEN fields are trimmed and normalised, and blank lines ignored
    assert config.conditional_forwarding == ("true,192.168.1.0/24,192.168.1.1#53,example.lan",)


def test_conditional_forwarding_accepts_single_label_domain():
    # GIVEN a single-label domain
    config = PiholeConfig.model_validate(
        {"conditional_forwarding": "192.168.1.0/24,192.168.1.1,lan"}
    )

    # WHEN the entry is parsed
    # THEN the single label is accepted
    assert config.conditional_forwarding == ("true,192.168.1.0/24,192.168.1.1,lan",)


def test_conditional_forwarding_lowercases_and_strips_one_trailing_dot():
    # GIVEN uppercase domain with a trailing dot
    config = PiholeConfig.model_validate(
        {"conditional_forwarding": "192.168.1.0/24,192.168.1.1,HOME.ARPA."}
    )

    # WHEN the entry is parsed
    # THEN the domain is lowercase without the trailing dot
    assert config.conditional_forwarding == ("true,192.168.1.0/24,192.168.1.1,home.arpa",)


def test_conditional_forwarding_canonicalises_addresses():
    # GIVEN IPv6 with leading zeros and uppercase hex
    config = PiholeConfig.model_validate(
        {"conditional_forwarding": ("2001:0db8:0000::/32,2001:0DB8::1,LAN")}
    )

    # WHEN the entry is parsed
    # THEN network, server and domain are canonical text
    assert config.conditional_forwarding == ("true,2001:db8::/32,2001:db8::1,lan",)


def test_conditional_forwarding_rejects_bare_cidr_address():
    # GIVEN a CIDR field without a prefix length
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"conditional_forwarding": "192.168.1.1,192.168.1.1,lan"})

    # THEN validation suggests /32 for one host and names the option
    message = str(exc_info.value)
    assert "conditional-forwarding" in message
    assert "/32" in message


def test_conditional_forwarding_rejects_non_cidr_network():
    # GIVEN a CIDR field that is neither an address nor a network
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"conditional_forwarding": "not-a-cidr,192.168.1.1,lan"})

    # THEN validation fails naming the option
    assert "conditional-forwarding" in str(exc_info.value)


def test_conditional_forwarding_rejects_bare_ipv6_cidr_address():
    # GIVEN a bare IPv6 address without a prefix
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"conditional_forwarding": "2001:db8::1,192.168.1.1,lan"})

    # THEN validation suggests the single-host prefix
    message = str(exc_info.value)
    assert "conditional-forwarding" in message
    assert "/128" in message


@pytest.mark.parametrize("cidr", ["0.0.0.0/0", "::/0"])
def test_conditional_forwarding_rejects_prefix_zero(cidr: str):
    # GIVEN a CIDR with prefix length 0
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"conditional_forwarding": f"{cidr},1.1.1.1,lan"})

    # THEN validation rejects it naming the option and line
    message = str(exc_info.value)
    assert "conditional-forwarding" in message
    assert "prefix length 0" in message


@pytest.mark.parametrize("server", ["0.0.0.0", "::"])
def test_conditional_forwarding_rejects_unspecified_server(server: str):
    # GIVEN an unspecified server address
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"conditional_forwarding": f"192.168.1.0/24,{server},lan"})

    # THEN validation rejects it naming the option and line
    message = str(exc_info.value)
    assert "conditional-forwarding" in message
    assert "unspecified" in message


def test_conditional_forwarding_rejects_host_bits_set():
    # GIVEN a network with host bits set
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"conditional_forwarding": "192.168.1.13/24,192.168.1.1,lan"})

    # THEN validation names the network address to write
    message = str(exc_info.value)
    assert "conditional-forwarding" in message
    assert "192.168.1.0/24" in message


def test_conditional_forwarding_rejects_invalid_prefix():
    # GIVEN an out-of-range prefix length
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"conditional_forwarding": "192.168.1.0/33,192.168.1.1,lan"})

    # THEN validation fails naming the option
    assert "conditional-forwarding" in str(exc_info.value)


def test_conditional_forwarding_rejects_domain_name_as_server():
    # GIVEN a domain name in the server field
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {"conditional_forwarding": "192.168.1.0/24,resolver.example,lan"}
        )

    # THEN validation fails naming the option
    assert "conditional-forwarding" in str(exc_info.value)


def test_conditional_forwarding_rejects_scoped_server_address():
    # GIVEN a scoped IPv6 server address
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"conditional_forwarding": "fe80::/64,fe80::1%eth0,lan"})

    # THEN validation fails naming the option
    assert "conditional-forwarding" in str(exc_info.value)


@pytest.mark.parametrize("port", ["1", "65535"])
def test_conditional_forwarding_accepts_port_boundaries(port: str):
    # GIVEN the inclusive lower and upper valid ports
    # WHEN the entry is parsed
    config = PiholeConfig.model_validate(
        {"conditional_forwarding": f"192.168.1.0/24,192.168.1.1#{port},lan"}
    )

    # THEN the port is preserved
    assert config.conditional_forwarding == (f"true,192.168.1.0/24,192.168.1.1#{port},lan",)


@pytest.mark.parametrize("port", ["0", "65536", "70000", "abc", ""])
def test_conditional_forwarding_rejects_invalid_server_port(port: str):
    # GIVEN an invalid or missing port
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {"conditional_forwarding": f"192.168.1.0/24,192.168.1.1#{port},lan"}
        )

    # THEN validation fails naming the option
    assert "conditional-forwarding" in str(exc_info.value)


def test_conditional_forwarding_rejects_non_ascii_digit_port():
    # GIVEN a Unicode digit that str.isdigit accepts but int rejects
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {"conditional_forwarding": "192.168.1.0/24,192.168.1.1#\u2075,lan"}
        )

    # THEN the port validation message names the option
    message = str(exc_info.value)
    assert "conditional-forwarding" in message
    assert "digits from 1 to 65535" in message


@pytest.mark.parametrize(
    "line",
    [
        "192.168.1.0/24,192.168.1.1",
        "192.168.1.0/24,192.168.1.1,lan,extra",
    ],
    ids=["two-fields", "four-fields"],
)
def test_conditional_forwarding_rejects_wrong_field_count(line: str):
    # GIVEN a line without exactly three fields
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"conditional_forwarding": line})

    # THEN validation fails naming the option and line
    message = str(exc_info.value)
    assert "conditional-forwarding" in message
    assert line in message


def test_conditional_forwarding_rejects_non_ascii_domain():
    # GIVEN a Kelvin sign that lowercases to ASCII "k"
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {"conditional_forwarding": "192.168.1.0/24,192.168.1.1,\u212aan"}
        )

    # THEN validation fails before lowercasing can accept it
    assert "conditional-forwarding" in str(exc_info.value)


def test_conditional_forwarding_rejects_double_trailing_dot_domain():
    # GIVEN a domain ending with two dots
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"conditional_forwarding": "192.168.1.0/24,192.168.1.1,lan.."})

    # THEN validation fails naming the option
    assert "conditional-forwarding" in str(exc_info.value)


def test_conditional_forwarding_rejects_repeated_network_naming_both_lines():
    # GIVEN two lines with the same network
    first = "192.168.1.0/24,192.168.1.1,lan"
    second = "192.168.1.0/24,9.9.9.9,other"
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"conditional_forwarding": f"{first}\n{second}"})

    # THEN validation names both lines
    message = str(exc_info.value)
    assert "conditional-forwarding" in message
    assert first in message
    assert second in message


def test_conditional_forwarding_rejects_duplicate_network_after_canonicalisation():
    # GIVEN the same IPv6 network written two ways
    first = "2001:0db8::/32,192.168.1.1,lan"
    second = "2001:db8::/32,192.168.1.1,other"
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"conditional_forwarding": f"{first}\n{second}"})

    # THEN the canonical network repeats
    assert "conditional-forwarding" in str(exc_info.value)


def test_conditional_forwarding_allows_same_domain_on_two_networks():
    # GIVEN one domain served by two networks
    config = PiholeConfig.model_validate(
        {
            "conditional_forwarding": (
                "192.168.1.0/24,192.168.1.1,example.com\n192.168.2.0/24,192.168.2.1,example.com"
            )
        }
    )

    # WHEN the entries are parsed
    # THEN both are accepted in order
    assert config.conditional_forwarding == (
        "true,192.168.1.0/24,192.168.1.1,example.com",
        "true,192.168.2.0/24,192.168.2.1,example.com",
    )


# -- Stage 9: dhcp-reservations validation. ---------------------------

RESERVATION = "aa:bb:cc:dd:ee:ff,192.168.1.50,pirunas"
OTHER_RESERVATION = "11:22:33:44:55:66,192.168.1.51"


def test_dhcp_reservations_default_empty_is_none():
    # GIVEN the default dhcp-reservations (empty)
    config = PiholeConfig()

    # WHEN intent_fields is called
    fields = dict(config.intent_fields())

    # THEN the charm manages no reservations
    assert config.dhcp_reservations is None
    assert fields["dhcp_reservations"] is None


def test_dhcp_reservations_none_is_none():
    # GIVEN None as dhcp_reservations (Juju may send None)
    config = PiholeConfig.model_validate({"dhcp_reservations": None})

    # WHEN the model is constructed
    # THEN it normalises to unmanaged
    assert config.dhcp_reservations is None


def test_dhcp_reservations_blank_lines_only_is_none():
    # GIVEN a value with no non-blank lines
    config = PiholeConfig.model_validate({"dhcp_reservations": "\n  \n"})

    # WHEN the model is constructed
    # THEN it is unmanaged
    assert config.dhcp_reservations is None


def test_dhcp_reservations_empty_list_literal_is_managed_empty():
    # GIVEN the literal [] with surrounding whitespace
    config = PiholeConfig.model_validate({"dhcp_reservations": "  []  "})

    # WHEN intent_fields is called
    fields = dict(config.intent_fields())

    # THEN the charm manages an empty list
    assert config.dhcp_reservations == ()
    assert fields["dhcp_reservations"] == ()


def test_dhcp_reservations_canonicalises_mac_and_hostname():
    # GIVEN uppercase, mixed separators and a short hostname
    config = PiholeConfig.model_validate(
        {
            "dhcp_reservations": (
                "AA:BB:CC:DD:EE:FF,192.168.1.50,PIRUNAS\n11-22-33-44-55-66,192.168.1.51"
            )
        }
    )

    # WHEN the model is constructed
    # THEN MACs use lowercase colon form, hostnames lowercase, and
    # entries stay in written order
    assert config.dhcp_reservations == (
        "aa:bb:cc:dd:ee:ff,192.168.1.50,pirunas",
        "11:22:33:44:55:66,192.168.1.51",
    )


def test_dhcp_reservations_trims_fields_and_ignores_blank_lines():
    # GIVEN whitespace around fields and blank lines
    config = PiholeConfig.model_validate(
        {
            "dhcp_reservations": (
                "\n  AA-BB-CC-DD-EE-FF , 192.168.1.50 , Pirunas \n\n"
                "  11:22:33:44:55:66 , 192.168.1.51 \n"
            )
        }
    )

    # WHEN the entries are parsed
    # THEN fields are trimmed and blank lines ignored
    assert config.dhcp_reservations == (
        "aa:bb:cc:dd:ee:ff,192.168.1.50,pirunas",
        "11:22:33:44:55:66,192.168.1.51",
    )


def test_dhcp_reservations_does_not_expand_hostname_with_local_domain():
    # GIVEN a local domain and a short reservation hostname
    config = PiholeConfig.model_validate(
        {
            "local_domain": "home.arpa",
            "dhcp_reservations": "AA:BB:CC:DD:EE:FF,192.0.2.10,Nas",
        }
    )

    # WHEN the reservation is parsed
    # THEN the hostname is stored short; the local domain is added only
    # when DHCP clients receive the reservation
    assert config.dhcp_reservations == ("aa:bb:cc:dd:ee:ff,192.0.2.10,nas",)


@pytest.mark.parametrize(
    "line",
    [
        "aa:bb:cc:dd:ee:ff",
        "aa:bb:cc:dd:ee:ff,192.168.1.50,pirunas,extra",
    ],
    ids=["one-field", "four-fields"],
)
def test_dhcp_reservations_rejects_wrong_field_count(line: str):
    # GIVEN a line without two or three fields
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"dhcp_reservations": line})

    # THEN validation fails naming the option and line
    message = str(exc_info.value)
    assert "dhcp-reservations" in message
    assert line in message


@pytest.mark.parametrize(
    "mac",
    [
        "aa:bb:cc:dd:ee",
        "01:aa:bb:cc:dd:ee:ff",
        "aa:bb:cc:dd:ee:gg",
        "aa:bb:cc:dd:ee:*",
        "aa.bb.cc.dd.ee.ff",
        "aabbccddeeff",
        "aa:bb-cc:dd:ee:ff",
    ],
    ids=[
        "five-octets",
        "hardware-type-prefix",
        "non-hex",
        "wildcard",
        "other-separator",
        "no-separator",
        "mixed-separator",
    ],
)
def test_dhcp_reservations_rejects_invalid_mac(mac: str):
    # GIVEN a malformed MAC address
    line = f"{mac},192.168.1.50"
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"dhcp_reservations": line})

    # THEN validation fails naming the option and line
    message = str(exc_info.value)
    assert "dhcp-reservations" in message
    assert line in message


@pytest.mark.parametrize(
    "address",
    ["::1", "192.168.1", "999.1.1.1", "192.168.1.50/24"],
)
def test_dhcp_reservations_rejects_invalid_ipv4(address: str):
    # GIVEN a field that is not an IPv4 address
    line = f"aa:bb:cc:dd:ee:ff,{address}"
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"dhcp_reservations": line})

    # THEN validation fails naming the option and line
    message = str(exc_info.value)
    assert "dhcp-reservations" in message
    assert line in message


def test_dhcp_reservations_rejects_dotted_hostname_naming_the_omit_domain_rule():
    # GIVEN a hostname carrying a domain
    line = "aa:bb:cc:dd:ee:ff,192.168.1.50,pirunas.lan"
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"dhcp_reservations": line})

    # THEN validation says to omit the domain because the local domain
    # is added for DHCP clients
    message = str(exc_info.value)
    assert "dhcp-reservations" in message
    assert line in message
    assert "omit the domain" in message
    assert "local domain" in message


def test_dhcp_reservations_rejects_non_ascii_hostname():
    # GIVEN a Kelvin sign that lowercases to ASCII "k"
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {"dhcp_reservations": "aa:bb:cc:dd:ee:ff,192.168.1.50,\u212aan"}
        )

    # THEN validation fails before lowercasing can accept it
    assert "dhcp-reservations" in str(exc_info.value)


@pytest.mark.parametrize(
    "hostname",
    [
        "",
        "-nas",
        "nas_",
        "a" * 64,
        "nas lan",
        "123",
        "12s",
        "12m",
        "12h",
        "12d",
        "12w",
        "123H",
        "infinite",
        "ignore",
        "INFINITE",
    ],
    ids=[
        "empty",
        "leading-hyphen",
        "underscore",
        "overlong",
        "space",
        "bare-number",
        "seconds",
        "minutes",
        "hours",
        "days",
        "weeks",
        "uppercase-hours",
        "infinite",
        "ignore",
        "uppercase-infinite",
    ],
)
def test_dhcp_reservations_rejects_invalid_hostname(hostname: str):
    # GIVEN an invalid optional hostname
    line = f"aa:bb:cc:dd:ee:ff,192.168.1.50,{hostname}"
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"dhcp_reservations": line})

    # THEN validation fails naming the option and line
    message = str(exc_info.value)
    assert "dhcp-reservations" in message
    assert line in message


@pytest.mark.parametrize(
    "hostname",
    ["123", "12h", "12s", "12m", "12d", "12w", "infinite", "ignore"],
)
def test_dhcp_reservations_rejects_dnsmasq_lease_and_control_names(hostname: str):
    # GIVEN a third field dnsmasq reads as lease time or control
    line = f"aa:bb:cc:dd:ee:ff,192.168.1.50,{hostname}"
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"dhcp_reservations": line})

    # THEN validation says the third field is a name and names the shape
    message = str(exc_info.value)
    assert "dhcp-reservations" in message
    assert line in message
    assert "third field" in message
    assert "time unit" in message
    assert "infinite" in message
    assert "ignore" in message
    assert "not names here" in message


@pytest.mark.parametrize("hostname", ["1a", "3com", "12x"])
def test_dhcp_reservations_accepts_hostname_starting_with_digit_then_letter(hostname: str):
    # GIVEN a name starting with a digit followed by a letter;
    # dnsmasq's parser breaks on the letter and routes it to
    # legal_hostname, which accepts a leading digit
    line = f"aa:bb:cc:dd:ee:ff,192.168.1.50,{hostname}"
    config = PiholeConfig.model_validate({"dhcp_reservations": line})

    # WHEN the entry is parsed
    # THEN the name stays accepted and unchanged
    assert config.dhcp_reservations == (f"aa:bb:cc:dd:ee:ff,192.168.1.50,{hostname}",)


@pytest.mark.parametrize(
    ("address", "reason"),
    [
        ("0.0.0.0", "unspecified address"),
        ("127.0.0.1", "loopback address"),
        ("127.0.0.53", "loopback address"),
        ("224.0.0.1", "multicast address"),
        ("239.255.255.250", "multicast address"),
        ("255.255.255.255", "broadcast address"),
    ],
)
def test_dhcp_reservations_rejects_unusable_address(address: str, reason: str):
    # GIVEN an IPv4 address that cannot be leased to a client
    line = f"aa:bb:cc:dd:ee:ff,{address}"
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"dhcp_reservations": line})

    # THEN validation rejects it with the specific reason
    message = str(exc_info.value)
    assert "dhcp-reservations" in message
    assert line in message
    assert reason in message


def test_dhcp_reservations_rejects_repeated_mac_naming_both_lines():
    # GIVEN two lines with the same MAC, one normalised differently
    first = "AA:BB:CC:DD:EE:FF,192.168.1.50,pirunas"
    second = "aa-bb-cc-dd-ee-ff,192.168.1.51,other"
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"dhcp_reservations": f"{first}\n{second}"})

    # THEN validation names both lines and the repeated MAC
    message = str(exc_info.value)
    assert "dhcp-reservations" in message
    assert first in message
    assert second in message
    assert "repeat MAC" in message


def test_dhcp_reservations_rejects_repeated_ip_naming_both_lines():
    # GIVEN two lines with the same IP
    first = "aa:bb:cc:dd:ee:ff,192.168.1.50,pirunas"
    second = "11:22:33:44:55:66,192.168.1.50,other"
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"dhcp_reservations": f"{first}\n{second}"})

    # THEN validation names both lines and the repeated IP
    message = str(exc_info.value)
    assert "dhcp-reservations" in message
    assert first in message
    assert second in message
    assert "repeat IP" in message


def test_dhcp_reservations_rejects_repeated_hostname_naming_both_lines():
    # GIVEN two lines with the same hostname
    first = "aa:bb:cc:dd:ee:ff,192.168.1.50,nas"
    second = "11:22:33:44:55:66,192.168.1.51,nas"
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"dhcp_reservations": f"{first}\n{second}"})

    # THEN validation names both lines and explains the unique name
    message = str(exc_info.value)
    assert "dhcp-reservations" in message
    assert first in message
    assert second in message
    assert "repeat hostname nas" in message
    assert "one client at a time" in message
    assert "without a name" in message


def test_dhcp_reservations_rejects_repeated_hostname_after_lowercasing():
    # GIVEN two lines whose hostnames differ only in letter case
    first = "aa:bb:cc:dd:ee:ff,192.168.1.50,Nas"
    second = "11:22:33:44:55:66,192.168.1.51,nAs"
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"dhcp_reservations": f"{first}\n{second}"})

    # THEN validation sees the repeated lowercased hostname
    message = str(exc_info.value)
    assert "dhcp-reservations" in message
    assert first in message
    assert second in message
    assert "repeat hostname nas" in message


# -- Stage 9: local-cnames validation. --------------------------------


def test_local_cnames_default_empty_is_none():
    # GIVEN the default local-cnames (empty)
    config = PiholeConfig()

    # WHEN intent_fields is called
    fields = dict(config.intent_fields())

    # THEN the charm manages no CNAME records
    assert config.local_cnames is None
    assert fields["local_cnames"] is None


def test_local_cnames_none_is_none():
    # GIVEN None as local-cnames (Juju may send None)
    config = PiholeConfig.model_validate({"local_cnames": None})

    # THEN it normalises to unmanaged
    assert config.local_cnames is None


def test_local_cnames_model_validate_of_instance_is_unmanaged():
    # GIVEN an existing config instance
    config = PiholeConfig.model_validate(PiholeConfig())

    # THEN raw capture handles non-dict input and leaves aliases unset
    assert config.local_cnames is None


def test_local_cnames_blank_lines_only_is_none():
    # GIVEN a value with no non-blank lines
    config = PiholeConfig.model_validate({"local_cnames": "\n  \n"})

    # THEN it is unmanaged
    assert config.local_cnames is None


def test_local_cnames_empty_list_literal_is_managed_empty():
    # GIVEN the literal [] with surrounding whitespace
    config = PiholeConfig.model_validate({"local_cnames": "  []  "})

    # WHEN intent_fields is called
    fields = dict(config.intent_fields())

    # THEN the charm manages an empty list
    assert config.local_cnames == ()
    assert fields["local_cnames"] == ()


def test_local_cnames_normalises_names_and_keeps_short_names():
    # GIVEN uppercase names, trailing dots, a short alias and a target
    config = PiholeConfig.model_validate(
        {"local_cnames": ("Web.Home.ARPA., Target.HOME.ARPA.\ngrafana,traefik")}
    )

    # WHEN intent_fields is called
    fields = dict(config.intent_fields())

    # THEN names are lowercase without one trailing dot and not expanded
    assert config.local_cnames == (
        "web.home.arpa,target.home.arpa",
        "grafana,traefik",
    )
    assert fields["local_cnames"] == config.local_cnames


@pytest.mark.parametrize("ttl", ["1", "2147483647"])
def test_local_cnames_accepts_ttl_boundaries(ttl: str):
    # GIVEN a TTL at the inclusive boundary
    config = PiholeConfig.model_validate({"local_cnames": f"web.home.arpa,alpha.home.arpa,{ttl}"})

    # THEN it is stored unchanged
    assert config.local_cnames == (f"web.home.arpa,alpha.home.arpa,{ttl}",)


def test_local_cnames_normalises_ttl_without_leading_zeros():
    # GIVEN a TTL written with leading zeros
    config = PiholeConfig.model_validate({"local_cnames": "web.home.arpa,alpha.home.arpa,00300"})

    # THEN it is stored as decimal text without leading zeros
    assert config.local_cnames == ("web.home.arpa,alpha.home.arpa,300",)


def test_local_cnames_trims_fields_and_ignores_blank_lines():
    # GIVEN whitespace around fields and blank lines
    config = PiholeConfig.model_validate(
        {
            "local_cnames": (
                "\n  WEB.home.arpa. , ALPHA.home.arpa. , 00300 \n\n"
                "  other.home.arpa , beta.home.arpa \n"
            )
        }
    )

    # THEN fields are trimmed and normalised, and blank lines ignored
    assert config.local_cnames == (
        "web.home.arpa,alpha.home.arpa,300",
        "other.home.arpa,beta.home.arpa",
    )


def test_local_cnames_accepts_chain_without_loop():
    # GIVEN a chain of aliases that does not loop
    config = PiholeConfig.model_validate({"local_cnames": "a.lan,b.lan\nb.lan,c.lan"})

    # THEN both entries are accepted in order
    assert config.local_cnames == ("a.lan,b.lan", "b.lan,c.lan")


@pytest.mark.parametrize(
    "line",
    ["web.home.arpa", "web.home.arpa,alpha.home.arpa,300,extra"],
    ids=["one-field", "four-fields"],
)
def test_local_cnames_rejects_wrong_field_count(line: str):
    # GIVEN a line without two or three fields
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"local_cnames": line})

    # THEN validation fails naming the option and line
    message = str(exc_info.value)
    assert "local-cnames" in message
    assert line in message


@pytest.mark.parametrize(
    "ttl",
    ["abc", "1.5", "-1", "0", "2147483648", ""],
    ids=["non-numeric", "decimal", "negative", "zero", "too-large", "empty"],
)
def test_local_cnames_rejects_invalid_ttl(ttl: str):
    # GIVEN an invalid optional TTL
    line = f"web.home.arpa,alpha.home.arpa,{ttl}"
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"local_cnames": line})

    # THEN validation fails naming the option and line
    message = str(exc_info.value)
    assert "local-cnames" in message
    assert line in message


@pytest.mark.parametrize("role", ["alias", "target"])
def test_local_cnames_rejects_non_ascii_name(role: str):
    # GIVEN a Kelvin sign that lowercases to ASCII "k"
    bad = "\u212aeb.home.arpa"
    line = f"{bad},alpha.home.arpa" if role == "alias" else f"web.home.arpa,{bad}"
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"local_cnames": line})

    # THEN validation fails before lowercasing can accept it
    assert "local-cnames" in str(exc_info.value)


@pytest.mark.parametrize(
    "name",
    ["", "bad_name.lan", "-bad.lan", "bad..lan", "a" * 64 + ".lan"],
    ids=["empty", "underscore", "leading-hyphen", "double-dot", "overlong"],
)
def test_local_cnames_rejects_invalid_name(name: str):
    # GIVEN an invalid alias or target name
    line = f"{name},alpha.home.arpa"
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"local_cnames": line})

    # THEN validation fails naming the option and line
    message = str(exc_info.value)
    assert "local-cnames" in message
    assert line in message


def test_local_cnames_rejects_repeated_alias_naming_both_lines():
    # GIVEN two lines with the same alias, one written differently
    first = "Web.Home.ARPA.,alpha.home.arpa"
    second = "web.home.arpa,beta.home.arpa"
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"local_cnames": f"{first}\n{second}"})

    # THEN validation names both lines and the repeated alias
    message = str(exc_info.value)
    assert "local-cnames" in message
    assert first in message
    assert second in message
    assert "repeat alias" in message


def test_local_cnames_rejects_self_reference():
    # GIVEN an alias pointing at itself
    line = "self.home.arpa,self.home.arpa"
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"local_cnames": line})

    # THEN validation fails naming the option, line, and loop chain
    message = str(exc_info.value)
    assert "local-cnames" in message
    assert line in message
    assert "loop" in message
    assert "self.home.arpa -> self.home.arpa" in message


def test_local_cnames_rejects_two_line_loop_naming_both_lines():
    # GIVEN two aliases pointing at each other
    first = "a.home.arpa,b.home.arpa"
    second = "b.home.arpa,a.home.arpa"
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"local_cnames": f"{first}\n{second}"})

    # THEN validation names both lines and the loop
    message = str(exc_info.value)
    assert "local-cnames" in message
    assert first in message
    assert second in message
    assert "loop" in message


def test_local_cnames_rejects_three_line_loop_naming_all_lines():
    # GIVEN three aliases forming a loop
    first = "a.home.arpa,b.home.arpa"
    second = "b.home.arpa,c.home.arpa"
    third = "c.home.arpa,a.home.arpa"
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate({"local_cnames": f"{first}\n{second}\n{third}"})

    # THEN validation names every line in the chain and the loop
    message = str(exc_info.value)
    assert "local-cnames" in message
    assert first in message
    assert second in message
    assert third in message
    assert "loop" in message


def test_local_cnames_rejects_alias_matching_full_record_name():
    # GIVEN an alias equal to a full-name local-dns-records hostname
    # Mutation: dropping the full-record comparison accepts it.
    record = "192.0.2.10 alpha.home.arpa"
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {
                "local_dns_records": record,
                "local_cnames": "alpha.home.arpa,beta.home.arpa",
            }
        )

    # THEN validation names the option, alias, other option, and line
    message = str(exc_info.value)
    assert "local-cnames" in message
    assert "would hide hostname 'alpha.home.arpa'" in message
    assert "alpha.home.arpa" in message
    assert "local-dns-records" in message
    assert record in message
    assert "would hide" in message


def test_local_cnames_rejects_alias_matching_short_record_name():
    # GIVEN a short record expanded with local-domain and a matching
    # alias
    record = "192.0.2.10 alpha"
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {
                "local_domain": "home.arpa",
                "local_dns_records": record,
                "local_cnames": "alpha.home.arpa,beta.home.arpa",
            }
        )

    # THEN validation rejects the alias and quotes the raw record line
    message = str(exc_info.value)
    assert "local-cnames" in message
    assert "alpha.home.arpa" in message
    assert "local-dns-records" in message
    assert "line '192.0.2.10 alpha'" in message
    assert "192.0.2.10 alpha.home.arpa" not in message


def test_local_cnames_rejects_alias_matching_reservation_hostname():
    # GIVEN a reservation hostname expanded with local-domain and a
    # matching alias
    # Mutation: dropping the expanded-name compare accepts it.
    reservation = "aa:bb:cc:dd:ee:ff,192.168.1.50,nas"
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {
                "local_domain": "home.arpa",
                "dhcp_reservations": reservation,
                "local_cnames": "nas.home.arpa,alpha.home.arpa",
            }
        )

    # THEN validation names the option, alias, other option, and line
    message = str(exc_info.value)
    assert "local-cnames" in message
    assert "nas.home.arpa" in message
    assert "dhcp-reservations" in message
    assert reservation in message
    assert "would hide" in message


def test_local_cnames_rejects_alias_matching_managed_name_in_other_case():
    # GIVEN mixed case in a full record hostname and its alias
    record = "192.0.2.10 ALPHA.Home.ARPA"
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {
                "local_dns_records": record,
                "local_cnames": "Alpha.Home.ARPA.,beta.home.arpa",
            }
        )

    # THEN validation compares the lowercased names and rejects it
    message = str(exc_info.value)
    assert "local-cnames" in message
    assert "alpha.home.arpa" in message
    assert "local-dns-records" in message


def test_local_cnames_accepts_name_avoiding_records_and_reservations():
    # GIVEN an alias matching no managed record or reservation hostname
    config = PiholeConfig.model_validate(
        {
            "local_domain": "home.arpa",
            "local_dns_records": "192.0.2.10 alpha",
            "dhcp_reservations": (
                "aa:bb:cc:dd:ee:ff,192.168.1.50,nas\n11:22:33:44:55:66,192.168.1.51"
            ),
            "local_cnames": "web.home.arpa,alpha.home.arpa",
        }
    )

    # THEN the alias is accepted; a hostname-less reservation is skipped
    assert config.local_cnames == ("web.home.arpa,alpha.home.arpa",)


def test_local_cnames_does_not_check_unmanaged_dhcp_client_names():
    # GIVEN an alias equal to a DHCP client name the charm does not
    # manage
    config = PiholeConfig.model_validate(
        {
            "local_domain": "home.arpa",
            "local_dns_records": "192.0.2.10 alpha",
            "dhcp_reservations": "aa:bb:cc:dd:ee:ff,192.168.1.50,nas",
            "local_cnames": "laptop.home.arpa,alpha.home.arpa",
        }
    )

    # THEN it is accepted because the charm does not know that client
    assert config.local_cnames == ("laptop.home.arpa,alpha.home.arpa",)


def test_local_cnames_rejects_short_reservation_under_default_lan():
    # GIVEN no local-domain and a reservation with a short hostname
    # Mutation: comparing only the bare name accepts it.
    reservation = "aa:bb:cc:dd:ee:ff,192.0.2.20,alpha"
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {
                "dhcp_reservations": reservation,
                "local_cnames": "alpha.lan,beta.lan",
            }
        )

    # THEN the alias under the assumed default lan is rejected
    message = str(exc_info.value)
    assert "local-cnames" in message
    assert "alpha.lan" in message
    assert "dhcp-reservations" in message
    assert "assuming the unit's local domain is 'lan'" in message
    assert "local-domain" in message
    assert "rename the alias" in message


def test_local_cnames_rejects_short_reservation_under_default_lan_other_case():
    # GIVEN no local-domain and mixed case in the reservation and alias
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {
                "dhcp_reservations": "aa:bb:cc:dd:ee:ff,192.0.2.20,Alpha",
                "local_cnames": "ALPHA.LAN.,beta.lan",
            }
        )

    # THEN the lowercased names match under the assumed default lan
    # Mutation: comparing case-sensitively accepts it.
    message = str(exc_info.value)
    assert "alpha.lan" in message
    assert "assuming the unit's local domain is 'lan'" in message


def test_local_cnames_accepts_alias_with_different_first_label():
    # GIVEN a short reservation hostname and an alias with another label
    # Mutation: rejecting any alias under lan rejects it.
    config = PiholeConfig.model_validate(
        {
            "dhcp_reservations": "aa:bb:cc:dd:ee:ff,192.0.2.20,alpha",
            "local_cnames": "gamma.lan,beta.lan",
        }
    )

    # THEN the alias is accepted
    assert config.local_cnames == ("gamma.lan,beta.lan",)


def test_local_cnames_rejects_bare_alias_matching_reservation_without_domain():
    # GIVEN no local-domain and an alias equal to the hostname
    # Mutation: comparing only under the domain accepts it.
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {
                "dhcp_reservations": "aa:bb:cc:dd:ee:ff,192.0.2.20,alpha",
                "local_cnames": "alpha,beta.lan",
            }
        )

    # THEN the bare alias is rejected
    message = str(exc_info.value)
    assert "local-cnames" in message
    assert "alpha" in message
    assert "dhcp-reservations" in message
    assert "would hide" in message


def test_local_cnames_shadow_error_quotes_raw_reservation_line():
    # GIVEN a raw reservation line that differs from its stored form
    raw = "AA-BB-CC-DD-EE-FF, 192.168.1.50, Pirunas"
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {
                "local_domain": "home.arpa",
                "dhcp_reservations": raw,
                "local_cnames": "pirunas.home.arpa,beta.home.arpa",
            }
        )

    # THEN the error quotes the raw line, not the canonical stored entry
    message = str(exc_info.value)
    assert f"line {raw!r}" in message
    assert "aa:bb:cc:dd:ee:ff,192.168.1.50,pirunas" not in message


def test_local_cnames_rejects_bare_alias_matching_reservation_other_case():
    # GIVEN mixed case in the reservation hostname and bare alias
    # Mutation: comparing case-sensitively accepts it.
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {
                "dhcp_reservations": "aa:bb:cc:dd:ee:ff,192.0.2.20,Alpha",
                "local_cnames": "ALPHA,beta.lan",
            }
        )

    # THEN the lowercased bare names match and the alias is rejected
    assert "alpha" in str(exc_info.value)
    assert "dhcp-reservations" in str(exc_info.value)


def test_local_cnames_rejects_bare_alias_matching_reservation_with_domain():
    # GIVEN local-domain set and a bare alias equal to the hostname
    # Mutation: dropping the reservation bare comparison accepts it.
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {
                "local_domain": "home.arpa",
                "dhcp_reservations": "aa:bb:cc:dd:ee:ff,192.0.2.20,alpha",
                "local_cnames": "alpha,beta.home.arpa",
            }
        )

    # THEN the bare alias is rejected
    message = str(exc_info.value)
    assert "alpha" in message
    assert "dhcp-reservations" in message
    assert "would hide" in message


def test_local_cnames_accepts_bare_alias_with_different_reservation_name():
    # GIVEN a bare alias matching no reservation hostname
    # Mutation: rejecting every bare alias rejects it.
    config = PiholeConfig.model_validate(
        {
            "dhcp_reservations": "aa:bb:cc:dd:ee:ff,192.0.2.20,alpha",
            "local_cnames": "gamma,beta.lan",
        }
    )

    # THEN the alias is accepted
    assert config.local_cnames == ("gamma,beta.lan",)


def test_local_cnames_accepts_bare_alias_over_short_record_name():
    # GIVEN a short record expanded with local-domain and a bare alias
    # Mutation: adding bare record candidates rejects this.
    config = PiholeConfig.model_validate(
        {
            "local_domain": "home.arpa",
            "local_dns_records": "192.0.2.10 alpha",
            "local_cnames": "alpha,beta.home.arpa",
        }
    )

    # THEN the bare alias is accepted; only the full name is served
    assert config.local_cnames == ("alpha,beta.home.arpa",)


def test_local_cnames_accepts_bare_alias_over_full_record():
    # GIVEN a record written in full and a bare alias equal to its
    # first label
    # Mutation: adding bare record candidates rejects this.
    config = PiholeConfig.model_validate(
        {
            "local_domain": "home.arpa",
            "local_dns_records": "192.0.2.10 alpha.home.arpa",
            "local_cnames": "alpha,beta.home.arpa",
        }
    )

    # THEN the bare alias is accepted because dnsmasq serves only the
    # written name
    assert config.local_cnames == ("alpha,beta.home.arpa",)


def test_local_cnames_accepts_bare_alias_with_different_short_record_name():
    # GIVEN a short record and a bare alias matching no record name
    config = PiholeConfig.model_validate(
        {
            "local_domain": "home.arpa",
            "local_dns_records": (
                "192.0.2.10 alpha\n192.0.2.11 alpha.other.com\n192.0.2.12 sub.alpha.home.arpa"
            ),
            "local_cnames": "gamma,beta.home.arpa",
        }
    )

    # THEN the alias is accepted for other-domain and multi-label
    # records
    assert config.local_cnames == ("gamma,beta.home.arpa",)


def test_local_cnames_accepts_default_reservation_alias_under_other_domain():
    # GIVEN a short reservation hostname and an alias under another
    # domain
    config = PiholeConfig.model_validate(
        {
            "dhcp_reservations": "aa:bb:cc:dd:ee:ff,192.0.2.20,alpha",
            "local_cnames": "alpha.example.com,beta.lan",
        }
    )

    # THEN the alias is accepted; it hides nothing on a default unit
    assert config.local_cnames == ("alpha.example.com,beta.lan",)


def test_local_cnames_uses_configured_local_domain_not_default_lan():
    # GIVEN local-domain set and a reservation with a short hostname
    # Mutation: always assuming lan rejects the lan alias or accepts
    # the configured one.
    reservation = "aa:bb:cc:dd:ee:ff,192.0.2.20,alpha"
    config = PiholeConfig.model_validate(
        {
            "local_domain": "example.com",
            "dhcp_reservations": reservation,
            "local_cnames": "alpha.lan,beta.lan",
        }
    )

    # THEN the alias under lan is accepted
    assert config.local_cnames == ("alpha.lan,beta.lan",)

    # AND the alias under the configured domain is rejected
    with pytest.raises(pydantic.ValidationError) as exc_info:
        PiholeConfig.model_validate(
            {
                "local_domain": "example.com",
                "dhcp_reservations": reservation,
                "local_cnames": "alpha.example.com,beta.lan",
            }
        )
    message = str(exc_info.value)
    assert "alpha.example.com" in message
    assert "dhcp-reservations" in message
