import asyncio
import json

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel

from featherbox_kit.ai import AIError, ChatResult, Usage

from .. import followup
from .test_logic import CODE, REPLY, SECRET, Blocks, long_code


@pytest.fixture
def wait():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield lambda task: loop.run_until_complete(asyncio.wait([task]))
    asyncio.set_event_loop(None)
    loop.close()


def send(page):
    """O que a pessoa faz: vê a prévia e confirma."""
    page.explain()
    return page.ai.send_now()


def make_page(qtbot, make_services, fake, key="chave-de-teste"):
    services = make_services(deepseek_base_url=fake.url, deepseek_api_key=key)
    ctx = services.tool_context("code_explainer")
    page = ctx.app.registry.page_class("code_explainer")(ctx)
    qtbot.addWidget(page)
    return page


def test_page_explains_with_pro_model(qtbot, make_services, fake_deepseek, wait):
    page = make_page(qtbot, make_services, fake_deepseek)
    fake_deepseek.reply = json.dumps(REPLY)
    page.apply_params({"codigo": CODE, "linguagem": "Python"})
    page.explain()
    assert not fake_deepseek.requests  # nada é enviado sem confirmar
    wait(send(page))
    assert fake_deepseek.requests[0]["model"] == "deepseek-v4-pro"
    text = page.output.toPlainText()
    assert "4 |     print(x)" in text and "Imprime se verdadeiro." in text
    assert page.run_button.isEnabled() and not page.result_card.isHidden()


@pytest.mark.parametrize(
    "key,status,reply,expected",
    [
        ("", 200, "{}", "chave"),
        ("chave-de-teste", 401, "{}", "inválida"),
        ("chave-de-teste", 200, "isto não é json", "JSON"),
        ("chave-de-teste", 200, "[1]", "formato"),
    ],
)
def test_page_errors(qtbot, make_services, fake_deepseek, wait, key, status, reply, expected):
    page = make_page(qtbot, make_services, fake_deepseek, key)
    fake_deepseek.status, fake_deepseek.reply = status, reply
    page.code.setPlainText(CODE)
    if task := send(page):  # sem chave, nem a prévia abre
        wait(task)
    assert expected in page.status.text()
    assert page.run_button.isEnabled() and page.result_card.isHidden()


def test_page_empty_input_sends_nothing(qtbot, make_services, fake_deepseek):
    page = make_page(qtbot, make_services, fake_deepseek)
    assert page.explain() is None
    assert "Cole" in page.status.text() and not fake_deepseek.requests


def test_page_shows_privacy_and_tokens(qtbot, make_services, fake_deepseek, wait):
    page = make_page(qtbot, make_services, fake_deepseek)
    assert any("DeepSeek" in label.text() for label in page.ai.findChildren(QLabel))
    fake_deepseek.reply = json.dumps(REPLY)
    page.code.setPlainText(CODE)
    wait(send(page))
    assert page.ai.usage.text() == "Tokens usados: total 1" and not page.ai.usage.isHidden()
    assert page.ai.cancel_button.isHidden()


@pytest.mark.parametrize("stop", ["cancel_button", "shutdown"])
def test_page_cancels_the_request(qtbot, make_services, fake_deepseek, wait, monkeypatch, stop):
    page = make_page(qtbot, make_services, fake_deepseek)
    started = []

    async def slow(*_args, **_options):
        started.append(1)
        await asyncio.Event().wait()

    monkeypatch.setattr(page.ctx.ai, "chat", slow)
    page.code.setPlainText(CODE)
    task = send(page)
    wait(asyncio.get_event_loop().create_task(asyncio.sleep(0.01)))
    assert started and page.explain() is None
    if stop == "shutdown":
        page.shutdown()
    else:
        page.ai.cancel_button.click()
        assert page.run_button.isEnabled() and "Cancelado" in page.status.text()
    wait(task)
    assert task.cancelled() and page.result_card.isHidden() and len(started) == 1


def ready(page, monkeypatch, client, code):
    monkeypatch.setattr(page.ctx.ai, "chat", client.chat)
    page.code.setPlainText(code)
    return page


def test_what_is_sent_equals_the_preview(qtbot, make_services, fake_deepseek, wait):
    page = make_page(qtbot, make_services, fake_deepseek)
    fake_deepseek.reply = json.dumps(REPLY)
    page.code.setPlainText(f'token = "{SECRET}"  # ana@exemplo.com.br\n{CODE}')
    page.explain()
    preview, instructions = page.ai.preview.toPlainText(), page.ai.instructions.toPlainText()
    assert (
        SECRET not in preview and "ana@" not in preview and "esforço alto" in page.ai.summary.text()
    )
    wait(page.ai.send_now())
    body = fake_deepseek.requests[0]
    assert [message["content"] for message in body["messages"]] == [instructions, preview]
    assert body["reasoning_effort"] == "high" and SECRET in page.output.toPlainText()


