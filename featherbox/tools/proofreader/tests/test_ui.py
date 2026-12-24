import asyncio
import json

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication

from .. import ui
from .test_logic import CPF, EMAIL, LOSSY, LOSSY_REPLY, PRIVATE, REPLY, SECRET, TEXT

DEADLINE = "O prazo é 10/01 e a multa é de R$ 5.000,00."


@pytest.fixture
def wait():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield lambda task: loop.run_until_complete(asyncio.wait([task]))
    asyncio.set_event_loop(None)
    loop.close()


@pytest.fixture
def answers(monkeypatch):
    """Respostas às confirmações, sem abrir janela. ``asked`` guarda as perguntas."""

    class Answers:
        accept = True
        asked = []

    state = Answers()
    state.asked = []

    def confirm(_parent, title, text, action="Confirmar"):
        state.asked.append(f"{title} {text}")
        return state.accept

    monkeypatch.setattr(ui, "confirm", confirm)
    return state


def make_page(qtbot, make_services, fake, key="chave-de-teste"):
    services = make_services(deepseek_base_url=fake.url, deepseek_api_key=key)
    ctx = services.tool_context("proofreader")
    page = ctx.app.registry.page_class("proofreader")(ctx)
    qtbot.addWidget(page)
    return page


@pytest.fixture
def page(qtbot, make_services, fake_deepseek, answers):
    return make_page(qtbot, make_services, fake_deepseek)


@pytest.fixture
def run(page, fake_deepseek, wait):
    """Corrige um texto com a resposta dada, passando pela prévia."""

    def go(text, reply):
        fake_deepseek.reply = json.dumps(reply)
        page.input.setPlainText(text)
        page.correct()
        wait(page.ai.send_now())

    return go


def tick(page, index, value):
    state = Qt.CheckState.Checked if value else Qt.CheckState.Unchecked
    page.edits.table.item(index, 0).setCheckState(state)


def level(label):
    return label.property("level")


def test_nothing_is_sent_before_the_second_click(page, fake_deepseek, wait):
    fake_deepseek.reply = json.dumps(REPLY)
    page.apply_params({"texto": TEXT, "objetivo": "ata da reunião"})
    assert page.ai.preview_box.isHidden()
    page.ai.run_button.click()
    assert not page.ai.preview_box.isHidden() and not fake_deepseek.requests
    wait(page.ai.send_now())
    assert page.ai.send_now() is None and len(fake_deepseek.requests) == 1
    assert fake_deepseek.requests[0]["model"] == "deepseek-flash"
    assert page.output.toPlainText() == REPLY["texto_corrigido"]
    assert page.status.text() == "Concluído." and level(page.status) == "ok"
    assert "Confirme o horário." in page.notes.text() and page.alerts.isHidden()
    assert not page.output.isReadOnly() and not page.result_card.isHidden()


@pytest.mark.parametrize("personal", [True, False])
def test_what_is_sent_equals_the_preview(page, fake_deepseek, wait, personal):
    fake_deepseek.reply = json.dumps({"texto_corrigido": "x"})
    page.apply_params({"texto": f"{PRIVATE}\n\ttab  “aspas” 👍", "objetivo": f"carta a {EMAIL}"})
    page.ai.mask_box.setChecked(personal)
    page.correct()
    shown, instructions = page.ai.preview.toPlainText(), page.ai.instructions.toPlainText()
    wait(page.ai.send_now())
    system, user = fake_deepseek.requests[0]["messages"]
    assert (user["content"], system["content"]) == (shown, instructions)
    assert SECRET not in shown and (CPF in shown) is not personal


@pytest.mark.parametrize("field", ["input", "goal", "mask"])
def test_changing_the_input_closes_the_preview(page, fake_deepseek, field):
    page.input.setPlainText(TEXT)
    page.correct()
    if field == "input":
        page.input.setPlainText("outro")
    elif field == "goal":
        page.goal.setCurrentText("carta")
    else:
        page.ai.mask_box.setChecked(False)
    assert page.ai.preview_box.isHidden() and page.ai.send_now() is None
    assert not fake_deepseek.requests


