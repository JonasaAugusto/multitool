"""OCR do kit sobre imagens geradas no teste. Sem rede: os modelos vêm no pacote rapidocr."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from featherbox_kit.ocr import layout
from featherbox_kit.ocr.layout import Item

ROOT = Path(__file__).resolve().parents[1]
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


def test_tiles_split_tall_images():
    np = pytest.importorskip("numpy")
    engine = pytest.importorskip("featherbox_kit.ocr.engine")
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
    return pytest.importorskip("featherbox_kit.ocr.engine").load_engine()


def read_text(reader, image, auto=True):
    from featherbox_kit.ocr import engine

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


def test_engine_never_downloads(tmp_path, monkeypatch):
    engine = pytest.importorskip("featherbox_kit.ocr.engine")
    monkeypatch.setattr(engine, "models_folder", lambda: tmp_path)
    with pytest.raises(engine.OcrError, match="ausentes"):
        engine.load_engine()


def test_engine_works_without_network(reader, tmp_path, monkeypatch):
    import socket

    from featherbox_kit.ocr import engine

    def refuse(*args, **kwargs):
        raise AssertionError("o OCR tentou acessar a rede")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    page = engine.recognize(engine.load_engine(), draw(tmp_path / "a.png"))
    assert page.items


def test_heavy_libraries_wait_for_the_first_reading():
    code = (
        "import sys; import featherbox_kit.ocr.layout; "
        "print([m for m in ('numpy','PIL','onnxruntime','rapidocr','cv2') if m in sys.modules])"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=ROOT)
    assert done.stdout.strip() == "[]", done.stderr


def test_app_opens_without_the_ocr(tmp_path):
    code = """
import sys
import featherbox.app
from featherbox.core.registry import ToolRegistry
assert ToolRegistry().manifests
print([name for name in sys.modules if name.startswith("featherbox_kit.ocr")])
"""
    env = {**os.environ, "FEATHERBOX_DATA_DIR": str(tmp_path), "QT_QPA_PLATFORM": "offscreen"}
    done = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60
    )
    assert done.stdout.strip() == "[]", done.stderr
