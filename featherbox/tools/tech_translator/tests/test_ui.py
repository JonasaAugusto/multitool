import asyncio

import pytest
from PySide6.QtGui import QGuiApplication

from featherbox_kit.ai import AIConnectionError
from featherbox_kit.data import JsonData
from featherbox_kit.qt import dialogs
from featherbox_kit.qt.host import StandaloneContext

from .. import glossary, logic
from ..ui import TechTranslatorPage
from .test_logic import CPF, EMAIL, SECRET, Translator, long_text, numbered, swap


@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    loop.close()
    asyncio.set_event_loop(None)


@pytest.fixture
def make_page(qtbot, make_services, fake_deepseek):
    def factory(key: str = "chave-de-teste"):
        services = make_services(deepseek_base_url=fake_deepseek.url, deepseek_api_key=key)
        ctx = services.tool_context("tech_translator")
        page = services.registry.page_class("tech_translator")(ctx)
        qtbot.addWidget(page)
        return page

    return factory


@pytest.fixture
def local_page(qtbot, loop):
    """Tela fora do app, com uma IA de mentira."""
    contexts = []

    def factory(client=None, data=None):
        context = StandaloneContext("tech_translator", ai=client or Translator(swap), data=data)
        context.changes = []
        context.confirm_change = lambda: context.changes.append(1)
        contexts.append(context)
        page = TechTranslatorPage(context)
        qtbot.addWidget(page)
        return page

    yield factory
    for context in contexts:
        context.close()


def send(loop, page):
    page.review()
    loop.run_until_complete(asyncio.wait([page.ai.send_now()]))


def sent_text(messages):
    return "\n\n".join(m["content"] for m in messages if m["role"] != "system")


def test_page_translates_only_after_the_second_click(loop, make_page, fake_deepseek):
    page = make_page()
    page.apply_params({"texto": "Roll back the deploy.", "direcao": "en-pt"})
    fake_deepseek.reply = "Faça o rollback do deploy."
    page.review()
    assert fake_deepseek.requests == [] and not page.ai.preview_box.isHidden()
    loop.run_until_complete(asyncio.wait([page.ai.send_now()]))
    assert page.output.toPlainText() == "Faça o rollback do deploy."
    assert page.ai.run_button.isEnabled() and page.result_status.text() == "Tradução pronta."
    request = fake_deepseek.requests[0]
    assert request["model"] == "deepseek-flash" and "response_format" not in request
    assert "inglês para o português" in request["messages"][1]["content"]
    assert page.ctx.app.trash.count_pending() == 0


@pytest.mark.parametrize("masked", [True, False])
def test_what_goes_is_exactly_the_preview(loop, make_page, fake_deepseek, masked):
    page = make_page()
    page.ai.mask_box.setChecked(masked)
    page.terms.setPlainText("fila = queue")
    page.context.setText(f"API de {EMAIL}")
    page.text.setPlainText(
        f"Fale com {EMAIL}, CPF {CPF}, chave {SECRET}, `x_y`.\n\n" + long_text(20_000)
    )
    page.review()
    shown, instructions = page.ai.preview.toPlainText(), page.ai.instructions.toPlainText()
    loop.run_until_complete(asyncio.wait([page.ai.send_now()]))
    total = len(fake_deepseek.requests)
    sent = "\n\n".join(
        f"--- Pedido {number} de {total} ---\n{sent_text(request['messages'])}"
        for number, request in enumerate(fake_deepseek.requests, 1)
    )
    assert total > 1 and shown == sent and "fila = queue" in shown
    assert SECRET not in shown and "`x_y`" not in shown and (CPF in shown) is not masked
    for request in fake_deepseek.requests:
        assert request["messages"][0] == {"role": "system", "content": instructions}


def test_preview_shows_requests_and_detected_language(local_page):
    page = local_page()
    page.text.setPlainText(long_text())
    page.review()
    count = len(logic.prepare(page.text.toPlainText()).pending())
    assert f"{count} pedidos" in page.ai.summary.text()
    assert "trechos de código" in page.ai.summary.text()
    assert "Português → inglês" in page.detected.text() and not page.detected.isHidden()


