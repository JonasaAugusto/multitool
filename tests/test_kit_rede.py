"""Rede do kit: endereços internos recusados. Nenhum teste usa a rede: DNS e HTTP são simulados."""

from __future__ import annotations

import asyncio
import gzip
import socket
import tracemalloc
import zlib

import httpcore
import httpx
import pytest

from featherbox_kit import net

PUBLIC = "93.184.216.34"
PUBLIC_V6 = "2606:4700:4700::1111"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("o teste tentou usar a rede")

    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.setattr(asyncio.BaseEventLoop, "create_connection", refuse)


def resolver_for(table=None):
    """DNS falso. Uma lista de listas responde uma por consulta, como numa troca de DNS."""
    answers = {"site.test": [PUBLIC], **(table or {})}
    calls = []

    async def resolve(host, port):
        calls.append((host, port))
        if host not in answers:
            raise OSError("desconhecido")
        found = answers[host]
        return found.pop(0) if found and isinstance(found[0], list) else found

    resolve.calls = calls
    return resolve


def respond(status=200, body=b"", chunk=65536, **headers):
    async def stream():
        for start in range(0, len(body), chunk):
            yield body[start : start + chunk]

    named = {key.replace("_", "-"): value for key, value in headers.items()}
    return httpx.Response(status, headers=named, content=stream())


def get(url, handler, table=None, **options):
    options = {"max_bytes": 1000, "accept": "text/html", "resolver": resolver_for(table), **options}
    return asyncio.run(net.fetch(url, transport=httpx.MockTransport(handler), **options))


def never(request):
    raise AssertionError("não deveria conectar")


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


# -- conexão -------------------------------------------------------------------
def test_connects_to_the_checked_ip_with_original_host_and_sni():
    seen = []

    def handler(request):
        seen.append(request)
        return respond(body="olá".encode(), content_type="Text/HTML; charset=utf-8")

    resolver = resolver_for()
    result = get("https://site.test:8443/a?x=1#z", handler, resolver=resolver, user_agent="Teste")
    assert result == net.Download(
        "https://site.test:8443/a?x=1", 200, "text/html", "utf-8", "olá".encode()
    )
    assert resolver.calls == [("site.test", 8443)]
    (request,) = seen
    assert request.url == f"https://{PUBLIC}:8443/a?x=1"
    assert request.extensions["sni_hostname"] == "site.test"
    sent = {name: request.headers[name] for name in ("host", "user-agent", "accept")}
    assert sent == {"host": "site.test:8443", "user-agent": "Teste", "accept": "text/html"}


def test_ipv6_connection():
    seen = []

    def handler(request):
        seen.append((request.url.host, request.headers["host"]))
        return respond()

    get("http://site.test", handler, {"site.test": [PUBLIC_V6]})
    get(f"http://[{PUBLIC_V6}]:81/", handler)
    get("http://site.test", handler, {"site.test": ["64:ff9b::808:808"]})
    assert seen == [
        (PUBLIC_V6, "site.test"),
        (PUBLIC_V6, f"[{PUBLIC_V6}]:81"),
        ("64:ff9b::808:808", "site.test"),
    ]


INTERNAL_IPS = [
    "127.0.0.1",
    "169.254.169.254",
    "192.168.1.1",
    "::1",
    "fd00::1",
    "fe80::1",
    "::ffff:10.0.0.1",
    "64:ff9b::7f00:1",
    "64:ff9b::a9fe:a9fe",
    "64:ff9b:1::808:808",
    "2002:7f00:1::",
]


def literal(address):
    return f"http://[{address}]/" if ":" in address else f"http://{address}/"


@pytest.mark.parametrize("address", INTERNAL_IPS)
def test_internal_ip_is_never_requested(address):
    with pytest.raises(net.NetError, match="bloqueados"):
        get(literal(address), never)


@pytest.mark.parametrize("address", [*INTERNAL_IPS, "fe80::1%3", "lixo"])
@pytest.mark.parametrize("position", [0, 1])
def test_one_internal_dns_answer_blocks_the_name(address, position):
    answer = [PUBLIC]
    answer.insert(position, address)
    with pytest.raises(net.NetError, match="bloqueados"):
        get("http://site.test", never, {"site.test": answer})


def test_dns_failures():
    with pytest.raises(net.NetError, match="encontrar o servidor outro.test"):
        get("http://outro.test", never)
    with pytest.raises(net.NetError, match="encontrar"):
        get("http://site.test", never, {"site.test": []})

    async def stuck(host, port):
        await asyncio.sleep(60)

    with pytest.raises(net.NetError, match="encontrar"):
        get("http://site.test", never, resolver=stuck, request_timeout=0.05)