def test_changing_the_source_closes_the_preview(qtbot, make_services, fake_deepseek):
    page = make_page(qtbot, make_services, fake_deepseek)
    changes = [
        lambda: page.code.appendPlainText("y = 2"),
        lambda: page.language.setText("Python"),
        lambda: page.ai.mask_box.toggle(),
    ]
    page.code.setPlainText(CODE)
    for change in changes:
        page.explain()
        assert not page.ai.preview_box.isHidden()
        change()
        assert page.ai.preview_box.isHidden() and page.ai.send_now() is None
    assert not fake_deepseek.requests


def test_missing_block_can_be_completed(qtbot, make_services, fake_deepseek, wait, monkeypatch):
    cut = ChatResult("{}", "m", "length", Usage(1, 1, 2))
    client = Blocks({2: cut})
    page = make_page(qtbot, make_services, fake_deepseek)
    ready(page, monkeypatch, client, long_code())
    page.explain()
    assert (
        "3 pedidos" in page.ai.summary.text() and "Pedido 3 de 3" in page.ai.preview.toPlainText()
    )
    steps = []
    monkeypatch.setattr(page.ai, "show_progress", lambda *step: steps.append(step))
    wait(page.ai.send_now())
    assert steps == [(1, 3), (2, 3), (3, 3)]
    assert "conferir" in page.status.text() and "cortada" in page.notice.text()
    assert page.missing_button.text() == "Explicar as linhas que faltaram (135)"
    assert not page.missing_button.isHidden()
    page.missing_button.click()
    assert len(client.sent) == 3 and "\n151| " in page.ai.preview.toPlainText()
    wait(page.ai.send_now())
    assert len(client.sent) == 4 and "sem explicação" not in page.output.toPlainText()
    assert page.missing_button.isHidden() and page.notice.isHidden()
    assert page.status.text() == "Concluído."


def test_changed_code_marks_the_explanation_as_old(
    qtbot, make_services, fake_deepseek, wait, monkeypatch
):
    page = make_page(qtbot, make_services, fake_deepseek)
    one = {"linhas": [{"inicio": 1, "explicacao": "x"}]}
    ready(page, monkeypatch, Blocks({1: one}), CODE)
    wait(send(page))
    assert not page.missing_button.isHidden()
    page.code.setPlainText("outro")
    assert page.missing_button.isHidden() and "do anterior" in page.notice.text()
    page.explain_missing()
    assert page.ai.preview_box.isHidden()
    page.code.setPlainText(CODE)
    assert not page.missing_button.isHidden() and "do anterior" not in page.notice.text()


def test_failure_keeps_the_explanation_on_the_screen(
    qtbot, make_services, fake_deepseek, wait, monkeypatch
):
    page = make_page(qtbot, make_services, fake_deepseek)
    ready(page, monkeypatch, Blocks({2: AIError("Sem conexão.")}), CODE)
    wait(send(page))
    before = page.output.toPlainText()
    wait(send(page))
    assert "Sem conexão" in page.status.text() and page.output.toPlainText() == before
    assert not page.result_card.isHidden()


def test_cancelling_keeps_the_blocks_already_received(
    qtbot, make_services, fake_deepseek, wait, monkeypatch
):
    page = make_page(qtbot, make_services, fake_deepseek)
    client = Blocks()

    class Slow:
        async def chat(self, messages, **options):
            if len(client.sent) == 1:
                await asyncio.Event().wait()
            return await client.chat(messages, **options)

    ready(page, monkeypatch, Slow(), long_code())
    task = send(page)
    wait(asyncio.get_event_loop().create_task(asyncio.sleep(0.05)))
    page.ai.cancel_button.click()
    wait(task)
    assert "Cancelado" in page.status.text() and "nota 149" in page.output.toPlainText()
    assert "Linhas 151 a 300 sem resposta. Cancelado antes de" in page.notice.text()
    assert "total 15" in page.ai.usage.text() and not page.missing_button.isHidden()


def question(page, text):
    page.questions.question.setPlainText(text)
    page.questions.ask()
    return page.questions


