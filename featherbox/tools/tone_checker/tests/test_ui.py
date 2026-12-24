import asyncio
import json
from dataclasses import replace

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
    page.run(rewrite)
    assert not fake_deepseek.requests
    wait(page.ai.send_now())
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
    page.run(False)
    wait(page.ai.send_now())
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
    page.run(False)
    wait(page.ai.send_now())
    assert "agressivo" in page.verdict.text() and "Tudo certo" not in str(client.calls)

    page = open_page()
    assert page.style_box.toPlainText() == "" and "até fechar" in _labels(page)
    page.message.setPlainText("oi")
    page.run(False)
    wait(page.ai.send_now())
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


MAIL, KEY = "ana@exemplo.com", "sk-" + "a1B2c3D4" * 4


@pytest.fixture
def page(qtbot, make_services, fake_deepseek):
    page = make_page(qtbot, fake_services(make_services, fake_deepseek))
    page.apply_params({"texto": f"Fale com {MAIL}, chave {KEY}", "contexto": "colega"})
    page.style_box.setPlainText("Fala! Tudo certo?")
    return page


@pytest.mark.parametrize("personal", [True, False])
@pytest.mark.parametrize("rewrite", [True, False])
def test_what_is_sent_equals_the_preview(page, fake_deepseek, wait, rewrite, personal):
    page.ai.mask_box.setChecked(personal)
    (page.ai.run_button if rewrite else page.check_button).click()
    shown, instructions = page.ai.preview.toPlainText(), page.ai.instructions.toPlainText()
    assert not fake_deepseek.requests and "colega" in shown and KEY not in shown
    assert ("Tudo certo" in shown) is rewrite and (MAIL in shown) is not personal
    assert not page.check_button.isEnabled() and not page.ai.run_button.isEnabled()
    fake_deepseek.reply = json.dumps(REPLY)
    wait(page.ai.send_now())
    system, user = fake_deepseek.requests[0]["messages"]
    assert (user["content"], system["content"]) == (shown, instructions)
    assert page.check_button.isEnabled() and "Tokens" in page.ai.usage.text()


@pytest.mark.parametrize("field", ["message", "context", "style_box", "mask"])
def test_changing_the_input_closes_the_preview(page, fake_deepseek, field):
    page.run(True)
    assert not page.ai.preview_box.isHidden()
    if field == "mask":
        page.ai.mask_box.setChecked(False)
    elif field == "context":
        page.context.setText("cliente")
    else:
        getattr(page, field).setPlainText("outro")
    assert page.ai.preview_box.isHidden() and page.ai.send_now() is None
    assert page.check_button.isEnabled() and not fake_deepseek.requests


@pytest.mark.parametrize("stop", ["cancel", "shutdown"])
def test_request_can_be_cancelled(qtbot, wait, stop):
    class Slow(ChatOnly):
        async def chat(self, *args, **options):
            await asyncio.sleep(60)

    page = ToneCheckerPage(StandaloneContext("tone_checker", ai=Slow()))
    qtbot.addWidget(page)
    page.message.setPlainText("oi")
    page.run(True)
    task = page.ai.send_now()
    assert not page.check_button.isEnabled()
    page.run(False)  # com um pedido em andamento, não faz nada
    assert page.ai.preview_box.isHidden()
    page.ai.cancel() if stop == "cancel" else page.shutdown()
    wait(task)
    assert task.cancelled() and page.result_card.isHidden()
    assert page.check_button.isEnabled() is (stop == "cancel")


@pytest.mark.parametrize("value", [None, "Fala! Tudo certo?", ["lista"], 7, {"a": 1}])
def test_opens_with_any_saved_style(qtbot, make_services, value):
    services = make_services()
    if value is not None:
        services.tool_context("tone_checker").data.set("estilo", value)
    shown = make_page(qtbot, services).style_box.toPlainText()
    assert shown == (value if isinstance(value, str) else "")


