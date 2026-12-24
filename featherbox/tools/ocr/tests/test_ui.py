"""Tela do OCR com leitura de verdade (os modelos vêm no pacote rapidocr)."""

import asyncio
import json
import subprocess
import sys
from pathlib import Path

import pytest

from featherbox_kit.ocr.layout import Item
from featherbox_kit.qt import dialogs

from .. import improve as improve_logic
from .. import improve_ui, logic, ui
from .test_improve import CPF, Cancelled, FakeAI, item, swap
from .test_logic import draw


@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    loop.close()
    asyncio.set_event_loop(None)


def _finish(loop, task):
    loop.run_until_complete(asyncio.wait([task], timeout=120))
    loop.run_until_complete(asyncio.sleep(0))


def make_page(qtbot, tool_context):
    ctx = tool_context("ocr")
    page = ctx.app.registry.page_class("ocr")(ctx)
    qtbot.addWidget(page)
    return ctx, page


def test_page_extracts_edits_and_saves(qtbot, tool_context, tmp_path, monkeypatch, loop):
    from PySide6.QtGui import QGuiApplication

    from featherbox.ui import dialogs

    ctx, page = make_page(qtbot, tool_context)
    page.apply_params({"formato": "txt", "disposicao": "paragrafos", "x": 1})
    assert page.layout_mode.currentData() == "paragrafos"
    draw(tmp_path / "nota.png")
    page.set_sources([tmp_path / "nota.png"])
    page.start()
    _finish(loop, page.task)
    assert "manutenção" in page.text.toPlainText(), page.status.text()
    assert ctx.app.trash.count_pending() == 1
    page.copy()
    assert "manutenção" in QGuiApplication.clipboard().text()
    page.text.setPlainText("texto corrigido")
    target = tmp_path / "saida" / "nota.txt"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    assert page.save_button.save() == target
    assert target.read_text("utf-8") == "texto corrigido"
    assert ctx.app.trash.count_pending() == 0
    page.format.setCurrentIndex(page.format.findData("json"))
    assert page.save_button.artifact.name == "nota.json"
    assert not list(ctx.app.paths.temp.iterdir()) and not ctx.app.hub.signals


def test_page_pastes_from_clipboard_and_cleans_up(qtbot, tool_context, tmp_path, loop):
    from PySide6.QtGui import QGuiApplication, QImage

    ctx, page = make_page(qtbot, tool_context)
    QGuiApplication.clipboard().clear()
    page.paste()
    assert "Não há imagem" in page.status.text() and not page.run_button.isEnabled()
    draw(tmp_path / "a.png")
    QGuiApplication.clipboard().setImage(QImage(str(tmp_path / "a.png")))
    page.paste()
    page.start()
    _finish(loop, page.task)
    assert "reunião" in page.text.toPlainText(), page.status.text()
    assert page.save_button.artifact.name.startswith("colado-")
    assert not list(ctx.app.paths.temp.iterdir())


def test_page_shows_error(qtbot, tool_context, tmp_path, loop):
    ctx, page = make_page(qtbot, tool_context)
    broken = tmp_path / "x.png"
    broken.write_bytes(b"lixo")
    page.set_sources([broken])
    page.start()
    _finish(loop, page.task)
    assert "corrompida" in page.status.text()
    assert ctx.app.trash.count_pending() == 0 and page.run_button.isEnabled()


def test_page_reads_and_saves_outside_the_app(qtbot, tmp_path, monkeypatch, loop):
    from featherbox_kit.qt import dialogs
    from featherbox_kit.qt.host import StandaloneContext

    ctx = StandaloneContext("ocr")
    page = ui.OcrPage(ctx)
    qtbot.addWidget(page)
    draw(tmp_path / "nota.png")
    page.set_sources([tmp_path / "nota.png"])
    page.start()
    _finish(loop, page.task)
    assert "manutenção" in page.text.toPlainText(), page.status.text()
    target = tmp_path / "nota.txt"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    assert page.save_button.save() == target
    assert target.read_text("utf-8") == logic.to_text(page.documents)
    assert ctx.signal is None
    page.shutdown()
    folder = ctx.files.folder
    ctx.close()
    assert not folder.exists()