def test_lossy_reply_is_decided_one_by_one(page, run):
    run(LOSSY, LOSSY_REPLY)
    assert "O prazo é 10/01" in page.alerts.text() and level(page.alerts) == "warn"
    assert page.status.text() == f"{ui.REVIEW} Por decidir: 1." and level(page.status) == "warn"
    assert "Concluído" not in page.status.text()
    assert page.output.toPlainText().startswith("Nós vamos à reunião.")
    assert DEADLINE in page.output.toPlainText() and page.edits.accepted() == [0, 1]
    tick(page, 2, True)
    assert page.output.toPlainText() == LOSSY_REPLY["texto_corrigido"]
    assert page.status.text() == ui.DECIDED and level(page.status) == "ok"
    tick(page, 2, False)
    assert DEADLINE in page.output.toPlainText() and level(page.status) == "ok"
    tick(page, 0, False)
    assert page.output.toPlainText().startswith("Nos vamos à reunião.")


def test_opposite_word_asks_for_a_decision(page, run):
    run("O contrato é legal e valido.", {"texto_corrigido": "O contrato é ilegal e válido."})
    assert page.output.toPlainText() == "O contrato é legal e válido."
    assert "“legal → ilegal”" in page.alerts.text() and level(page.status) == "warn"
    assert "inverter o sentido" in page.edits.table.item(0, 3).text()


def test_accepting_all_leaves_out_the_risky_until_confirmed(page, run, answers):
    run(LOSSY, LOSSY_REPLY)
    page.edits.reject_button.click()
    assert page.output.toPlainText() == LOSSY
    page.edits.accept_button.click()
    assert DEADLINE in page.output.toPlainText() and not answers.asked
    answers.accept = False
    page.edits.risky_button.click()
    assert DEADLINE in page.output.toPlainText() and "1 mudança" in answers.asked[0]
    answers.accept = True
    page.edits.risky_button.click()
    assert page.output.toPlainText() == LOSSY_REPLY["texto_corrigido"]


def test_refusing_finishes_and_keeps_the_original_there(page, run, answers):
    run(
        "O contrato é legal e valido.\nVi o sol.",
        {"texto_corrigido": "O contrato é ilegal e válido.\nVi o mar."},
    )
    assert level(page.status) == "warn" and "Por decidir: 2" in page.status.text()
    page.edits.table.setCurrentCell(0, 0)
    page.edits.reject_one.click()
    assert "Por decidir: 1" in page.status.text() and "Concluído" not in page.status.text()
    page.edits.reject_one.click()  # a seleção já está na outra
    assert page.status.text() == ui.DECIDED and level(page.status) == "ok"
    assert page.output.toPlainText() == "O contrato é legal e válido.\nVi o sol."
    assert not answers.asked


def test_refusing_all_the_risky_asks_first(page, run, answers):
    run(LOSSY, LOSSY_REPLY)
    answers.accept = False
    page.edits.reject_risky_button.click()
    assert "1" in page.status.text() and len(answers.asked) == 1
    assert page.edits.pending() == [2]
    answers.accept = True
    page.edits.reject_risky_button.click()
    assert page.status.text() == ui.DECIDED and page.edits.accepted() == [0, 1]
    assert page.output.toPlainText() == page.result.text


def test_refusing_does_not_touch_a_manual_edit(page, run, answers):
    run(LOSSY, LOSSY_REPLY)
    page.output.setPlainText("meu texto")
    page.edits.table.setCurrentCell(2, 0)
    page.edits.reject_one.click()
    assert page.output.toPlainText() == "meu texto" and not answers.asked
    assert level(page.status) == "ok"


def test_manual_edit_is_not_lost_without_asking(page, run, answers):
    run(LOSSY, LOSSY_REPLY)
    page.output.setPlainText("meu texto")
    answers.accept = False
    tick(page, 0, False)
    assert page.output.toPlainText() == "meu texto" and page.edits.accepted() == [0, 1]
    assert page.edits.table.item(0, 0).text() == "Aceita"
    page.edits.reject_button.click()
    assert page.edits.accepted() == [0, 1] and len(answers.asked) == 2
    assert page.edits.pending() == [2] and level(page.status) == "warn"
    page.correct()  # a correção nova também tomaria o lugar das edições
    assert page.ai.preview_box.isHidden() and len(answers.asked) == 3
    answers.accept = True
    tick(page, 0, False)
    assert page.output.toPlainText().startswith("Nos vamos à") and page.edits.accepted() == [1]