def test_system_resolver_keeps_every_address(monkeypatch):
    found = [(0, 0, 0, "", (PUBLIC, 80)), (0, 0, 0, "", (PUBLIC, 80)), (0, 0, 0, "", ("::1", 80))]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: found)
    assert asyncio.run(net.resolve_host("site.test", 80)) == [PUBLIC, "::1"]
    with pytest.raises(net.NetError, match="bloqueados"):
        get("http://site.test", never, resolver=net.resolve_host)


def test_http_and_connection_errors():
    with pytest.raises(net.NetError, match="HTTP 404"):
        get("http://site.test", lambda r: respond(404))
    assert get("http://site.test", lambda r: respond(204)).status == 204

    for error, message in (
        (httpx.ConnectError, "conectar a site.test"),
        (httpx.ReadTimeout, "demorou"),
        (httpx.ReadError, "comunicação"),
    ):

        def fail(request, error=error):
            raise error("x", request=request)

        with pytest.raises(net.NetError, match=message):
            get("http://site.test", fail)


@pytest.mark.parametrize("error", [httpx.ConnectError, httpx.ConnectTimeout])
def test_connection_failure_tries_the_next_address(error):
    tried = []

    def handler(request):
        tried.append(request.url.host)
        if request.url.host != PUBLIC_V6:
            raise error("x", request=request)
        return respond(body=b"ok")

    answer = [PUBLIC_V6, PUBLIC, "8.8.8.8", "1.1.1.1"]
    assert get("http://site.test", handler, {"site.test": answer}).data == b"ok"
    assert tried == [PUBLIC, "8.8.8.8", PUBLIC_V6]


def test_total_time_belongs_to_the_caller():
    async def stuck(request):
        await asyncio.sleep(60)

    async def call():
        async with asyncio.timeout(0.05):
            await net.fetch(
                "site.test",
                max_bytes=1,
                accept="*/*",
                resolver=resolver_for(),
                transport=httpx.MockTransport(stuck),
            )

    with pytest.raises(TimeoutError):
        asyncio.run(call())


def test_received_size_limit():
    assert get("http://site.test", lambda r: respond(body=b"x" * 1000)).data == b"x" * 1000
    with pytest.raises(net.NetError, match="grande demais"):
        get("http://site.test", lambda r: respond(body=b"x" * 1001))
    with pytest.raises(net.NetError, match=r"limite de 2 MB"):
        get(
            "http://site.test",
            lambda r: respond(content_length=str(2**21 + 1)),
            max_bytes=2**21,
        )


@pytest.mark.parametrize(
    ("encoding", "compress"),
    [("gzip", gzip.compress), ("X-GZip", gzip.compress), ("deflate", zlib.compress)],
)
@pytest.mark.parametrize("chunk", [1, 65536])
def test_compressed_content(encoding, compress, chunk):
    for size, fits in ((1000, True), (1001, False)):
        body = compress(b"a" * size)

        def handler(request, body=body):
            return respond(body=body, chunk=chunk, content_encoding=encoding)

        if fits:
            assert get("http://site.test", handler).data == b"a" * size
        else:
            with pytest.raises(net.NetError, match="grande demais"):
                get("http://site.test", handler)


def test_compression_bomb_stops_at_the_limit():
    bomb = gzip.compress(b"0" * 50_000_000)
    limit = 100_000
    assert len(bomb) < limit
    tracemalloc.start()
    try:
        with pytest.raises(net.NetError, match="grande demais"):
            get(
                "http://site.test",
                lambda r: respond(body=bomb, content_encoding="gzip"),
                max_bytes=limit,
            )
        assert tracemalloc.get_traced_memory()[1] < 5_000_000
    finally:
        tracemalloc.stop()


def test_received_limit_also_applies_to_compressed_content():
    """Bytes depois do fim do gzip não viram conteúdo, mas contam no recebido."""
    body = gzip.compress(b"ok") + b"x" * 2000
    with pytest.raises(net.NetError, match="grande demais"):
        get("http://site.test", lambda r: respond(body=body, chunk=100, content_encoding="gzip"))


@pytest.mark.parametrize(
    ("encoding", "message"),
    [("br", "compressão não suportada"), ("gzip, gzip", "não suportada"), ("gzip", "inválidos")],
)
def test_unknown_or_broken_compression(encoding, message):
    with pytest.raises(net.NetError, match=message):
        get("http://site.test", lambda r: respond(body=b"texto", content_encoding=encoding))