@pytest.fixture
def answers(monkeypatch):
    """Respostas às confirmações, sem abrir janela. ``asked`` guarda as perguntas."""

    class Answers:
        accept = True

        def __init__(self):
            self.asked = []
            self.offers = []  # (nome, conteúdo, se dava para cancelar) do que foi oferecido salvar
            self.offer = dialogs.DROPPED

    state = Answers()

    def offer(_parent, _title, _text, name, content, *, can_cancel=False):
        state.offers.append((name, content, can_cancel))
        return state.offer

    monkeypatch.setattr(dialogs, "offer_to_save", offer)

    def confirm(_parent, title, text, action="Confirmar"):
        state.asked.append(f"{title} {text} {action}")
        return state.accept

    monkeypatch.setattr(ui, "confirm", confirm)
    monkeypatch.setattr(improve_ui, "confirm", confirm)
    return state


def read(page, *lines):
    """Põe na tela uma leitura pronta, sem rodar o OCR."""
    items = [Item(text, 0.99, 0, n * 20, 200, n * 20 + 12) for n, text in enumerate(lines)]
    page._done([logic.Document("nota.png", [logic.Page(items, 0, 200, 200)])])
    return page.text.toPlainText()


def test_changing_the_layout_asks_before_dropping_corrections(qtbot, tool_context, answers):
    _, page = make_page(qtbot, tool_context)
    original = read(page, "um texto", "em linhas")
    page.layout_mode.setCurrentIndex(1)
    assert not answers.asked and page.text.toPlainText() == "um texto em linhas\n"
    page.layout_mode.setCurrentIndex(0)
    page.text.setPlainText("corrigido à mão")
    page.format.setCurrentIndex(1)  # prepara outro arquivo, mas o texto continua corrigido
    answers.accept = False
    page.layout_mode.setCurrentIndex(1)
    assert page.text.toPlainText() == "corrigido à mão" and len(answers.asked) == 1
    assert page.layout_mode.currentData() == "linhas"
    answers.accept = True
    page.restore_original()
    assert page.text.toPlainText() == original and not page.original_button.isEnabled()


def test_a_new_reading_asks_before_dropping_corrections(qtbot, tool_context, tmp_path, answers):
    _, page = make_page(qtbot, tool_context)
    read(page, "um texto")
    page.text.setPlainText("corrigido à mão")
    draw(tmp_path / "outra.png")
    page.set_sources([tmp_path / "outra.png"])
    answers.accept = False
    page.start()
    assert page.task is None and page.text.toPlainText() == "corrigido à mão"
    assert len(answers.asked) == 1


def test_json_carries_the_corrected_text(qtbot, tool_context, tmp_path, monkeypatch, answers):
    from featherbox.ui import dialogs

    ctx, page = make_page(qtbot, tool_context)
    read(page, "um texto")
    page.format.setCurrentIndex(1)
    plain = ctx.files.get(page.save_button.artifact.id)
    assert Path(plain.path).read_text("utf-8") == logic.to_json(page.documents)
    page.text.setPlainText("um texto melhor")
    target = tmp_path / "nota.json"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    assert page.save_button.save() == target
    data = json.loads(target.read_text("utf-8"))
    assert data["texto_corrigido"] == "um texto melhor" and data["aviso"]
    assert data["documentos"] == json.loads(logic.to_json(page.documents))


# -- IA ------------------------------------------------------------------------
@pytest.fixture
def ai_page(qtbot, tool_context, answers, loop, monkeypatch):
    """Tela com a IA trocada por uma falsa; ``use`` define as respostas dela."""
    ctx, page = make_page(qtbot, tool_context)
    monkeypatch.setattr(type(ctx), "ai", property(lambda self: page.fake), raising=False)

    def use(*replies, **options):
        page.fake = FakeAI(*replies, **options)
        return page.fake

    page.use = use
    use(AssertionError("não era para enviar"))
    page.wait = lambda task: _finish(loop, task)
    yield page
    page.shutdown()