def test_alerts_and_original_stay_with_the_rewrite(page, fake_deepseek, wait):
    page.message.setPlainText("Não entrego às 15h.")
    point = {"trecho": "seu <b>inútil</b>", "problema": "ofende"}
    reply = {"tom": "ok", "reescrita": "Entrego às 16h.", "pontos": [point]}
    fake_deepseek.reply = json.dumps(reply)
    page.run(True)
    wait(page.ai.send_now())
    page.message.setPlainText("outra coisa")  # o resultado guarda o original dele
    assert page.original.toPlainText() == "Não entrego às 15h." and page.original.isReadOnly()
    assert not page.original.isHidden() and page.editor.toPlainText() == "Entrego às 16h."
    assert "saiu 15h; entrou 16h" in page.alerts.text() and "negação" in page.alerts.text()
    assert "avisos" in page.status.text() and "não substitui orientação" in _labels(page)
    assert "não conferida" in page.analysis.text() and "inútil" not in page.analysis.text()
    body = page.result_card.body
    assert body.indexOf(page.alerts) < body.indexOf(page.editor)

    fake_deepseek.reply = json.dumps({"tom": "ok"})
    page.run(False)
    wait(page.ai.send_now())
    assert page.alerts.isHidden() and page.original.isHidden()
    assert page.editor.toPlainText() == "outra coisa" and page.status.text() == "Concluído."


def test_cut_reply_does_not_become_a_result(qtbot, wait):
    class Cut(ChatOnly):
        async def chat(self, *args, **options):
            result = await super().chat(*args, **options)
            return replace(result, finish_reason="length")

    page = ToneCheckerPage(StandaloneContext("tone_checker", ai=Cut()))
    qtbot.addWidget(page)
    page.message.setPlainText("oi")
    page.run(True)
    wait(page.ai.send_now())
    assert page.result_card.isHidden() and page.status.text() and "15" in page.ai.usage.text()


def test_new_reply_keeps_what_was_edited_by_hand(page, fake_deepseek, wait):
    def ask(message, rewrite):
        page.message.setPlainText(message)
        fake_deepseek.reply = json.dumps({"tom": "ok", "reescrita": rewrite})
        page.run(True)
        task = page.ai.send_now()
        page.editor.insertPlainText("[durante] ")  # edição com o pedido em andamento
        wait(task)

    ask("Entrego às 15h.", "Entrego às 16h.")
    assert page.back_button.isHidden() and page.editor.toPlainText() == "Entrego às 16h."
    page.editor.setPlainText("minha edição")
    ask("Outra", "Outra versão")
    assert page.editor.toPlainText() == "Outra versão" and page.alerts.isHidden()
    page.editor.setPlainText("segunda edição")
    page.back_button.click()
    assert page.editor.toPlainText() == "[durante] minha edição"
    assert page.original.toPlainText() == "Entrego às 15h." and "saiu 15h" in page.alerts.text()
    assert not page.back_button.isEnabled() and "Versão 1 de 2" in page.version_label.text()
    ask("Terceira", "Terceira versão")  # chega com a primeira aberta
    page.back_button.click()
    assert page.editor.toPlainText() == "segunda edição"
    page.back_button.click()
    assert page.editor.toPlainText() == "[durante] [durante] minha edição"
    page.next_button.click()
    page.next_button.click()
    assert page.editor.toPlainText() == "Terceira versão" and not page.next_button.isEnabled()
    assert len(fake_deepseek.requests) == 3


def test_changed_words_are_a_neutral_list(page, fake_deepseek, wait):
    page.message.setPlainText("Quero a camisa preta")
    fake_deepseek.reply = json.dumps({"tom": "ok", "reescrita": "Quero a camisa branca"})
    page.run(True)
    wait(page.ai.send_now())
    assert "preta" in page.words.text() and "branca" in page.words.text()
    assert page.alerts.isHidden() and page.status.text() == "Concluído."
    page.run(False)
    wait(page.ai.send_now())
    assert page.words.isHidden()