@pytest.mark.parametrize("name", ["text", "context", "comments", "terms", "direction", "output"])
def test_changing_an_input_closes_the_preview(local_page, name):
    client = Translator(swap)
    page = local_page(client)
    page.text.setPlainText("Abra a fila do serviço.")
    page.review()
    assert not page.ai.preview_box.isHidden()
    {
        "text": lambda: page.text.setPlainText("Outro texto."),
        "context": lambda: page.context.setText("x"),
        "comments": lambda: page.comments.setChecked(True),
        "terms": lambda: page.terms.setPlainText("a = b"),
        "direction": lambda: page.direction.setCurrentIndex(1),
        "output": lambda: page.output.setPlainText("nota"),
    }[name]()
    assert page.ai.preview_box.isHidden() and page.ai.send_now() is None and not client.sent


def test_page_without_key(loop, make_page, fake_deepseek):
    page = make_page(key="")
    page.text.setPlainText("hello")
    send(loop, page)
    assert "chave" in page.ai.status.text() and fake_deepseek.requests == []
    assert page.ai.run_button.isEnabled() and not page.output.isReadOnly()


@pytest.mark.parametrize("status,reply,expected", [(429, "", "Limite"), (200, "  ", "vazia")])
def test_page_shows_api_errors(loop, make_page, fake_deepseek, status, reply, expected):
    page = make_page()
    fake_deepseek.status, fake_deepseek.reply = status, reply
    page.text.setPlainText("hello")
    send(loop, page)
    assert expected in page.ai.status.text() and page.ai.run_button.isEnabled()
    assert page.text.toPlainText() == "hello" and page.output.toPlainText() == ""
    assert page.running is None and page.retry_button.isHidden()


def test_bad_glossary_line_sends_nothing(local_page):
    client = Translator(swap)
    page = local_page(client)
    page.text.setPlainText("Abra a fila.")
    page.terms.setPlainText("fila")
    page.review()
    assert "Linha 1" in page.ai.status.text() and page.ai.send_now() is None and not client.sent


def test_cancel_keeps_the_ready_blocks_and_retry_sends_only_the_rest(loop, local_page):
    seen = []

    def change(text, number):
        seen.append(page.ai.status.text())
        if number == 3:
            page.ai.cancel_button.click()
        return swap(text)

    client = Translator(change)
    page = local_page(client)
    page.text.setPlainText(long_text())
    page.review()
    loop.run_until_complete(asyncio.wait([page.ai.send_now()]))
    total = len(page.current.job.parts)
    assert seen[1] == f"Pedido 2 de {total}" and "Cancelado" in page.ai.status.text()
    assert f"falta traduzir {total - 2} de {total}" in page.result_status.text()
    assert page.output.toPlainText().count("[não traduzido]") == total - 2
    assert len(page.current.received) == 2 and "30" in page.ai.usage.text()

    first = list(client.sent)
    client.change = swap
    page.retry_button.click()
    assert f"{total - 2} pedidos" in page.ai.summary.text() and len(client.sent) == 3
    loop.run_until_complete(asyncio.wait([page.ai.send_now()]))
    again = client.sent[3:]
    assert len(again) == total - 2 and again[0] == first[2]
    assert not any(messages in again for messages in first[:2])
    assert "[não traduzido]" not in page.output.toPlainText()
    assert page.result_status.text() == "Tradução pronta." and page.retry_button.isHidden()


def test_retry_after_a_failure_and_with_another_failure(loop, local_page):
    client = Translator(swap, {2: "length", 4: "aborted"})
    page = local_page(client)
    page.text.setPlainText(long_text(20_000))
    send(loop, page)
    assert "[não traduzido] A resposta foi cortada" in page.warnings.toPlainText()
    assert not page.retry_button.isHidden()
    page.retry()
    loop.run_until_complete(asyncio.wait([page.ai.send_now()]))
    assert len(client.sent) == 4 and "abortou" in page.warnings.toPlainText()
    assert len(page.current.received) == 2
    # Trocar a máscara mudaria o que sai: não reaproveita o pedido antigo sem dizer.
    page.ai.mask_box.setChecked(False)
    page.retry()
    assert "máscara" in page.result_status.text() and page.ai.send_now() is None


def test_failed_new_request_keeps_the_previous_translation(loop, local_page):
    client = Translator(lambda t, n: swap(t) if n == 1 else AIConnectionError("Sem conexão."))
    page = local_page(client)
    page.text.setPlainText("Abra a fila do serviço.")
    send(loop, page)
    before = page.output.toPlainText()
    page.text.setPlainText("Outra coisa.")
    send(loop, page)
    assert page.output.toPlainText() == before and "Sem conexão." in page.ai.status.text()