LINES = ("Pagarnento da rnesa", "Total 1.250,90", f"CPF {CPF}")
WRONG = (("Pagarnento", "Pagamento"), ("rnesa", "mesa"), ("1.250,90", "1.260,90"))


def improve(page, *replies, **options):
    client = page.use(*replies, **options)
    page.improve.propose()
    assert not client.calls
    page.wait(page.improve.ai.send_now())
    return client


def test_without_a_key_the_tool_works_and_the_card_is_closed(qtbot, tool_context, loop):
    _, page = make_page(qtbot, tool_context)
    page.show()
    text = read(page, *LINES)
    assert page.improve.content.isHidden() and page.save_button.isEnabled()
    page.improve.toggle.click()
    assert not page.improve.content.isHidden()
    page.improve.propose()
    assert page.improve.ai.preview.toPlainText()  # a prévia não precisa de chave
    _finish(loop, page.improve.ai.send_now())
    assert page.improve.ai.status.property("level") == "error"
    assert page.text.toPlainText() == text and not page.corrected


def test_preview_is_exactly_what_the_ai_receives(ai_page):
    read(ai_page, *LINES)
    client = ai_page.use(swap(*WRONG))
    ai_page.improve.propose()
    shown = ai_page.improve.ai.preview.toPlainText()
    instructions = ai_page.improve.ai.instructions.toPlainText()
    assert not client.calls and CPF not in shown and "Pagarnento" in shown
    ai_page.wait(ai_page.improve.ai.send_now())
    messages = client.calls[0][0]
    assert [m["content"] for m in messages] == [instructions, shown]


def test_risky_changes_wait_and_only_accepted_ones_enter(ai_page, answers):
    original = read(ai_page, *LINES)
    improve(ai_page, swap(*WRONG))
    card = ai_page.improve
    assert ai_page.text.toPlainText() == original  # nada muda antes de aplicar
    waiting = card.edits.pending()
    assert [card.correction.edits[i].after for i in waiting] == ["1.260,90"]
    assert "Confira" in card.edits.table.item(waiting[0], 3).text()
    assert "Por decidir: 1" in card.status.text()
    card.apply_button.click()
    text = ai_page.text.toPlainText()
    assert text == f"Pagamento da mesa\nTotal 1.250,90\nCPF {CPF}\n"
    assert "fora do texto: 1" in card.status.text() and ai_page.corrected
    card.edits.risky_button.click()
    card.apply_button.click()
    assert "1.260,90" in ai_page.text.toPlainText() and len(answers.asked) == 1
    card.undo_button.click()
    assert ai_page.text.toPlainText() == text and not card.undo_button.isEnabled()
    ai_page.restore_original()
    assert ai_page.text.toPlainText() == original and card.correction is None


def test_applying_over_a_manual_edit_asks_and_can_be_undone(ai_page, answers):
    read(ai_page, *LINES)
    improve(ai_page, swap(*WRONG))
    ai_page.text.setPlainText("editado à mão")
    answers.accept = False
    ai_page.improve.apply()
    assert ai_page.text.toPlainText() == "editado à mão" and len(answers.asked) == 1
    answers.accept = True
    ai_page.improve.apply()
    assert "Pagamento" in ai_page.text.toPlainText()
    ai_page.improve.undo()
    assert ai_page.text.toPlainText() == "editado à mão"


