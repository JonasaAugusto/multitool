"""Testes do painel de status. A rede é simulada."""

import asyncio

import httpx
import pytest

from .. import logic


def respond(request):
    if request.url.host == "fora.test":
        raise httpx.ConnectError("x", request=request)
    if request.url.host == "lento.test":
        raise httpx.ReadTimeout("x", request=request)
    return httpx.Response(200 if request.url.host == "ok.test" else 503)


def test_parse_endpoints():
    endpoints = logic.parse_endpoints("API | ok.test/saude\n\nhttp://x.test/?a=1|2")
    assert endpoints == (
        logic.Endpoint("https://ok.test/saude", "API"),
        logic.Endpoint("http://x.test/?a=1|2"),
    )
    project = logic.Project("p", endpoints)
    assert logic.parse_endpoints(logic.format_endpoints(project)) == endpoints


@pytest.mark.parametrize(
    "text",
    ["", "ftp://x.test", "https://", "a b.test", "http://u:p@x.test", "http://x.test:99999",
     "ok.test\nhttps://ok.test", "\n".join(f"h{i}.test" for i in range(21))],
)  # fmt: skip
def test_parse_endpoints_rejects(text):
    with pytest.raises(logic.ProjectError):
        logic.parse_endpoints(text)


def test_limit_is_only_for_projects():
    text = "\n".join(f"h{i}.test" for i in range(21))
    assert len(logic.parse_endpoints(text, limit=None)) == 21


def test_stored_junk_is_revalidated():
    assert logic.project_from_dict(None) is None
    assert logic.project_from_dict({"name": 3}) is None
    project = logic.project_from_dict(
        {"name": "p", "endpoints": ["x", {"url": "file:///c:/"}, {"url": 1}, {"url": "ok.test"}]}
    )
    assert [e.url for e in project.endpoints] == ["https://ok.test"]


def test_check_all_and_summary():
    urls = [f"https://{h}.test" for h in ("ok", "erro", "fora", "lento", "ok")]
    results = asyncio.run(logic.check_all(urls, transport=httpx.MockTransport(respond)))
    assert len(results) == 4
    ok, error, out, slow = (results[u] for u in urls[:4])
    assert ok.ok and ok.latency_ms is not None
    assert (error.ok, error.status, out.detail, slow.detail) == (
        False,
        503,
        "Sem resposta",
        "Tempo esgotado",
    )
    assert logic.summarize([ok, ok]) == ("ok", "● No ar")
    assert logic.summarize([error, out])[0] == "error"
    assert logic.summarize([ok, out])[0] == "warn"
    assert logic.summarize([ok, None])[0] == ""
    assert logic.summarize([None])[0] == "" and logic.summarize([])[0] == "warn"


def test_overall_timeout_per_request():
    async def stuck(request):
        await asyncio.sleep(5)

    results = asyncio.run(
        logic.check_all(["https://a.test"], transport=httpx.MockTransport(stuck), timeout=0.2)
    )
    assert results["https://a.test"].detail == "Tempo esgotado"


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
    urls = ["http://93.184.216.34/", "http://192.168.0.10/"]
    found = asyncio.run(logic.check_all(urls, transport=httpx.MockTransport(redirecting(hits))))
    outside, inside = found[urls[0]], found[urls[1]]
    assert (outside.ok, outside.status) == (False, None)
    assert outside.detail.startswith("Redirecionamento recusado")
    assert (inside.ok, inside.status) == (True, 200)  # quem a pessoa escolheu segue como antes
    assert sorted(hits) == [
        "http://192.168.0.10/",
        "http://192.168.0.10/entrar",
        "http://93.184.216.34/",
    ]