def test_edited_translation_is_not_replaced_without_asking(loop, local_page, monkeypatch):
    asked = []
    monkeypatch.setattr(dialogs, "confirm", lambda *args: asked.append(args[1]) or len(asked) > 1)
    page = local_page()
    page.text.setPlainText("Abra a fila do serviço.")
    send(loop, page)
    assert not asked
    page.output.setPlainText("minha versão")
    page.review()
    assert asked == ["Trocar a tradução editada?"] and page.ai.send_now() is None
    send(loop, page)
    assert page.output.toPlainText() == swap("Abra a fila do serviço.")


def test_warnings_are_shown_above_the_translation(loop, local_page):
    page = local_page(Translator(lambda *_: "The full lines."))
    page.text.setPlainText("As filas cheias `x_y`.")
    page.terms.setPlainText("fila = queue")
    send(loop, page)
    text = page.warnings.toPlainText()
    assert "Não voltou na tradução: “`x_y`”." in text and "“fila = queue”" in text
    assert "Leia os avisos" in page.result_status.text() and not page.warnings.isHidden()


def test_copy(loop, local_page, monkeypatch):
    copied = []

    class Clipboard:
        setText = staticmethod(copied.append)

    monkeypatch.setattr(QGuiApplication, "clipboard", lambda: Clipboard)
    page = local_page(Translator(lambda *_: "10\u00a0km"))
    page.copy()
    page.text.setPlainText("São 10 km.")
    send(loop, page)
    page.copy()
    page.output.setPlainText("editado")
    page.copy()
    assert copied == ["10\u00a0km", "editado"]


def test_glossary_is_saved_once_and_comes_back(make_page, monkeypatch):
    page = make_page()
    changes = []
    monkeypatch.setattr(type(page.ctx), "confirm_change", lambda self: changes.append(1))
    assert page.glossary_box.isHidden()
    page.glossary_button.click()
    assert not page.glossary_box.isHidden()
    page.terms.setPlainText("fila")
    page.save_terms.click()
    assert "Linha 1" in page.glossary_status.text() and not changes
    page.terms.setPlainText("fila = queue\nnuvem = cloud")
    page.save_terms.click()
    assert len(changes) == 1 and "2 termos" in page.glossary_status.text()
    other = type(page)(page.ctx)
    assert other.terms.toPlainText() == "fila = queue\nnuvem = cloud"
    other.shutdown()
    monkeypatch.setattr(dialogs, "confirm", lambda *args: True)
    page.delete_terms.click()
    assert len(changes) == 2 and page.ctx.data.get(glossary.KEY) is None
    page.delete_terms.click()
    assert len(changes) == 2 and page.terms.toPlainText() == ""


def test_restored_data_reload_the_glossary_but_keep_unsaved_text(local_page):
    page = local_page()
    page.ctx.data.set(glossary.KEY, [{"pt": "fila", "en": "queue"}])
    page.ctx.data_restored.emit()
    assert page.terms.toPlainText() == "fila = queue"
    page.terms.setPlainText("nuvem = cloud")
    page.ctx.data_restored.emit()
    assert page.terms.toPlainText() == "nuvem = cloud" and page.glossary_status.text()
    page.shutdown()


@pytest.mark.parametrize("saved", ["x", [1, {"pt": "fila", "en": "queue"}]])
def test_strange_saved_glossary_opens_with_a_warning(local_page, tmp_path, saved):
    data = JsonData(tmp_path / "dados.json")
    data.set(glossary.KEY, saved)
    page = local_page(data=data)
    assert page.terms.toPlainText() == ("" if saved == "x" else "fila = queue")
    assert "não puderam ser usados: 1" in page.glossary_status.text()


def test_unreadable_data_file_does_not_break_the_page(local_page, tmp_path):
    file = tmp_path / "dados.json"
    file.write_text("{quebrado", encoding="utf-8")
    page = local_page(data=JsonData(file))
    assert page.glossary_status.text() and not page.glossary_box.isHidden()
    page.terms.setPlainText("fila = queue")
    page.save_glossary()
    assert file.read_text("utf-8") == "{quebrado" and not page.ctx.changes


