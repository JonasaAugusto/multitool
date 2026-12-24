import asyncio
import json
import sys

import pytest
from PySide6.QtWidgets import QApplication, QScrollArea

from featherbox.ui import dialogs
from featherbox_kit.ai import ChatResult, Usage

from .test_logic import _image


@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    loop.run_until_complete(loop.shutdown_default_executor())
    loop.close()
    asyncio.set_event_loop(None)


def _page(qtbot, tool_context):
    ctx = tool_context("diff_compare")
    page = ctx.app.registry.page_class("diff_compare")(ctx)
    qtbot.addWidget(page)
    return ctx, page


def _wait(loop, page):
    loop.run_until_complete(asyncio.wait([page.task]))
    loop.run_until_complete(asyncio.sleep(0))


def test_page_text_and_json(qtbot, tool_context, tmp_path, monkeypatch, loop):
    ctx, page = _page(qtbot, tool_context)
    page.text_inputs.editors[0].setPlainText("um\ndois")
    page.text_inputs.editors[1].setPlainText("um\ntrês")
    page.compare_text()
    _wait(loop, page)
    assert page.text_table.rowCount() == 2 and "1 linha(s) alterada" in page.text_status.text()
    assert ctx.app.trash.count_pending() == 0  # comparar não gera arquivo
    page.export_text()
    target = tmp_path / "saida.diff"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    assert page.text_save.save() == target and "+três" in target.read_text("utf-8")

    page.apply_params({"modo": "json"})
    assert page.tabs.currentIndex() == 1
    page.json_inputs.editors[0].setPlainText('{"a": 1}')
    page.json_inputs.editors[1].setPlainText('{"a": 2}')
    page.compare_json()
    _wait(loop, page)
    assert page.json_table.item(0, 0).text() == "$.a"
    page.export_json()
    assert ctx.app.trash.count_pending() == 1

    page.json_inputs.editors[1].setPlainText("{")
    page.compare_json()
    _wait(loop, page)
    assert "JSON B inválido" in page.json_status.text()
    assert page.json_table.rowCount() == 0 and not page.json_save.isEnabled()
    assert page.json_button.isEnabled()


def test_page_images(qtbot, tool_context, tmp_path, loop):
    ctx, page = _page(qtbot, tool_context)
    page.compare_images()
    assert "duas imagens" in page.image_status.text()
    page.set_image(0, _image(tmp_path / "a.png"))
    page.set_image(1, _image(tmp_path / "b.png", color=(0, 0, 255, 255)))
    page.compare_images()
    _wait(loop, page)
    assert "100.00%" in page.image_status.text() and not page.previews[2].pixmap().isNull()
    page.export_image()
    assert ctx.app.trash.count_pending() == 1


# -- explicar com IA ----------------------------------------------------------
PASSWORD = "Tr0c" + "ad0-9x"


class FakeAI:
    def __init__(self, **answer):
        self.requests = []
        self.finish = "stop"
        self.answer = {
            "resumo": "Mudou.",
            "pontos": [{"arquivo": "B", "trecho": "três", "explicacao": "<b>Troca</b>"}],
            "commit": {"titulo": "Troca o número", "corpo": ""},
        } | answer

    async def chat(self, messages, **options):
        self.requests.append(messages)
        return ChatResult(json.dumps(self.answer), "modelo", self.finish, Usage(10, 5, 15))


@pytest.fixture
def offers(monkeypatch):
    """O que foi oferecido para salvar, sem abrir janela. ``answer`` é a escolha da pessoa."""

    class Offers(list):
        answer = dialogs.DROPPED

    made = Offers()

    def offer(_parent, _title, _text, name, content, *, can_cancel=False):
        made.append((name, content, can_cancel))
        return made.answer

    monkeypatch.setattr(dialogs, "offer_to_save", offer)
    return made


