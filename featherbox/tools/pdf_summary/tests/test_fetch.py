"""Downloads do resumidor. Nenhum teste usa a rede: DNS e HTTP são simulados."""

import asyncio
import gzip

import httpx
import pytest

from featherbox_kit.net import NetError, is_public, parse_url

from .. import fetch

PUBLIC = "93.184.216.34"


def respond(status: int = 200, body: bytes = b"", **headers):
    async def stream():
        yield body

    named = {key.replace("_", "-"): value for key, value in headers.items()}
    return httpx.Response(status, headers=named, content=stream())


def get(url, handler, table=None, **options):
    table = table or {"site.test": [PUBLIC]}

    async def resolve(host, port):
        if host not in table:
            raise OSError("desconhecido")
        return table[host]

    transport = httpx.MockTransport(handler)
    return asyncio.run(fetch.fetch(url, resolver=resolve, transport=transport, **options))


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "0.0.0.0",
        "10.1.2.3",
        "172.16.0.1",
        "192.168.0.1",
        "169.254.169.254",
        "100.64.0.1",
        "224.0.0.1",
        "255.255.255.255",
        "::1",
        "::",
        "fe80::1",
        "fec0::1",
        "fd00::1",
        "ff0e::1",
        "::ffff:127.0.0.1",
        "::127.0.0.1",
        "64:ff9b::7f00:1",
        "2002:7f00:1::",
        "isto-nao-e-ip",
    ],
)
def test_blocks_non_public_addresses(address):
    assert not is_public(address)


def test_accepts_public_addresses():
    assert is_public(PUBLIC) and is_public("2606:4700::1111")


@pytest.mark.parametrize(
    "url",
    [
        "",
        "file:///etc/passwd",
        "ftp://site.test/a",
        "http://user:senha@site.test",
        "http://localhost:8000",
        "http://api.localhost",
        "http://impressora.local",
        "http://a b.test",
    ],
)
def test_rejects_urls(url):
    with pytest.raises(NetError):
        parse_url(url)


@pytest.mark.parametrize(
    "url", ["http://127.0.0.1/", "http://[::1]/", "http://169.254.169.254/latest"]
)
def test_literal_local_ip_is_never_requested(url):
    def handler(request):
        raise AssertionError("não deveria conectar")

    with pytest.raises(NetError, match="bloqueados"):
        get(url, handler)


def test_any_private_dns_answer_blocks():
    table = {"site.test": [PUBLIC, "10.0.0.5"]}
    with pytest.raises(NetError, match="bloqueados"):
        get("http://site.test", lambda r: respond(), table)


def test_connects_to_checked_ip_with_original_host_and_sni():
    seen = []

    def handler(request):
        seen.append(request)
        return respond(body=b"ola", content_type="text/plain; charset=utf-8")

    result = get("https://site.test:8443/a?x=1", handler)
    assert result.data == b"ola" and result.content_type == "text/plain"
    assert result.url == "https://site.test:8443/a?x=1"
    assert seen[0].url.host == PUBLIC and seen[0].url.port == 8443
    assert seen[0].headers["host"] == "site.test:8443"
    assert seen[0].extensions["sni_hostname"] == "site.test"


def test_redirects_are_revalidated():
    table = {"site.test": [PUBLIC], "interno.test": ["192.168.1.1"]}
    with pytest.raises(NetError, match="bloqueados"):
        get("http://site.test", lambda r: respond(302, location="http://interno.test/x"), table)
    with pytest.raises(NetError, match="demais"):
        get("http://site.test", lambda r: respond(302, location="/de-novo"))
    with pytest.raises(NetError, match="http ou https"):
        get("http://site.test", lambda r: respond(302, location="file:///c:/x"))


def test_size_limits_including_compressed():
    with pytest.raises(NetError, match="grande demais"):
        get("http://site.test", lambda r: respond(body=b"x" * 2000), max_bytes=1000)
    bomb = gzip.compress(b"0" * 1_000_000)

    def compressed(body):
        return lambda r: respond(body=body, content_encoding="gzip")

    with pytest.raises(NetError, match="grande demais"):
        get("http://site.test", compressed(bomb), max_bytes=10_000)
    assert get("http://site.test", compressed(gzip.compress(b"texto"))).data == b"texto"


def test_http_and_connection_errors():
    with pytest.raises(NetError, match="404"):
        get("http://site.test", lambda r: respond(404))

    def refuse(request):
        raise httpx.ConnectError("x", request=request)

    with pytest.raises(NetError, match="conectar"):
        get("http://site.test", refuse)
    with pytest.raises(NetError, match="encontrar"):
        get("http://outro.test", refuse)


@pytest.mark.parametrize("status", [204, 206])
def test_only_status_200_is_accepted(status):
    with pytest.raises(NetError, match=str(status)):
        get("http://site.test", lambda r: respond(status, b"parte"))


def test_total_timeout():
    async def stuck(request):
        await asyncio.sleep(5)

    with pytest.raises(NetError, match="site demorou demais"):
        get("http://site.test", stuck, total_timeout=0.2)