# -- redirecionamento ----------------------------------------------------------
@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
@pytest.mark.parametrize(
    ("location", "message"),
    [
        *((literal(address), "bloqueados") for address in INTERNAL_IPS),
        ("http://interno.test/x", "bloqueados"),
        ("http://nat64.test/x", "bloqueados"),
        ("//impressora.local/", "bloqueados"),
        ("http://LOCALHOST./", "bloqueados"),
        ("http://2130706433/", "inválido"),
        ("http://u:p@site.test/", "usuário ou senha"),
        ("file:///c:/x", "http ou https"),
        ("http://[", "inválido"),
        ("", "sem informar"),
    ],
)
def test_redirect_is_revalidated(status, location, message):
    hits = []

    def handler(request):
        hits.append(request)
        return respond(status, location=location)

    table = {"interno.test": ["192.168.1.1"], "nat64.test": ["64:ff9b::c0a8:101"]}
    with pytest.raises(net.NetError, match=message):
        get("https://site.test", handler, table)
    assert len(hits) == 1


def test_dns_change_between_redirects_is_caught():
    """O segundo acesso ao mesmo nome é conferido de novo, com a resposta nova."""
    resolver = resolver_for({"site.test": [[PUBLIC], ["127.0.0.1"]]})
    hits = []

    def handler(request):
        hits.append(request.url.host)
        return respond(302, location="/de-novo")

    with pytest.raises(net.NetError, match="bloqueados"):
        get("http://site.test", handler, resolver=resolver)
    assert hits == [PUBLIC]


def test_redirect_limit():
    hits = []

    def handler(request):
        hits.append(request.url.path)
        number = len(hits)
        return respond(302, location=f"/{number}") if number <= limit else respond(body=b"fim")

    limit = net.MAX_REDIRECTS
    assert get("http://site.test/0", handler).url == "http://site.test/5"
    hits.clear()
    limit += 1
    with pytest.raises(net.NetError, match="demais"):
        get("http://site.test/0", handler)
    assert len(hits) == net.MAX_REDIRECTS + 1


def test_cookies_are_not_sent_after_a_redirect():
    seen = []

    def handler(request):
        seen.append(request.headers)
        if len(seen) == 1:
            return respond(302, location="/b", set_cookie="a=1; Path=/")
        return respond()

    get("http://site.test/a", handler)
    assert len(seen) == 2 and "cookie" not in seen[1]


# -- só o código de resposta, de um endereço escolhido pela pessoa -------------
def status_of(url, handler, table=None):
    resolver = resolver_for(table)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await net.status(client, url, resolver=resolver)

    return asyncio.run(run()), resolver


def pages(table, hits):
    """Cada endereço responde um código ou redireciona para o texto dado."""

    def handler(request):
        host = request.headers["host"]
        hits.append((request.url.host, host, request.url.path))
        reply = table[f"{request.url.scheme}://{host}{request.url.path}"]
        return respond(reply) if isinstance(reply, int) else respond(302, location=reply)

    return handler


def test_status_of_an_internal_address_follows_internal_redirects():
    hits = []
    table = {
        "http://192.168.0.10/": "/entrar",
        "http://192.168.0.10/entrar": "http://painel.local:8080/",
        "http://painel.local:8080/": 204,
    }
    found, _ = status_of("http://192.168.0.10/", pages(table, hits), {"painel.local": ["10.0.0.7"]})
    assert found == 204
    assert [hit[2] for hit in hits] == ["/", "/entrar", "/"]


@pytest.mark.parametrize(
    "location",
    [
        "http://192.168.0.1/reiniciar",
        "http://[::1]/",
        "http://interno.test/",
        "http://roteador.local/",
        "http://2130706433/",
        "ftp://site.test/",
    ],
)
def test_status_refuses_a_redirect_from_outside_to_the_internal_network(location):
    hits = []
    table = {"https://site.test/": location}
    with pytest.raises(net.NetError, match="Redirecionamento recusado"):
        status_of("https://site.test/", pages(table, hits), {"interno.test": ["192.168.1.1"]})
    assert hits == [("site.test", "site.test", "/")]


def test_status_refuses_the_internal_network_later_in_the_chain():
    """Vale também quando o caminho começou dentro e passou por fora."""
    hits = []
    table = {
        "http://192.168.0.10/": "https://site.test/",
        "https://site.test/": "http://192.168.0.10/apagar",
    }
    with pytest.raises(net.NetError, match="Redirecionamento recusado"):
        status_of("http://192.168.0.10/", pages(table, hits))
    assert [hit[2] for hit in hits] == ["/", "/"]


