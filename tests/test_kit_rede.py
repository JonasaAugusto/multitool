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


# -- URL -----------------------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("site.test", "https://site.test"),
        ("  site.test/a?b=1  ", "https://site.test/a?b=1"),
        ("site.test:8080/a", "https://site.test:8080/a"),
        ("http://site.test/a#parte", "http://site.test/a"),
        ("HTTP://SITE.test", "http://site.test"),
        ("https://ação.test", "https://xn--ao-siap.test"),
        (f"http://[{PUBLIC_V6}]:81/", f"http://[{PUBLIC_V6}]:81/"),
    ],
)
def test_accepted_urls(text, expected):
    url = net.parse_url(text)
    assert url.copy_with(host=url.raw_host.decode()) == expected


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "Informe"),
        ("a b", "inválido"),
        ("http://a b.test", "inválido"),
        ("http://site.test/\x00", "inválido"),
        ("http://", "inválido"),
        ("http://[", "inválido"),
        ("http://site.test:0", "inválido"),
        ("http://site.test:65536", "inválido"),
        ("http://site.test:abc", "inválido"),
        ("ftp://site.test/a", "http ou https"),
        ("file:///etc/passwd", "http ou https"),
        ("javascript:alert(1)", "http ou https"),
        ("http://user:senha@site.test", "usuário ou senha"),
        ("http://site.test\\@outro.test", "usuário ou senha"),
        ("http://site.test/" + "a" * net.MAX_URL_CHARS, "longo demais"),
    ],
)
def test_rejected_urls(text, message):
    with pytest.raises(net.NetError, match=message):
        net.parse_url(text)


@pytest.mark.parametrize(
    "host",
    [
        "localhost",
        "localhost:8000",
        "LOCALHOST.",
        "api.localhost",
        "impressora.local",
        "Impressora.LOCAL",
        "impressora.local.",
        "impressora.local..",
        "impressora。local",
        "local",
        "metadata.google.internal",
        "nas.lan",
        "roteador.home.arpa",
    ],
)
def test_local_names_are_blocked_before_dns(host):
    with pytest.raises(net.NetError, match="bloqueados"):
        net.parse_url(f"http://{host}/")


def test_names_that_only_look_local_are_accepted():
    for host in ("local.test", "meulocal.test", "notlocalhost", "lan.test"):
        assert net.parse_url(host).host == host


@pytest.mark.parametrize(
    "host",
    [
        "2130706433",
        "0x7f000001",
        "0X7F.1",
        "127.1",
        "0177.0.0.1",
        "127.0.0.1.",
        "１２７.0.0.1",
        "134744072",  # 8.8.8.8: a forma é recusada mesmo quando o IP é público
        "[::1%25lo]",
        "[fe80::1%eth0]",
        f"[{PUBLIC_V6}%251]",
        "impressora%2elocal",
    ],
)
def test_disguised_ip_and_encoded_names_are_refused(host):
    with pytest.raises(net.NetError, match="inválido"):
        net.parse_url(f"http://{host}/")


def test_scheme_is_required_when_not_assumed():
    with pytest.raises(net.NetError):
        net.parse_url("site.test", assume_https=False)


def test_join_url():
    base = net.parse_url("https://site.test/pasta/pagina")
    assert net.join_url(base, " estilo.css#x ") == "https://site.test/pasta/estilo.css"
    assert net.join_url(str(base), "/a b.css") == "https://site.test/a%20b.css"
    assert net.join_url(base, "//outro.test/x") == "https://outro.test/x"


@pytest.mark.parametrize(
    "link",
    [
        "http://[",
        "data:text/css,a",
        "file:///c:/x",
        "//NAS.Local./x",
        "http://u:p@site.test",
        "http://2130706433/",
        "x" * net.MAX_URL_CHARS,
    ],
)
def test_join_url_applies_the_same_rules(link):
    with pytest.raises(net.NetError):
        net.join_url("https://site.test/", link)