def test_changing_the_input_closes_the_preview(ai_page, tmp_path):
    read(ai_page, *LINES)
    draw(tmp_path / "outra.png")
    changes = (
        lambda: ai_page.text.setPlainText("outro texto"),
        lambda: ai_page.set_sources([tmp_path / "outra.png"]),
        lambda: ai_page.layout_mode.setCurrentIndex(1),
        lambda: ai_page.improve.ai.mask_box.setChecked(False),
        lambda: ai_page.improve.mode.setCurrentIndex(1),
        lambda: ai_page.improve.wanted.setText("total"),
    )
    for change in changes:
        ai_page.improve.propose()
        assert not ai_page.improve.ai.preview_box.isHidden()
        change()
        assert ai_page.improve.ai.preview_box.isHidden()
        assert ai_page.improve.ai.send_now() is None
    assert not ai_page.fake.calls


def test_params_never_send(ai_page):
    ai_page.apply_params({"formato": "json", "disposicao": "paragrafos", "corrigir": True})
    ai_page.on_show()
    ai_page.improve.propose()  # sem texto
    assert "Não há texto" in ai_page.improve.ai.status.text()
    assert ai_page.improve.ai.send_now() is None and not ai_page.fake.calls


def test_interrupted_reply_is_never_shown_as_complete(ai_page):
    original = read(ai_page, *LINES)
    improve(ai_page, swap(*WRONG), reason="length")
    assert "cortada" in ai_page.improve.ai.status.text()
    assert ai_page.improve.correction is None and ai_page.improve.edits_box.isHidden()
    assert ai_page.text.toPlainText() == original
    ai_page.text.setPlainText("a rnesa azul\n" * 1500)
    improve(ai_page, swap(("rnesa", "mesa")), {"outro": 1})
    assert "incompleta: 1 bloco" in ai_page.improve.status.text()
    ai_page.improve.edits.reject_all()
    assert "incompleta" in ai_page.improve.status.text()


LONG = "a rnesa azul\n" * 2000  # três blocos
MESA = swap(("rnesa", "mesa"))


@pytest.fixture
def cancelled(ai_page, loop):
    """Correção de três blocos cancelada depois do primeiro."""
    read(ai_page, "a rnesa azul")
    ai_page.text.setPlainText(LONG)
    client = ai_page.fake = Cancelled(MESA, at=1)
    card = ai_page.improve
    card.propose()
    card.ai.send_now()

    async def first():
        while not client.calls:
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.05)

    loop.run_until_complete(first())
    card.ai.cancel_button.click()
    loop.run_until_complete(asyncio.sleep(0.05))
    return ai_page


def saved_text(page, tmp_path, monkeypatch):
    suggested = []

    def ask(_parent, name, *_args, **_options):
        suggested.append(Path(name).name)
        return str(tmp_path / "saida")

    monkeypatch.setattr(dialogs, "ask_save_path", ask)
    monkeypatch.setattr(dialogs, "confirm", lambda *a, **k: True)
    (tmp_path / "saida").unlink(missing_ok=True)
    assert page.save_button.save() == tmp_path / "saida"
    return suggested[0], (tmp_path / "saida").read_text("utf-8")


def test_cancelling_shows_what_arrived_as_partial(cancelled, tmp_path, monkeypatch):
    from PySide6.QtGui import QGuiApplication

    card = cancelled.improve
    assert card.correction.missing == (2, 3) and "Cancelado" in card.ai.status.text()
    assert "incompleta: 2 blocos" in card.status.text()
    assert "pode ter saído" in card.warnings.text() and "parou antes dele" in card.warnings.text()
    assert all(lines in card.status.text() for lines in card.correction.left_out)
    assert not card.retry_button.isHidden() and cancelled.text.toPlainText() == LONG
    card.apply_button.click()
    assert "incompleta" in card.status.text() and card.status.property("level") == "warn"
    note = card.correction.partial_note
    cancelled.copy()
    copied = QGuiApplication.clipboard().text()
    assert copied.startswith(note) and "a mesa azul" in copied
    assert "incompleta" in cancelled.status.text()
    name, text = saved_text(cancelled, tmp_path, monkeypatch)
    assert "-parcial" in name and text.startswith(note)
    cancelled.format.setCurrentIndex(1)
    name, text = saved_text(cancelled, tmp_path, monkeypatch)
    assert "-parcial" in name and json.loads(text)["correcao_incompleta"] == note
    card.undo_button.click()  # sem a correção, o aviso também sai
    cancelled.copy()
    assert QGuiApplication.clipboard().text() == LONG


