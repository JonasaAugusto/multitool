import asyncio
import json

import pytest
from PySide6.QtWidgets import QLabel

from featherbox_kit.data import JsonData
from featherbox_kit.qt.host import StandaloneContext

from ..ui import ToneCheckerPage
from .test_logic import REPLY, ChatOnly


@pytest.fixture
def wait():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield lambda task: loop.run_until_complete(asyncio.wait([task]))
    asyncio.set_event_loop(None)
    loop.close()


def make_page(qtbot, services):
    ctx = services.tool_context("tone_checker")
    page = ctx.app.registry.page_class("tone_checker")(ctx)
    qtbot.addWidget(page)
    return page


def fake_services(make_services, fake, key="chave-de-teste"):
    return make_services(deepseek_base_url=fake.url, deepseek_api_key=key)


def test_style_is_saved_only_on_click_and_can_be_forgotten(qtbot, make_services):
    services = make_services()
    confirmed = []
    services.hub.config_confirmed.subscribe(lambda: confirmed.append(1))
    page = make_page(qtbot, services)
    page.style_box.setPlainText("Fala! Tudo certo?")
    assert services.tool_context("tone_checker").data.get("estilo") is None
    page.save_style()
    assert make_page(qtbot, services).style_box.toPlainText() == "Fala! Tudo certo?"
    page.forget_style()
    assert services.tool_context("tone_checker").data.get("estilo") is None
    assert len(confirmed) == 2


@pytest.mark.parametrize("rewrite", [False, True])
def test_page_shows_editable_result(qtbot, make_services, fake_deepseek, wait, rewrite):
    page = make_page(qtbot, fake_services(make_services, fake_deepseek))
    fake_deepseek.reply = json.dumps(REPLY)
    page.apply_params({"texto": "Manda o relatório de novo.", "contexto": "colega"})
    assert not fake_deepseek.requests
    wait(page.run(rewrite))
    assert fake_deepseek.requests[0]["model"] == "deepseek-flash"
    assert "agressivo" in page.verdict.text()
    assert "soa como bronca" in page.analysis.text()
    expected = REPLY["reescrita"] if rewrite else "Manda o relatório de novo."
    assert page.editor.toPlainText() == expected
    assert not page.editor.isReadOnly() and not page.result_card.isHidden()


@pytest.mark.parametrize(
    "key,status,reply,expected",
    [("", 200, "{}", "chave"), ("k", 429, "{}", "Limite"), ("k", 200, "oops", "JSON")],
)
def test_page_errors(qtbot, make_services, fake_deepseek, wait, key, status, reply, expected):
    page = make_page(qtbot, fake_services(make_services, fake_deepseek, key))
    fake_deepseek.status, fake_deepseek.reply = status, reply
    page.message.setPlainText("oi")
    wait(page.run(False))
    assert expected in page.status.text()
    assert page.check_button.isEnabled() and page.result_card.isHidden()


def _labels(page):
    return "\n".join(label.text() for label in page.findChildren(QLabel))


def test_saved_style_outside_the_app(qtbot, make_services, tmp_path, wait):
    path = tmp_path / "tom.json"

    def open_page(**options):
        ctx = StandaloneContext("tone_checker", **options)
        page = ToneCheckerPage(ctx)
        qtbot.addWidget(page)
        return page

    page = open_page(data=JsonData(path))
    page.style_box.setPlainText("Fala! Tudo certo?")
    assert not path.exists() and "sem cifrar" in _labels(page)
    page.save_style()
    client = ChatOnly()
    page = open_page(data=JsonData(path), ai=client)
    assert page.style_box.toPlainText() == "Fala! Tudo certo?"
    page.message.setPlainText("Manda de novo.")
    wait(page.run(False))
    assert "agressivo" in page.verdict.text() and "Tudo certo" not in str(client.calls)

    page = open_page()
    assert page.style_box.toPlainText() == "" and "até fechar" in _labels(page)
    page.message.setPlainText("oi")
    wait(page.run(False))
    assert "Nenhuma IA" in page.status.text() and page.check_button.isEnabled()
    assert "guardadas (cifradas) se você clicar" in _labels(make_page(qtbot, make_services()))


def test_unreadable_data_file_is_reported_and_kept(qtbot, tmp_path):
    path = tmp_path / "tom.json"
    path.write_text("{quebrado", "utf-8")
    page = ToneCheckerPage(StandaloneContext("tone_checker", data=JsonData(path)))
    qtbot.addWidget(page)
    assert "ilegível" in page.style_status.text()
    page.style_box.setPlainText("Oi!")
    for action in (page.save_style, page.forget_style):
        page.style_status.clear()
        action()
        assert "ilegível" in page.style_status.text()
    assert page.style_box.toPlainText() == "Oi!" and path.read_text("utf-8") == "{quebrado"