@pytest.fixture
def ai_page(qtbot, tool_context, monkeypatch, loop, offers):
    ctx, page = _page(qtbot, tool_context)
    client = FakeAI()
    monkeypatch.setattr(type(ctx), "ai", property(lambda self: client))
    page.ai_toggle.click()
    return page, client


def _compare(loop, page, left="um\ndois", right="um\ntrês"):
    for editor, text in zip(page.text_inputs.editors, (left, right), strict=True):
        editor.setPlainText(text)
    page.compare_text()
    _wait(loop, page)


def _preview(loop, page):
    page.ai.run_button.click()
    _wait(loop, page)
    assert not page.ai.preview_box.isHidden()


def _send(loop, page):
    task = page.ai.send_now()
    loop.run_until_complete(asyncio.wait([task]))
    loop.run_until_complete(asyncio.sleep(0))


def test_comparing_never_touches_the_ai(qtbot, tool_context, monkeypatch, loop):
    ctx, page = _page(qtbot, tool_context)

    def forbidden(self):
        raise AssertionError("a comparação usou a IA")

    monkeypatch.setattr(type(ctx), "ai", property(forbidden))
    assert page.ai_box.isHidden() and not page.ai.run_button.isEnabled()
    _compare(loop, page)
    page.apply_params({"modo": "texto"})
    assert page.text_table.rowCount() == 2
    page.ai_toggle.click()
    _preview(loop, page)  # nem a prévia usa


def test_button_needs_a_current_difference(ai_page, loop):
    page, client = ai_page
    _compare(loop, page, "um", "um")
    assert not page.ai.run_button.isEnabled()
    _compare(loop, page)
    assert page.ai.run_button.isEnabled() and page.ai_hint.isHidden()
    page.text_inputs.editors[1].setPlainText("outro")
    assert not page.ai.run_button.isEnabled() and "compare de novo" in page.ai_hint.text()
    page.explain()
    assert page.ai.preview_box.isHidden() and client.requests == []


@pytest.mark.parametrize("change", ["texto", "opcao", "mascara", "voltar", "recolher"])
def test_any_change_closes_the_preview(ai_page, loop, change):
    page, client = ai_page
    _compare(loop, page, right=f'um\nsenha = "{PASSWORD}"')
    _preview(loop, page)
    assert "conter segredo" in page.ai_alerts.text()
    {
        "texto": lambda: page.text_inputs.editors[0].setPlainText("outro"),
        "opcao": page.ignore_case.toggle,
        "mascara": page.ai.mask_box.toggle,
        "voltar": page.ai.back_button.click,
        "recolher": page.ai_toggle.click,
    }[change]()
    assert page.ai.preview_box.isHidden() and page.ai.send_now() is None
    assert page.ai.run_button.isEnabled() is (change not in ("texto", "opcao"))
    assert client.requests == []


def test_sends_exactly_the_preview_and_shows_plain_text(ai_page, loop, monkeypatch):
    page, client = ai_page
    page.text_inputs.names = ["C:/Users/fulano/a.txt", "b.txt"]
    _compare(loop, page, right=f'um\ntrês\nsenha = "{PASSWORD}"')
    _preview(loop, page)
    preview, instructions = page.ai.preview.toPlainText(), page.ai.instructions.toPlainText()
    assert client.requests == [] and PASSWORD not in preview and "fulano" not in preview
    _send(loop, page)
    ((system, user),) = client.requests
    assert (system["content"], user["content"]) == (instructions, preview)
    assert "“três” em B: <b>Troca</b>" in page.explanation.toPlainText()
    assert "Troca o número" not in page.explanation.toPlainText()
    assert "conter segredo" in page.ai_alerts.text() and "15" in page.ai.usage.text()

    copied = []

    class Clipboard:
        setText = staticmethod(copied.append)  # noqa: N815

    class Gui:
        clipboard = Clipboard

    monkeypatch.setattr(sys.modules[type(page).__module__], "QGuiApplication", Gui)
    page.commit_copy.click()
    assert copied == ["Troca o número"] and "Nenhum commit" in page.ai.status.text()