def test_question_has_its_own_preview_equal_to_what_is_sent(
    qtbot, make_services, fake_deepseek, wait
):
    page = make_page(qtbot, make_services, fake_deepseek)
    fake_deepseek.reply = json.dumps(REPLY)
    page.code.setPlainText(CODE + f'\ntoken = "{SECRET}"')
    wait(send(page))
    fake_deepseek.reply = json.dumps({"resposta": "<b>Imprime</b>", "linhas": [4, 999]})
    card = question(page, "O que faz ana@exemplo.com.br?")
    preview, instructions = card.ai.preview.toPlainText(), card.ai.instructions.toPlainText()
    assert len(fake_deepseek.requests) == 1 and page.ai.preview_box.isHidden()
    assert "código inteiro (5 linhas" in card.ai.summary.text()
    assert "Custo da entrada" in card.ai.summary.text() and "Imprime x." in preview
    assert SECRET not in preview and "ana@" not in preview
    wait(card.ai.send_now())
    sent = fake_deepseek.requests[1]["messages"]
    assert [message["content"] for message in sent] == [instructions, preview]
    text = card.answers.toPlainText()
    assert "<b>Imprime</b>" in text and "4 |     print(x)" in text  # texto puro
    assert "não existem: 999" in text and "conferir" in card.ai.status.text()
    assert card.question.toPlainText() == ""


def test_enter_in_the_question_sends_nothing(qtbot, make_services, fake_deepseek):
    page = make_page(qtbot, make_services, fake_deepseek)
    page.code.setPlainText(CODE)
    box = page.questions.question
    qtbot.keyClicks(box, "e agora?")
    qtbot.keyClick(box, Qt.Key.Key_Return)
    qtbot.keyClick(box, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    assert page.questions.ai.preview_box.isHidden() and not fake_deepseek.requests


def test_conversation_goes_along_and_ends_when_the_code_changes(
    qtbot, make_services, fake_deepseek, wait
):
    page = make_page(qtbot, make_services, fake_deepseek)
    fake_deepseek.reply = json.dumps({"resposta": "Primeira.", "linhas": [1]})
    page.code.setPlainText(CODE)
    wait(question(page, "um?").ai.send_now())
    card = question(page, "dois?")
    assert "Primeira." in card.ai.preview.toPlainText()
    assert "1 pergunta anterior" in card.ai.summary.text()
    page.code.setPlainText("y = 2")
    assert card.ai.preview_box.isHidden() and "conversa anterior terminou" in (
        card.answers.toPlainText()
    )
    card.ask()
    assert "Primeira." not in card.ai.preview.toPlainText()
    assert "1| y = 2" in card.ai.preview.toPlainText()


def test_screen_says_when_the_oldest_question_leaves(qtbot, make_services, fake_deepseek, wait):
    page = make_page(qtbot, make_services, fake_deepseek)
    fake_deepseek.reply = json.dumps({"resposta": "Sim.", "linhas": [1]})
    page.code.setPlainText(CODE)
    for number in range(followup.MAX_TURNS + 1):
        wait(question(page, f"{number}?").ai.send_now())
    assert "Fora do envio: 1 pergunta mais antiga" in question(page, "mais?").ai.summary.text()


def test_question_errors(qtbot, make_services, fake_deepseek, wait):
    page = make_page(qtbot, make_services, fake_deepseek)
    assert "Cole o código" in question(page, "o quê?").ai.status.text()
    page.code.setPlainText(CODE)
    assert "Escreva a pergunta" in question(page, " ").ai.status.text()
    fake_deepseek.reply = "isto não é json"
    card = question(page, "o quê?")
    wait(card.ai.send_now())
    assert "JSON" in card.ai.status.text() and card.question.toPlainText() == "o quê?"
    assert card.result.isHidden()


def test_answer_that_arrives_after_the_code_changed(
    qtbot, make_services, fake_deepseek, wait, monkeypatch
):
    page = make_page(qtbot, make_services, fake_deepseek)
    page.code.setPlainText(CODE)

    async def chat(*_args, **_options):
        page.code.setPlainText("y = 2")
        return ChatResult(json.dumps({"resposta": "Antiga.", "linhas": [4]}))

    monkeypatch.setattr(page.ctx.ai, "chat", chat)
    card = question(page, "o quê?")
    wait(card.ai.send_now())
    text = card.answers.toPlainText()
    assert text.startswith("Resposta sobre o código anterior.") and "4 |     print(x)" in text
    card = question(page, "e agora?")
    assert "Antiga." not in card.ai.preview.toPlainText()
