"""OCR do kit sobre imagens geradas no teste. Sem rede: os modelos vêm no pacote rapidocr."""

import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from featherbox_kit.ocr import layout, runner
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


# -- processo separado ------------------------------------------------------------
def read(documents):
    return "\n\n".join(layout.to_text(page.items) for d in documents for page in d.pages)


def test_validation(tmp_path):
    other = tmp_path / "a.pdf"
    other.write_bytes(b"x")
    for sources in ([], [tmp_path / "nao.png"], [other]):
        with pytest.raises(runner.OcrError):
            runner.extract(sources)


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
    status = runner.Status()
    documents = runner.extract([good, broken, transparent], status=status)
    assert "reunião" in read(documents[:1])
    assert "corrompida" in documents[1].error
    assert "transparente" in read(documents[2:]).lower()
    assert status.fraction == 1.0
    with pytest.raises(runner.OcrError, match="corrompida"):
        runner.extract([broken])
    blank = tmp_path / "b.png"
    Image.new("RGB", (200, 100), "white").save(blank)
    assert read(runner.extract([blank])) == ""


def test_multipage_tiff(tmp_path):
    first = draw(tmp_path / "1.png", lines=("Primeira página",))
    second = draw(tmp_path / "2.png", lines=("Segunda página",))
    tiff = tmp_path / "doc.tif"
    first.copy().save(tiff, save_all=True, append_images=[second.copy()])
    text = read(runner.extract([tiff]))
    assert text.index("Primeira") < text.index("Segunda")


ACCEPTED = [
    ("png", "PNG", False),
    ("png", "PNG", True),
    ("jpg", "JPEG", False),
    ("jpg", "MPO", True),  # foto de celular com mais de uma imagem
    ("webp", "WEBP", False),
    ("webp", "WEBP", True),
    ("bmp", "BMP", False),
    ("gif", "GIF", False),
    ("gif", "GIF", True),
    ("tif", "TIFF", False),
    ("tiff", "TIFF", True),
]


@pytest.mark.parametrize("suffix,kind,several", ACCEPTED)
def test_accepted_images(tmp_path, suffix, kind, several):
    from PIL import Image

    from featherbox_kit.ocr import engine

    path = tmp_path / f"a.{suffix}"
    frames = [Image.new("RGB", (40, 30), color) for color in ("red", "blue")]
    extra = {"save_all": True, "append_images": frames[1:]} if several else {}
    frames[0].save(path, kind, **extra)
    pages = list(engine.load_pages(path))
    count = 2 if several and kind == "TIFF" else 1
    assert [total for total, _ in pages] == [count] * count
    assert pages[0][1].getpixel((5, 5))[0] > 240
    assert count == 1 or pages[1][1].getpixel((5, 5))[2] > 240


# O Pillow escolhe o leitor pelo conteúdo: um EPS renomeado e um que nenhum leitor reconhece.
OTHERS = [
    b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 9 9\n%%EndComments\n%%EOF\n",
    b"conteudo de outro formato",
]


@pytest.mark.parametrize("content", OTHERS, ids=["eps", "desconhecido"])
def test_other_readers_are_never_tried(tmp_path, monkeypatch, content):
    """A extensão não basta: só os leitores da lista podem ser tentados."""
    from PIL import Image

    from featherbox_kit.ocr import engine

    path = tmp_path / "a.png"
    path.write_bytes(content)
    Image.init()
    called = []
    for kind in set(Image.OPEN) - {"PNG", "JPEG", "WEBP", "BMP", "GIF", "TIFF"}:

        def reader(*args, kind=kind):
            called.append(kind)
            raise SyntaxError

        monkeypatch.setitem(Image.OPEN, kind, (reader, None))
    with pytest.raises(engine.OcrError, match="PNG, JPEG, WebP, BMP, GIF ou TIFF"):
        list(engine.load_pages(path))
    assert not called


def slow_worker(queue, task):
    import time

    time.sleep(60)


def test_cancel(tmp_path):
    draw(tmp_path / "a.png")
    cancel = threading.Event()
    threading.Timer(0.8, cancel.set).start()
    with pytest.raises(runner.Cancelled):
        runner.extract([tmp_path / "a.png"], cancel=cancel, target=slow_worker)


def talking_worker(queue, task):
    queue.put(("stage", "Lendo…"))
    queue.put(("progress", 0.5))
    queue.put(("done", []))


def dying_worker(queue, task):
    os._exit(3)


def test_progress_and_crash(tmp_path):
    draw(tmp_path / "a.png")
    seen = []
    runner.extract(
        [tmp_path / "a.png"],
        on_status=lambda status: seen.append((status.stage, status.fraction)),
        target=talking_worker,
    )
    assert seen == [("Lendo…", 0.0), ("Lendo…", 0.5)]
    with pytest.raises(runner.OcrError, match="código 3"):
        runner.extract([tmp_path / "a.png"], target=dying_worker)


# -- carga sob demanda -----------------------------------------------------------
def test_heavy_libraries_wait_for_the_first_reading():
    code = (
        "import sys; import featherbox_kit.ocr.runner; "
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