def test_only_the_rest_is_asked_with_its_own_preview(cancelled, answers):
    card = cancelled.improve
    card.edits.reject_all()
    card.apply_button.click()
    card.edits.restore([0])
    card.apply_button.click()
    client = cancelled.use(MESA)
    card.retry_button.click()
    shown = card.ai.preview.toPlainText()
    assert not client.calls and "2 pedidos" in card.ai.summary.text()
    assert "1 de 3 blocos já chegaram" in card.ai.summary.text()
    cancelled.wait(card.ai.send_now())
    sent = [messages[-1]["content"] for messages, _, _ in client.calls]
    assert len(sent) == 2 and all(text in shown for text in sent)
    result = card.correction
    assert not result.missing and card.retry_button.isHidden()
    accepted = card.edits.accepted()
    assert accepted == [0, 1, 2]
    card.apply_button.click()
    assert not answers.asked  # o parcial aplicado não conta como edição à mão
    assert cancelled.text.toPlainText() == improve_logic.accept(result, accepted)
    assert card.note == ""


def test_what_was_refused_stays_refused(cancelled):
    card = cancelled.improve
    card.edits.reject_all()
    cancelled.use(MESA)
    card.retry_button.click()
    cancelled.wait(card.ai.send_now())
    assert not card.correction.missing and card.edits.accepted() == [1, 2]


def test_cancelling_the_fields_does_not_bring_the_correction_back(cancelled, loop):
    card = cancelled.improve
    card.mode.setCurrentIndex(1)
    cancelled.fake = Cancelled(MESA, at=0)
    card.propose()
    card.ai.send_now()
    loop.run_until_complete(asyncio.sleep(0.05))
    card.ai.cancel_button.click()
    assert "blocos" not in card.ai.status.text()
    card.mode.setCurrentIndex(0)
    card.propose()  # e o que já tinha chegado continua guardado
    assert "1 de 3 blocos já chegaram" in card.ai.summary.text()


def test_proposing_again_also_resumes_but_not_for_another_text(cancelled):
    card = cancelled.improve
    card.propose()
    assert "2 pedidos" in card.ai.summary.text()
    card.ai.back_button.click()
    card.ai.mask_box.setChecked(False)
    card.propose()
    assert "3 pedidos" in card.ai.summary.text()
    card.ai.back_button.click()
    card.retry_button.click()  # o resto vai como foram os primeiros
    assert "vão mascarados" in card.ai.summary.text()
    cancelled.text.setPlainText("outro texto")
    assert card.ai.preview_box.isHidden()
    card.propose()
    assert "blocos já chegaram" not in card.ai.summary.text()


def test_a_new_reading_forgets_the_partial(cancelled):
    cancelled.restore_original()
    card = cancelled.improve
    assert card.correction is None and card.retry_button.isHidden() and not card.note
    card.retry()
    assert card.ai.preview_box.isHidden()


