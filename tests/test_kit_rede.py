"""Rede do kit: endereços internos recusados. Nenhum teste usa a rede: DNS e HTTP são simulados."""

from __future__ import annotations

import pytest

from featherbox_kit import net

PUBLIC = "93.184.216.34"
PUBLIC_V6 = "2606:4700:4700::1111"


# -- endereço IP ---------------------------------------------------------------
@pytest.mark.parametrize(
    "address",
    [
        "0.0.0.0",
        "10.1.2.3",
        "100.64.0.1",
        "127.0.0.1",
        "169.254.169.254",
        "172.16.0.1",
        "192.168.0.1",
        "198.18.0.1",
        "203.0.113.1",
        "224.0.0.1",
        "240.0.0.1",
        "255.255.255.255",
        "::",
        "::1",
        "fc00::1",
        "fd00::1",
        "fe80::1",
        "fe80::1%3",
        "fec0::1",
        "ff02::1",
        "ff0e::1",
        "2001:db8::1",
        "5f00::1",
        # IPv4 dentro de IPv6
        "::127.0.0.1",
        "::ffff:127.0.0.1",
        "::ffff:10.0.0.1",
        "2002:7f00:1::",
        "2002:0808:0808::",
        "2001:0:808:808::1",
        # não é IP
        "",
        "nome",
        "2130706433",
        "0x7f000001",
        "127.1",
        "0177.0.0.1",
    ],
)
def test_non_public_addresses(address):
    assert not net.is_public(address)


@pytest.mark.parametrize("address", [PUBLIC, "8.8.8.8", PUBLIC_V6, "::ffff:8.8.8.8"])
def test_public_addresses(address):
    assert net.is_public(address)


@pytest.mark.parametrize(
    "inner", ["127.0.0.1", "10.0.0.1", "192.168.1.1", "169.254.169.254", "0.0.0.0", "224.0.0.1"]
)
def test_nat64_of_internal_ipv4_is_refused(inner):
    assert not net.is_public(f"64:ff9b::{inner}")


def test_nat64_is_judged_by_the_inner_ipv4():
    assert net.is_public("64:ff9b::8.8.8.8")
    # O prefixo de NAT64 de uso local (RFC 8215) aponta para dentro da rede.
    assert not net.is_public("64:ff9b:1::8.8.8.8")


@pytest.mark.parametrize("address", ["::1%1", f"{PUBLIC_V6}%3", "::ffff:8.8.8.8%3"])
def test_address_with_zone_is_refused(address):
    assert not net.is_public(address)
