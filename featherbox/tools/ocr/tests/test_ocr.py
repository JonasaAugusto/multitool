"""OCR de verdade sobre imagens geradas no teste (offline: modelos vêm no pacote rapidocr)."""

import asyncio
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from featherbox.tools.ocr import layout, logic
from featherbox.tools.ocr.layout import Item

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


def letters(text: str) -> str:
    return "".join(text.split())


# -- disposição ------------------------------------------------------------------
def box(text, left, top, width=100, height=20):
    return Item(text, 0.99, left, top, left + width, top + height)


def test_layout_rows_columns_and_paragraphs():
    items = [
        box("mundo", 120, 12),
        box("Olá", 0, 10),
        box("R$ 5", 500, 11),
        box("segunda quinta-", 0, 36),
        box("feira", 0, 62),
        box("outro parágrafo", 0, 140),
    ]
    assert layout.to_text(items) == ("Olá mundo    R$ 5\nsegunda quinta-\nfeira\n\noutro parágrafo")
    assert layout.to_text(items, "paragrafos") == (
        "Olá mundo    R$ 5 segunda quinta-feira\n\noutro parágrafo"
    )
    assert layout.to_text([]) == ""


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


def test_validation(tmp_path):
    other = tmp_path / "a.pdf"
    other.write_bytes(b"x")
    for sources in ([], [tmp_path / "nao.png"], [other]):
        with pytest.raises(logic.OcrError):
            logic.extract(sources)


def test_tiles_split_tall_images():
    np = pytest.importorskip("numpy")
    engine = pytest.importorskip("featherbox.tools.ocr.engine")
    pixels = np.full((9000, 600, 3), 255, np.uint8)
    pixels[::40] = 0
    parts = engine.tiles(pixels)
    assert len(parts) > 2
    assert sum(len(tile) for _, tile in parts) == 9000
    assert all(pixels[offset - 1 if offset else 1, 0, 0] == 255 for offset, _ in parts)
    assert len(engine.tiles(pixels[:1000])) == 1


# -- reconhecimento real ----------------------------------------------------------
@pytest.fixture(scope="module")
def reader():
    return pytest.importorskip("featherbox.tools.ocr.engine").load_engine()


def read_text(reader, image, auto=True):
    from featherbox.tools.ocr import engine

    page = engine.recognize(reader, image, auto)
    return layout.to_text(page.items), page.rotation


def test_recognizes_portuguese(reader, tmp_path):
    text, rotation = read_text(reader, draw(tmp_path / "a.png"))
    assert letters(text) == letters(PHRASE + SECOND) and rotation == 0
    dark, _ = read_text(reader, draw(tmp_path / "b.png", fg=(220, 220, 220), bg=(30, 30, 30)))
    assert "reunião" in dark and "exceções" in dark


@pytest.mark.parametrize("turn,fix", [(90, 270), (180, 180), (270, 90)])
def test_fixes_orientation(reader, tmp_path, turn, fix):
    image = draw(tmp_path / "a.png").rotate(-turn, expand=True)
    text, rotation = read_text(reader, image)
    assert rotation == fix and "manutenção" in text


def test_process_batch_with_broken_file_and_blank(tmp_path):
    from PIL import Image

    good = tmp_path / "ação.png"
    draw(good)
    broken = tmp_path / "ruim.jpg"
    broken.write_bytes(b"nada")
    transparent = tmp_path / "t.png"
    from PIL import ImageDraw, ImageFont

    layer = Image.new("RGBA", (600, 90), (0, 0, 0, 0))
    ImageDraw.Draw(layer).text(
        (20, 25), "Texto transparente", font=ImageFont.load_default(36), fill=(250, 250, 250, 255)
    )
    layer.save(transparent)
    status = logic.Status()
    documents = logic.extract([good, broken, transparent], status=status)
    assert "reunião" in logic.to_text(documents[:1])
    assert "corrompida" in documents[1].error
    assert "transparente" in logic.to_text(documents[2:]).lower()
    assert status.fraction == 1.0
    with pytest.raises(logic.OcrError, match="corrompida"):
        logic.extract([broken])
    blank = tmp_path / "b.png"
    Image.new("RGB", (200, 100), "white").save(blank)
    assert logic.to_text(logic.extract([blank])) == ""


def test_multipage_tiff(tmp_path):
    first = draw(tmp_path / "1.png", lines=("Primeira página",))
    second = draw(tmp_path / "2.png", lines=("Segunda página",))
    tiff = tmp_path / "doc.tif"
    first.copy().save(tiff, save_all=True, append_images=[second.copy()])
    text = logic.to_text(logic.extract([tiff]))
    assert text.index("Primeira") < text.index("Segunda")


def test_engine_never_downloads(tmp_path, monkeypatch):
    engine = pytest.importorskip("featherbox.tools.ocr.engine")
    monkeypatch.setattr(engine, "models_folder", lambda: tmp_path)
    with pytest.raises(engine.OcrError, match="ausentes"):
        engine.load_engine()


def test_engine_works_without_network(reader, tmp_path, monkeypatch):
    import socket

    from featherbox.tools.ocr import engine

    def refuse(*args, **kwargs):
        raise AssertionError("o OCR tentou acessar a rede")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    page = engine.recognize(engine.load_engine(), draw(tmp_path / "a.png"))
    assert page.items


def slow_worker(queue, task):
    import time

    time.sleep(60)


def test_cancel(tmp_path):
    draw(tmp_path / "a.png")
    cancel = threading.Event()
    threading.Timer(0.8, cancel.set).start()
    with pytest.raises(logic.Cancelled):
        logic.extract([tmp_path / "a.png"], cancel=cancel, target=slow_worker)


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
