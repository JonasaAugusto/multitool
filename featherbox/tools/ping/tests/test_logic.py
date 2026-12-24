import asyncio

import httpx
import pytest

from .. import logic


@pytest.mark.parametrize(
    "text,expected",
    [
        ("exemplo.com/saude", "https://exemplo.com/saude"),
        ("http://x.test:8080", "http://x.test:8080"),
    ],
)
def test_normalize(text, expected):
    assert logic.normalize_url(text) == expected


@pytest.mark.parametrize(
    "text", ["", "ftp://x.test", "https://", "a b", "http://u:p@x.test", "http://[x.test"]
)
def test_normalize_rejects(text):
    with pytest.raises(logic.UrlError):
        logic.normalize_url(text)


def respond(request: httpx.Request) -> httpx.Response:
    """Serviços de mentira: ok.test no ar, erro.test com falha e fora.test sem conexão."""
    if request.url.host == "fora.test":
        raise httpx.ConnectError("x", request=request)
    return httpx.Response(200 if request.url.host == "ok.test" else 503)


async def _rounds(urls, times, interval, sleep):
    async with logic.open_client(httpx.MockTransport(respond)) as client:
        return [found async for found in logic.monitor(urls, client, times, interval, sleep=sleep)]


def test_monitor_repeats_and_waits_only_between_rounds():
    waits = []

    async def sleep(seconds):
        waits.append(seconds)

    urls = ["https://ok.test", "https://erro.test", "https://fora.test"]
    rounds = asyncio.run(_rounds(urls, 3, 30, sleep))
    assert waits == [30, 30]
    for found in rounds:
        assert [url for url, _ in found] == urls
        assert [(r.ok, r.status) for _, r in found] == [(True, 200), (False, 503), (False, None)]


def test_monitor_refuses_a_flood():
    for times, interval in ((0, 30), (2, logic.MIN_INTERVAL_SECONDS - 1), (2, float("nan"))):
        with pytest.raises(ValueError):
            asyncio.run(_rounds(["https://ok.test"], times, interval, asyncio.sleep))


def redirecting(hits: list[str]):
    """93.184.216.34 é da internet e manda para a rede interna; 192.168.0.10 manda para /entrar."""

    def respond(request: httpx.Request) -> httpx.Response:
        hits.append(str(request.url))
        if request.url.host == "93.184.216.34":
            return httpx.Response(302, headers={"Location": "http://192.168.0.1/reiniciar"})
        if request.url.path == "/":
            return httpx.Response(307, headers={"Location": "/entrar"})
        return httpx.Response(200)

    return respond


def test_redirect_from_the_internet_to_the_internal_network_is_not_followed():
    hits: list[str] = []

    async def run():
        async with logic.open_client(httpx.MockTransport(redirecting(hits))) as client:
            return await logic.check_all(["http://93.184.216.34/", "http://192.168.0.10/"], client)

    (_, outside), (_, inside) = asyncio.run(run())
    assert (outside.ok, outside.status) == (False, None)
    assert outside.detail.startswith("Redirecionamento recusado")
    assert (inside.ok, inside.status) == (True, 200)  # quem a pessoa escolheu segue como antes
    assert sorted(hits) == [
        "http://192.168.0.10/",
        "http://192.168.0.10/entrar",
        "http://93.184.216.34/",
    ]
