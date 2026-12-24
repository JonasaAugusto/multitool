"""Tela do OCR com leitura de verdade (os modelos vêm no pacote rapidocr)."""

import asyncio
import json
import subprocess
import sys
from pathlib import Path

import pytest

from featherbox_kit.ocr.layout import Item

from .. import logic, ui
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

    state = Answers()

    def confirm(_parent, title, text, action="Confirmar"):
        state.asked.append(f"{title} {text} {action}")
        return state.accept

    monkeypatch.setattr(ui, "confirm", confirm)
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