def test_status_follows_public_redirects_on_the_checked_ip():
    hits = []
    table = {
        "http://site.test/": "https://outro.test/a",
        "https://outro.test/a": "/b",
        "https://outro.test/b": 503,
    }
    other = "93.184.216.35"
    found, resolver = status_of("http://site.test/", pages(table, hits), {"outro.test": [other]})
    assert found == 503
    # A conexão vai ao IP conferido, com o nome no cabeçalho e no certificado.
    assert hits == [
        ("site.test", "site.test", "/"),
        (other, "outro.test", "/a"),
        (other, "outro.test", "/b"),
    ]
    assert resolver.calls == [("site.test", 80), ("outro.test", 443), ("outro.test", 443)]


def test_status_checks_the_name_again_at_every_redirect():
    hits = []
    table = {"http://site.test/": "http://outro.test/a", "http://outro.test/a": "/b"}
    answers = {"outro.test": [["93.184.216.35"], ["127.0.0.1"]]}
    with pytest.raises(net.NetError, match="Redirecionamento recusado"):
        status_of("http://site.test/", pages(table, hits), answers)
    assert [hit[2] for hit in hits] == ["/", "/a"]


def test_status_redirect_limit():
    hits = []

    def handler(request):
        hits.append(request.url.path)
        return respond(302, location=f"/{len(hits)}")

    with pytest.raises(net.NetError, match="demais"):
        status_of("http://192.168.0.10/0", handler)
    assert len(hits) == net.MAX_STATUS_REDIRECTS + 1


# -- pilha HTTP de verdade, só com os soquetes trocados ------------------------
@pytest.fixture
def wire(monkeypatch):
    """Registra aonde o httpx conectaria e para qual nome pediria o certificado."""
    log = []
    replies = []

    class Stream(httpcore.AsyncMockStream):
        async def start_tls(self, ssl_context, server_hostname=None, timeout=None):
            log.append(("tls", server_hostname, ssl_context.check_hostname))
            return self

    async def connect_tcp(self, host, port, **options):
        log.append(("tcp", host, port))
        return Stream([replies.pop(0)])

    monkeypatch.setattr("httpcore._backends.auto.AutoBackend.connect_tcp", connect_tcp)
    return log, replies


def real_get(url, resolver):
    return asyncio.run(net.fetch(url, max_bytes=1000, accept="*/*", resolver=resolver))


def test_dns_change_after_the_check_does_not_change_the_connection(wire, monkeypatch):
    log, replies = wire
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    replies.append(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")
    resolver = resolver_for({"site.test": [[PUBLIC], ["127.0.0.1"]]})
    assert real_get("https://site.test/", resolver).data == b"ok"
    assert log == [("tcp", PUBLIC, 443), ("tls", "site.test", True)]
    assert resolver.calls == [("site.test", 443)]


def test_status_judges_the_origin_by_the_address_that_answered(wire, monkeypatch):
    """O DNS pode dizer depois que o nome é interno: vale de onde a resposta veio."""
    log, replies = wire
    info = httpcore.AsyncMockStream.get_extra_info
    monkeypatch.setattr(
        httpcore.AsyncMockStream,
        "get_extra_info",
        lambda self, name: (PUBLIC, 80) if name == "server_addr" else info(self, name),
    )
    replies.append(
        b"HTTP/1.1 302 Found\r\nLocation: http://192.168.0.1/\r\nContent-Length: 0\r\n\r\n"
    )

    async def run():
        async with httpx.AsyncClient(trust_env=False) as client:
            return await net.status(
                client, "http://site.test/", resolver=resolver_for({"site.test": ["10.0.0.5"]})
            )

    with pytest.raises(net.NetError, match="Redirecionamento recusado"):
        asyncio.run(run())
    assert log == [("tcp", "site.test", 80)]


def test_connection_is_not_reused_between_names_of_the_same_ip(wire):
    log, replies = wire
    replies += [
        b"HTTP/1.1 302 Found\r\nLocation: https://outro.test/\r\nContent-Length: 0\r\n\r\n",
        b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok",
    ]
    assert real_get("https://site.test/", resolver_for({"outro.test": [PUBLIC]})).data == b"ok"
    assert [entry[1] for entry in log if entry[0] == "tls"] == ["site.test", "outro.test"]
