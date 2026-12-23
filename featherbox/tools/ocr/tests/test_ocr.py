"""OCR de verdade sobre imagens geradas no teste (offline: modelos vêm no pacote rapidocr)."""

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from featherbox.tools.ocr import logic
from featherbox_kit.ocr.layout import Item

PHRASE = "Atenção: a reunião de manutenção começa às 14h."
SECOND = "Preço total: R$ 1.234,56 — não há exceções."


def draw(path: Path, lines=(PHRASE, SECOND), size=30, fg="black", bg="white"):
    from PIL import Image, ImageDraw, ImageFont

    fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "arial.ttf"
    font = ImageFont.truetype(str(fonts), size) if fonts.is_file() else ImageFont.load_default(size)
    width = int(max(font.getlength(line) for line in lines)) + 80
    image = Image.new("RGB", (width, int(len(lines) * size * 1.7) + 60), bg)
    pen = ImageDraw.Draw(image)
    for index, line in enumerate(lines):
        pen.text((40, 30 + index * size * 1.7), line, font=font, fill=fg)
    image.save(path)
    return image


def test_output_formats():
    documents = [
        logic.Document("a.png", [logic.Page([Item("oi", 0.5, 0, 0, 10, 10)], 0, 20, 20)]),
        logic.Document("b.png", error="b.png: imagem corrompida"),
    ]
    text = logic.to_text(documents)
    assert text == "=== a.png ===\noi\n\n=== b.png ===\n[b.png: imagem corrompida]\n"
    data = json.loads(logic.to_json(documents))
    assert data[0]["paginas"][0]["trechos"][0] == {
        "texto": "oi",
        "confianca": 0.5,
        "caixa": [0, 0, 10, 10],
    }
    assert logic.statistics(documents) == (1, 1)
    with pytest.raises(logic.OcrError):
        logic.to_text(documents, "colunas")


# -- tela ------------------------------------------------------------------------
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