def test_cut_answer_shows_no_explanation(ai_page, loop):
    page, client = ai_page
    _compare(loop, page)
    client.finish = "length"
    _preview(loop, page)
    _send(loop, page)
    assert "cortada" in page.ai.status.text() and page.ai_result.isHidden()
    assert page.ai.run_button.isEnabled() and len(client.requests) == 1


def test_answer_of_an_older_comparison_is_pointed_out(ai_page, loop):
    page, client = ai_page
    _compare(loop, page)
    _preview(loop, page)
    task = page.ai.send_now()
    page.text_inputs.editors[0].setPlainText("outro")
    loop.run_until_complete(asyncio.wait([task]))
    loop.run_until_complete(asyncio.sleep(0))
    assert "comparação anterior" in page.ai_alerts.text()
    assert not page.ai.run_button.isEnabled()


def test_too_big_diff_is_refused_before_the_preview(ai_page, loop):
    page, client = ai_page
    _compare(loop, page, right="x" * 60_001)
    page.ai.run_button.click()
    _wait(loop, page)
    assert "60.000" in page.ai.status.text() and page.ai.preview_box.isHidden()
    assert client.requests == [] and page.ai.run_button.isEnabled()


@pytest.mark.parametrize("width", [560, 900])
def test_preview_and_answer_do_not_overlap(ai_page, loop, width):
    page, client = ai_page
    area = QScrollArea()  # como o app e a janela avulsa mostram a página
    area.setWidgetResizable(True)
    area.setWidget(page)
    area.resize(width, 600)
    area.show()

    def check(*widgets):
        for _ in range(3):  # a altura depende da largura já aplicada
            loop.run_until_complete(asyncio.sleep(0.02))
            QApplication.processEvents()
        tops = [(w.mapTo(page, w.rect().topLeft()).y(), w.height()) for w in widgets]
        for (top, height), (following, _) in zip(tops, tops[1:], strict=False):
            assert top + height <= following

    _compare(loop, page, right=f'um\nsenha = "{PASSWORD}"')
    _preview(loop, page)
    check(page.ai.summary, page.ai.warning, page.ai.preview, page.ai.send_button, page.ai_alerts)
    _send(loop, page)
    check(page.ai_alerts, page.explanation, page.commit_text, page.commit_copy)
    area.takeWidget()  # a página é do qtbot


@pytest.fixture
def cancelled(ai_page, loop, monkeypatch):
    """Explicação de três partes cancelada depois da primeira."""
    page, client = ai_page
    _compare(loop, page, right="linha nova\n" * 4000)
    _preview(loop, page)
    answer = client.chat
    waiting = [True]

    async def chat(messages, **options):
        if waiting[0] and client.requests:
            await asyncio.Event().wait()
        return await answer(messages, **options)

    client.chat = chat
    page.ai.send_now()
    loop.run_until_complete(asyncio.sleep(0.05))
    assert len(client.requests) == 1
    page.ai.cancel_button.click()
    loop.run_until_complete(asyncio.sleep(0.05))
    waiting[0] = False
    client.requests.clear()
    return page, client


def test_cancelling_shows_what_arrived_as_incomplete(cancelled):
    page, _ = cancelled
    text = page.explanation.toPlainText()  # é o texto que se copia
    assert text.startswith("EXPLICAÇÃO INCOMPLETA. Ficou de fora:\n- parte 2 de 3")
    assert "- parte 3 de 3" in text and "Parte 1:" in text
    assert "incompleta" in page.ai.status.text() and page.ai.status.property("level") == "warn"
    alerts = page.ai_alerts.text()
    assert "parte 2 de 3" in alerts and "pode ter saído" in alerts and "Não foi enviada" in alerts
    assert page.commit_box.isHidden() and page.commit_text.toPlainText() == ""
    assert not page.ai_retry.isHidden() and page.ai_retry.isEnabled()


