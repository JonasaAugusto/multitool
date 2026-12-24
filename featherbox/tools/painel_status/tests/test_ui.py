"""Tela do painel de status. A rede é simulada."""

import asyncio
from types import SimpleNamespace

import httpx

from featherbox.ui.api import dialogs
from featherbox_kit.data import JsonData
from featherbox_kit.qt.host import StandaloneContext

from ..ui import PainelStatusPage
from .test_logic import respond


def test_page(qtbot, tool_context, monkeypatch):
    ctx = tool_context("painel_status")
    page = ctx.app.registry.page_class("painel_status")(ctx)
    qtbot.addWidget(page)
    confirmed, requests = [], []
    ctx.app.hub.config_confirmed.subscribe(lambda: confirmed.append(1))

    def handler(request):
        requests.append(request.url.host)
        return respond(request)

    page.transport = httpx.MockTransport(handler)

    def immediate(coroutine, on_done=None, on_error=None):
        on_done(asyncio.run(coroutine))
        return SimpleNamespace(set_name=lambda _name: None)  # o app dá nome à tarefa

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


def test_projects_in_a_json_file(qtbot, tmp_path):
    path = tmp_path / "painel.json"

    def open_page():
        page = PainelStatusPage(StandaloneContext("painel_status", data=JsonData(path)))
        qtbot.addWidget(page)
        return page

    page = open_page()
    page.name.setText("Loja")
    page.endpoints.setPlainText("API | ok.test")
    page.save_project()
    page = open_page()
    assert [project.name for _, project in page.projects()] == ["Loja"]

    path.write_text("estragado", "utf-8")
    page.name.setText("Blog")
    page.endpoints.setPlainText("ok.test/blog")
    page.save_project()
    assert "ilegível" in page.status.text() and page.name.text() == "Blog"
    (card,) = page.cards.values()
    for action in (card.edit_button, card.delete_button, card.check_button):
        action.click()
    page.on_show()
    assert "ilegível" in page.overview.text() and not page._busy
    assert "ilegível" in open_page().overview.text()
    assert path.read_text("utf-8") == "estragado"
