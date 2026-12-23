"""Formatos de saída e leitura de verdade. Sem rede: os modelos vêm no pacote rapidocr."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from featherbox_kit.ocr.layout import Item

from .. import logic

PHRASE = "Atenção: a reunião de manutenção começa às 14h."
SECOND = "Preço total: R$ 1.234,56 — não há exceções."


def accented_font(size):
    """Fonte do sistema: a que vem no Pillow não tem acentos."""
    from PIL import ImageFont

    for name in ("arial.ttf", "Arial.ttf", "DejaVuSans.ttf", "LiberationSans-Regular.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    pytest.skip("nenhuma fonte com acentos encontrada no sistema")


def draw(path: Path, lines=(PHRASE, SECOND), size=30, fg="black", bg="white"):
    from PIL import Image, ImageDraw

    font = accented_font(size)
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


def test_unknown_or_missing_file_is_refused(tmp_path):
    other = tmp_path / "a.pdf"
    other.write_bytes(b"x")
    for sources in ([], [tmp_path / "nao.png"], [other]):
        with pytest.raises(logic.OcrError):
            logic.extract(sources)


def test_reads_portuguese_from_a_real_image(tmp_path):
    draw(tmp_path / "ação.png")
    status = logic.Status()
    documents = logic.extract([tmp_path / "ação.png"], status=status)
    text = logic.to_text(documents)
    assert "".join(text.split()) == "".join((PHRASE + SECOND).split())
    found, doubtful = logic.statistics(documents)
    assert found >= 2 and doubtful == 0 and status.fraction == 1.0
    page = json.loads(logic.to_json(documents))[0]["paginas"][0]
    assert page["rotacao"] == 0 and "manutenção" in page["texto"]


def test_importing_the_logic_loads_nothing_heavy():
    code = (
        f"import sys; import {logic.__name__}; "
        "print([m for m in ('numpy','PIL','onnxruntime','rapidocr','cv2') if m in sys.modules])"
    )
    root = Path(__file__).parents[logic.__name__.count(".") + 1]
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=root)
    assert done.stdout.strip() == "[]", done.stderr