def confirm_sending(loop, page):
    loop.run_until_complete(asyncio.wait([page.ai.send_now()]))


def test_redo_blocks_with_a_warning_and_go_back(loop, local_page):
    client = Translator(numbered)
    page = local_page(client)
    page.text.setPlainText(long_text())
    send(loop, page)
    total, old = len(client.sent), page.output.toPlainText()
    assert page.redo_button.text() == "Refazer os 2 com aviso" and page.retry_button.isHidden()
    assert "novo pedido pago" in page.redo_note.text() and page.back_button.isHidden()
    page.redo_button.click()
    assert len(client.sent) == total and "2 pedidos" in page.ai.summary.text()
    assert page.output.toPlainText() == old
    client.change = swap
    confirm_sending(loop, page)
    assert client.sent[total:] == client.sent[1:3]
    new = page.output.toPlainText()
    assert new != old and page.result_status.text() == "Tradução pronta."
    assert page.redo_button.isHidden() and page.redo_note.isHidden()

    page.output.setPlainText("nova, editada")
    page.back_button.click()
    assert page.output.toPlainText() == old and not page.redo_button.isHidden()
    assert not page.edited and page.back_button.text() == "Usar a tradução nova"
    page.back_button.click()
    assert page.output.toPlainText() == "nova, editada" and page.edited
    assert page.back_button.text() == "Voltar à tradução anterior"
    assert len(client.sent) == total + 2


def test_failed_redo_keeps_the_translation_and_the_edits(loop, local_page, monkeypatch):
    monkeypatch.setattr(dialogs, "confirm", lambda *args: True)
    client = Translator(lambda text, number: swap(text).replace("3", "4"))
    page = local_page(client)
    page.text.setPlainText("O serviço grava 3 pedidos.")
    send(loop, page)
    assert page.redo_button.text() == "Refazer o bloco com aviso"
    page.output.setPlainText("minha versão")
    client.finish = {2: "length"}
    page.redo_button.click()
    confirm_sending(loop, page)
    assert page.output.toPlainText() == "minha versão" and page.back_button.isHidden()
    assert "tradução anterior ficou" in page.warnings.toPlainText()
    assert "30" in page.ai.usage.text() and not page.redo_button.isHidden()


def test_cancelled_redo_keeps_the_old_block(loop, local_page):
    client = Translator(numbered)
    page = local_page(client)
    page.text.setPlainText(long_text())
    send(loop, page)
    total, before = len(client.sent), dict(page.current.received)

    def change(text, number):
        if number == total + 2:
            page.ai.cancel_button.click()
        return swap(text)

    client.change = change
    page.redo_button.click()
    confirm_sending(loop, page)
    assert page.current.received[2] == before[2] and page.current.received[1] != before[1]
    assert page.redo_button.text() == "Refazer o bloco com aviso"
    assert not page.back_button.isHidden() and page.retry_button.isHidden()


def test_new_translation_forgets_the_previous_version(loop, local_page):
    client = Translator(numbered)
    page = local_page(client)
    page.text.setPlainText(long_text())
    send(loop, page)
    page.redo_button.click()
    confirm_sending(loop, page)
    assert not page.back_button.isHidden()
    page.text.setPlainText("Outro texto do serviço.")
    send(loop, page)
    assert page.back_button.isHidden() and page.previous is None


def test_loose_code_is_shown_in_the_preview_and_can_be_protected(loop, local_page):
    client = Translator(swap)
    page = local_page(client)
    page.text.setPlainText("Rode isto no servidor:\n\ntotal = somar(1)\n\nDepois confira.")
    assert page.loose_box.isHidden()
    page.review()
    assert "1 linha parece código" in page.loose_note.text() and not page.loose_box.isHidden()
    assert "“total = somar(1)”" in page.loose_note.text()
    assert "somar" in page.ai.preview.toPlainText()
    page.loose_box.click()
    assert not page.ai.preview_box.isHidden() and not client.sent
    assert "somar" not in page.ai.preview.toPlainText()
    assert "Não será enviada." in page.loose_note.text()
    confirm_sending(loop, page)
    assert "total = somar(1)" in page.output.toPlainText()
    page.text.setPlainText("Outro texto do serviço.")
    assert page.loose_box.isHidden() and not page.loose_box.isChecked()
    page.review()
    assert page.loose_note.text() == "" and page.loose_box.isHidden()
