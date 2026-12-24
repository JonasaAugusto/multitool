"""Redirecionamentos do ping e do painel de status. Nenhum teste usa a rede."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from featherbox.core import http_status
from featherbox.tools.painel_status import logic as painel
from featherbox.tools.ping.service import PingService

PUBLIC, OTHER = "93.184.216.34", "93.184.216.35"


def resolver_for(table=None):
    """DNS falso. Uma lista de listas responde uma por consulta, como numa troca de DNS."""
    answers = {"site.test": [PUBLIC], "outro.test": [OTHER], **(table or {})}

    async def resolve(host, port):
        if host[0].isdigit() or ":" in host:
            return [host]
        if host not in answers:
            raise OSError("desconhecido")
        found = answers[host]
        return found.pop(0) if isinstance(found[0], list) else found

    return resolve


def pages(table, hits, **extensions):
    """Cada endereço responde um código ou redireciona para o texto dado."""

    def handler(request):
        host = request.headers["host"]
        hits.append((request.url.host, host, request.url.path))
        reply = table[f"{request.url.scheme}://{host}{request.url.path}"]
        if isinstance(reply, int):
            return httpx.Response(reply)
        return httpx.Response(302, headers={"location": reply}, extensions=extensions)

    return handler


def status_of(url, handler, dns=None):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await http_status.status(client, url, resolver=resolver_for(dns))

    return asyncio.run(run())


def test_internal_address_follows_internal_redirects():
    hits = []
    table = {
        "http://192.168.0.10/": "/entrar",
        "http://192.168.0.10/entrar": "http://painel.local:8080/",
        "http://painel.local:8080/": 204,
    }
    dns = {"painel.local": ["10.0.0.7"]}
    assert status_of("http://192.168.0.10/", pages(table, hits), dns) == 204
    assert [hit[2] for hit in hits] == ["/", "/entrar", "/"]


@pytest.mark.parametrize(
    "location",
    [
        "http://192.168.0.1/reiniciar",
        "http://[::1]/",
        "http://interno.test/",
        "http://roteador.local/",
        "http://2130706433/",
        "http://127.1/",
        "ftp://site.test/",
    ],
)
def test_redirect_from_outside_to_the_internal_network_is_refused(location):
    hits = []
    with pytest.raises(http_status.RedirectError, match="Redirecionamento recusado"):
        status_of(
            "https://site.test/",
            pages({"https://site.test/": location}, hits),
            {"interno.test": ["192.168.1.1"]},
        )
    assert hits == [("site.test", "site.test", "/")]


def test_internal_network_later_in_the_chain_is_refused():
    hits = []
    table = {
        "http://192.168.0.10/": "https://site.test/",
        "https://site.test/": "http://192.168.0.10/apagar",
    }
    with pytest.raises(http_status.RedirectError, match="rede interna"):
        status_of("http://192.168.0.10/", pages(table, hits))
    assert [hit[2] for hit in hits] == ["/", "/"]


def test_public_redirects_go_to_the_checked_ip():
    hits = []
    table = {
        "http://site.test/": "https://outro.test/a",
        "https://outro.test/a": "/b",
        "https://outro.test/b": 503,
    }
    assert status_of("http://site.test/", pages(table, hits)) == 503
    assert hits == [
        ("site.test", "site.test", "/"),
        (OTHER, "outro.test", "/a"),
        (OTHER, "outro.test", "/b"),
    ]


def test_name_is_checked_again_at_every_redirect():
    hits = []
    table = {"http://site.test/": "http://outro.test/a", "http://outro.test/a": "/b"}
    with pytest.raises(http_status.RedirectError, match="rede interna"):
        status_of("http://site.test/", pages(table, hits), {"outro.test": [[OTHER], ["127.0.0.1"]]})
    assert [hit[2] for hit in hits] == ["/", "/a"]


def test_origin_is_the_address_that_answered():
    """O DNS pode dizer depois que o nome é interno: vale de onde a resposta veio."""

    class Stream:
        def get_extra_info(self, name):
            return (PUBLIC, 80) if name == "server_addr" else None

    handler = pages({"http://site.test/": "http://192.168.0.1/"}, [], network_stream=Stream())
    with pytest.raises(http_status.RedirectError, match="rede interna"):
        status_of("http://site.test/", handler, {"site.test": ["10.0.0.5"]})


def test_redirect_limit():
    hits = []

    def handler(request):
        hits.append(request.url.path)
        return httpx.Response(302, headers={"location": f"/{len(hits)}"})

    with pytest.raises(http_status.RedirectError, match="demais"):
        status_of("http://192.168.0.10/0", handler)
    assert len(hits) == http_status.MAX_REDIRECTS + 1


# -- nas ferramentas -----------------------------------------------------------
URLS = ["http://93.184.216.34/", "http://192.168.0.10/"]
TABLE = {
    URLS[0]: "http://192.168.0.1/reiniciar",
    "http://192.168.0.1/reiniciar": 200,
    URLS[1]: "/entrar",
    "http://192.168.0.10/entrar": 200,
}


def check_results(outside, inside, hits):
    assert (outside.ok, outside.status) == (False, None)
    assert outside.detail.startswith("Redirecionamento recusado")
    assert (inside.ok, inside.status) == (True, 200)  # quem a pessoa escolheu segue como antes
    assert sorted(hit[1] + hit[2] for hit in hits) == [
        "192.168.0.10/",
        "192.168.0.10/entrar",
        "93.184.216.34/",
    ]


def test_status_panel():
    hits = []
    transport = httpx.MockTransport(pages(TABLE, hits))
    found = asyncio.run(painel.check_all(URLS, transport=transport))
    check_results(found[URLS[0]], found[URLS[1]], hits)


def test_ping(tool_context):
    hits = []
    service = PingService(tool_context("ping"), transport=httpx.MockTransport(pages(TABLE, hits)))
    urls = [service.add_target(url) for url in URLS]
    asyncio.run(service.run_checks())
    check_results(*(service.history[url].last for url in urls), hits)