def test_fields_say_what_is_in_the_text_and_can_be_saved(ai_page, tmp_path, monkeypatch):
    ctx = ai_page.ctx
    original = read(ai_page, *LINES)
    card = ai_page.improve
    card.mode.setCurrentIndex(1)
    card.wanted.setText("total, desconto, CNPJ")
    fields = [
        item("total", "1.250,90", "Total 1.250,90"),
        item("desconto", "<b>99</b>"),
        item("CNPJ", ""),
    ]
    client = improve(ai_page, {"campos": fields})
    assert "total, desconto, CNPJ" in client.calls[0][0][1]["content"]
    cells = [[card.table.item(r, c).text() for c in range(4)] for r in range(3)]
    assert cells[0] == ["total", "1.250,90", "Está no texto", "Total 1.250,90"]
    assert cells[1][1] == "<b>99</b>" and cells[1][2].startswith("Não encontrado no texto")
    assert cells[2][1] == "" and cells[2][2].startswith("Vazio")
    assert "1 de 3" in card.status.text() and card.status.property("level") == "warn"
    ai_page.resize(480, 1600)
    ai_page.show()
    assert card.table.rowHeight(1) > card.table.fontMetrics().height() * 2  # quebra, não corta
    assert ai_page.text.toPlainText() == original
    before = ctx.app.trash.count_pending()
    for index, name in enumerate(("nota.csv", "nota.json")):
        card.fields_format.setCurrentIndex(index)
        target = tmp_path / name
        monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, t=target, **k: str(t))
        assert card.save_fields.save() == target
    assert (tmp_path / "nota.csv").read_bytes().startswith(b"\xef\xbb\xbfcampo;valor;")
    data = json.loads((tmp_path / "nota.json").read_text("utf-8"))
    assert data["campos"][1]["situacao"] == "não encontrado no texto"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: "")
    card.save_fields.save()
    card.save_fields.save()
    assert ctx.app.trash.count_pending() == before + 1


def test_opening_the_page_does_not_import_heavy_libraries():
    code = (
        "import sys; import featherbox.tools.ocr.ui; "
        "print([m for m in ('numpy','PIL','onnxruntime','rapidocr','cv2') if m in sys.modules])"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[4],
    )
    assert result.stdout.strip() == "[]", result.stderr


def test_closing_offers_to_save_the_correction(cancelled, answers, tmp_path, monkeypatch):
    card = cancelled.improve
    assert card.may_forget(can_cancel=False)
    ((name, text, can_cancel),) = answers.offers
    assert name.endswith("-correcao.txt") and not can_cancel
    assert text.startswith(card.correction.partial_note) and "a mesa azul" in text
    card.apply_button.click()
    cancelled.text.appendPlainText("feito à mão")
    card.may_forget()
    assert "feito à mão" in answers.offers[1][1] and answers.offers[1][2]
    saved_text(cancelled, tmp_path, monkeypatch)
    assert card.may_forget() and len(answers.offers) == 2  # já está num arquivo
    card.undo_button.click()
    cancelled.shutdown()
    assert len(answers.offers) == 2


def test_the_offer_lists_what_was_not_decided(ai_page, answers):
    read(ai_page, *LINES)
    assert ai_page.improve.may_forget() and not answers.offers  # nada foi pago
    improve(ai_page, swap(*WRONG))
    answers.offer = dialogs.SAVED
    ai_page.shutdown()
    ((_, text, _),) = answers.offers
    assert "Pagamento da mesa\nTotal 1.250,90" in text
    assert "por decidir" in text and "“1.250,90” → “1.260,90”" in text
    ai_page.shutdown()
    assert len(answers.offers) == 1


def test_nothing_to_lose_is_not_offered(ai_page, answers):
    read(ai_page, *LINES)
    improve(ai_page, swap())
    ai_page.shutdown()
    assert not answers.offers


def test_giving_up_keeps_the_reading_and_the_correction(cancelled, answers):
    before, answers.offer = cancelled.text.toPlainText(), dialogs.CANCELLED
    cancelled.layout_mode.setCurrentIndex(1)
    assert cancelled.layout_mode.currentIndex() == 0 and cancelled.improve.correction
    assert cancelled.text.toPlainText() == before and answers.offers[0][2]


def test_unsaved_fields_are_offered_too(ai_page, answers, tmp_path, monkeypatch):
    read(ai_page, *LINES)
    card = ai_page.improve
    card.mode.setCurrentIndex(1)
    improve(ai_page, {"campos": [item("Total", "1.250,90")]})
    assert card.may_forget(can_cancel=False)
    name, content, _ = answers.offers[0]
    assert name.endswith("-campos.csv") and "1.250,90" in content.decode("utf-8-sig")
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(tmp_path / "campos.csv"))
    assert card.save_fields.save()
    ai_page.shutdown()
    assert len(answers.offers) == 1
