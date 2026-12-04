"""Testes do painel de status. A rede é simulada."""

import asyncio

import httpx
import pytest

from featherbox.tools.painel_status import logic
from featherbox.ui.api import dialogs


def _handler(request):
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


def test_stored_junk_is_revalidated():
    assert logic.project_from_dict(None) is None
    assert logic.project_from_dict({"name": 3}) is None
    project = logic.project_from_dict(
        {"name": "p", "endpoints": ["x", {"url": "file:///c:/"}, {"url": 1}, {"url": "ok.test"}]}
    )
    assert [e.url for e in project.endpoints] == ["https://ok.test"]


def test_check_all_and_summary():
    urls = [f"https://{h}.test" for h in ("ok", "erro", "fora", "lento", "ok")]
    results = asyncio.run(logic.check_all(urls, transport=httpx.MockTransport(_handler)))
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


def test_page(qtbot, tool_context, monkeypatch):
    ctx = tool_context("painel_status")
    page = ctx.app.registry.page_class("painel_status")(ctx)
    qtbot.addWidget(page)
    confirmed, requests = [], []
    ctx.app.hub.config_confirmed.subscribe(lambda: confirmed.append(1))

    def handler(request):
        requests.append(request.url.host)
        return _handler(request)

    page.transport = httpx.MockTransport(handler)

    def immediate(coroutine, on_done=None, on_error=None):
        on_done(asyncio.run(coroutine))

    monkeypatch.setattr(ctx.app, "run_async", immediate)

    assert page.projects() == [] and not page.check_button.isEnabled()  # nada pré-cadastrado
    page.save_project()
    assert "nome" in page.status.text() and page.projects() == []
    page.name.setText("Loja")
    page.endpoints.setPlainText("API | ok.test\nweb | fora.test")
    page.save_project()
    page.name.setText("Blog")
    page.endpoints.setPlainText("ok.test/blog")
    page.save_project()
    assert len(page.cards) == 2 and len(confirmed) == 2
    page.on_show()
    assert requests == []  # abrir a tela não faz requisição

    stored = ctx.app.db.execute("SELECT payload FROM tool_data")
    assert all("ok.test" not in row[0] for row in stored)

    loja, blog = (item_id for item_id, _ in page.projects())
    page.cards[blog].check_button.click()
    assert requests == ["ok.test"]
    assert "No ar" in page.cards[blog].summary.text()
    page.check_button.click()
    assert "Parcial" in page.cards[loja].summary.text()
    assert "1 no ar, 1 com problema" in page.overview.text()

    page.cards[loja].edit_button.click()
    assert "API | https://ok.test" in page.endpoints.toPlainText()
    page.name.setText("Loja nova")
    page.save_project()
    assert [p.name for _, p in page.projects()] == ["Loja nova", "Blog"]

    monkeypatch.setattr(dialogs, "confirm", lambda *a, **k: False)
    page.cards[loja].delete_button.click()
    assert len(page.projects()) == 2
    monkeypatch.setattr(dialogs, "confirm", lambda *a, **k: True)
    page.cards[loja].delete_button.click()
    assert [p.name for _, p in page.projects()] == ["Blog"] and len(confirmed) == 4