def test_trivial_changes_are_in_the_text_and_can_be_seen(page, run):
    run("um  \ndois\nNos vamos", {"texto_corrigido": "um\ndois\nNós vamos"})
    assert page.edits.table.rowCount() == 1 and page.output.toPlainText() == "um\ndois\nNós vamos"
    assert page.trivial.isHidden() and "1 mudança" in page.trivial_button.text()
    page.trivial_button.click()
    assert not page.trivial.isHidden()
    assert "antes 2 espaços, agora nenhum" in page.trivial.toPlainText()
    page.edits.reject_button.click()
    assert page.output.toPlainText() == "um\ndois\nNos vamos"
    run("Nos vamos", {"texto_corrigido": "Nós vamos"})
    assert page.trivial_button.isHidden() and page.trivial.isHidden()


def test_identical_reply(page, run):
    run("Tudo certo.", {"texto_corrigido": "Tudo certo."})
    assert "Nenhuma correção" in page.status.text() and level(page.status) == "ok"


def test_private_data_comes_back_to_the_text(page, fake_deepseek, wait):
    page.input.setPlainText(PRIVATE)
    page.correct()
    masked = page.ai.preview.toPlainText().split("\n", 1)[1].rsplit("\n", 1)[0]
    fake_deepseek.reply = json.dumps({"texto_corrigido": masked.replace("Nos", "Nós")})
    wait(page.ai.send_now())
    assert page.output.toPlainText() == PRIVATE.replace("Nos", "Nós")
    assert level(page.status) == "ok"


def test_copy_takes_only_the_text(page, run, monkeypatch):
    copied = []

    class Clipboard:
        setText = copied.append

    monkeypatch.setattr(QGuiApplication, "clipboard", lambda: Clipboard)
    run(LOSSY, LOSSY_REPLY)
    page.copy_button.click()
    page.output.setPlainText("editado")
    page.copy_button.click()
    assert copied == [page.result.text, "editado"]


def test_reply_is_shown_as_plain_text(page, run):
    note = "<b>negrito</b> <a href='https://a.test'>clique</a>"
    run("oi", {"texto_corrigido": "oi <img src=x>", "observacoes": [note]})
    for label in (page.alerts, page.notes, page.status):
        assert label.textFormat() == Qt.TextFormat.PlainText
    assert note in page.notes.text()


def test_error_and_cancel_keep_the_previous_result(page, run, fake_deepseek, wait):
    run(LOSSY, LOSSY_REPLY)
    before = page.output.toPlainText()
    fake_deepseek.status = 429
    page.input.setPlainText("outro texto")
    page.correct()
    wait(page.ai.send_now())
    assert "Limite" in page.ai.status.text() and page.output.toPlainText() == before
    page.correct()
    task = page.ai.send_now()
    page.ai.cancel_button.click()
    wait(task)
    assert "Cancelado" in page.ai.status.text() and page.output.toPlainText() == before
    assert not page.result_card.isHidden() and not page.output.isReadOnly()
    assert page.ai.run_button.isEnabled() and level(page.status) == "warn"


def test_shutdown_cancels_the_request(page, fake_deepseek, wait):
    page.input.setPlainText(TEXT)
    page.correct()
    task = page.ai.send_now()
    page.shutdown()
    wait(task)
    assert task.cancelled() and page.result is None


def test_empty_text(page):
    page.correct()
    assert "Cole o texto" in page.ai.status.text() and page.ai.preview_box.isHidden()


@pytest.mark.parametrize(
    "key,status,reply,expected",
    [("", 200, "{}", "chave"), ("k", 429, "{}", "Limite"), ("k", 200, "x", "JSON")],
)
def test_page_errors(
    qtbot, make_services, fake_deepseek, wait, answers, key, status, reply, expected
):
    page = make_page(qtbot, make_services, fake_deepseek, key)
    fake_deepseek.status, fake_deepseek.reply = status, reply
    page.input.setPlainText(TEXT)
    page.correct()
    wait(page.ai.send_now())
    assert expected in page.ai.status.text()
    assert page.ai.run_button.isEnabled() and page.result_card.isHidden()