@pytest.mark.parametrize("again", ["ai_retry", "run_button"])
def test_only_the_rest_is_asked_with_its_own_preview(cancelled, loop, again):
    page, client = cancelled
    (page.ai_retry if again == "ai_retry" else page.ai.run_button).click()
    shown = page.ai.preview.toPlainText()
    assert client.requests == [] and not page.ai_retry.isEnabled()
    assert "2 pedidos" in page.ai.summary.text() and "1 de 3 partes" in page.ai.summary.text()
    page.ai.back_button.click()
    assert page.ai_retry.isEnabled() and "INCOMPLETA" in page.explanation.toPlainText()
    page.ai_retry.click()
    _send(loop, page)
    sent = [user["content"] for _, user in client.requests]
    assert len(sent) == 2 and all(text in shown for text in sent)
    assert "INCOMPLETA" not in page.explanation.toPlainText() and page.ai_retry.isHidden()
    assert page.commit_text.toPlainText() and "ficou" not in page.ai_alerts.text().lower()


def test_the_rest_of_another_comparison_is_not_asked(cancelled, loop):
    page, client = cancelled
    page.ai_retry.click()
    page.text_inputs.editors[1].setPlainText("outro")
    assert page.ai.preview_box.isHidden() and not page.ai_retry.isEnabled()
    page.explain_rest()
    _compare(loop, page)
    assert page.ai_retry.isHidden()
    page.explain_rest()
    assert page.ai.preview_box.isHidden() and client.requests == []


def test_changing_the_mask_says_how_the_rest_goes(cancelled):
    page, _ = cancelled
    page.ai.mask_box.setChecked(False)
    page.ai_retry.click()
    assert "vão mascarados" in page.ai.summary.text()


def test_closing_offers_to_save_what_was_paid(ai_page, loop, offers):
    page, _ = ai_page
    _compare(loop, page)
    _preview(loop, page)
    assert page.may_forget(can_cancel=False) and not offers  # nada foi pago
    _send(loop, page)
    offers.answer = dialogs.SAVED
    page.shutdown()
    ((name, text, can_cancel),) = offers
    assert name.endswith(".txt") and not can_cancel
    assert "Mudou." in text and "Troca o número" in text  # a mensagem de commit também
    page.shutdown()
    assert len(offers) == 1


def test_a_partial_answer_is_offered_too(cancelled, offers):
    page, _ = cancelled
    page.shutdown()
    assert len(offers) == 1 and offers[0][1].startswith("EXPLICAÇÃO INCOMPLETA")


def test_the_saved_explanation_is_not_offered(cancelled, loop, offers, tmp_path, monkeypatch):
    page, _ = cancelled
    target = tmp_path / "explicacao.txt"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a: "")
    page.ai_save.click()
    assert page._answers() == 1
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a: str(target))
    page.ai_save.click()
    assert "INCOMPLETA" in target.read_text("utf-8") and "salva em" in page.ai.status.text()
    assert page.may_forget() and not offers
    page.ai_retry.click()  # o resto que chegar depois não está no arquivo
    _send(loop, page)
    page.shutdown()
    assert len(offers) == 1 and "INCOMPLETA" not in offers[0][1]


def test_asking_for_another_explanation_offers_first(ai_page, loop, offers):
    page, client = ai_page
    _compare(loop, page)
    _preview(loop, page)
    _send(loop, page)
    offers.answer = dialogs.CANCELLED
    page.ai.run_button.click()
    assert offers[0][2] and page.ai.preview_box.isHidden() and page._answers() == 1
    assert "Mudou." in page.explanation.toPlainText()
    offers.answer = dialogs.DROPPED
    _preview(loop, page)
    assert len(offers) == 2 and page._answers() == 0 and len(client.requests) == 1
