"""As imagens do README só mostram dados inventados e saem iguais toda vez."""

from __future__ import annotations

import importlib.util
import re
import struct
import sys
import tempfile
from pathlib import Path

import pytest
from PIL import Image, ImageChops, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
IMAGES = ROOT / "docs" / "imagens"
SCRIPT = ROOT / "scripts" / "gerar_capturas.py"

spec = importlib.util.spec_from_file_location("gerar_capturas", SCRIPT)
capturas = importlib.util.module_from_spec(spec)
spec.loader.exec_module(capturas)
NAMES = {f"{scene}-{mode}.png" for scene in capturas.SCENES for mode in capturas.MODES.values()}


def test_only_invented_addresses():
    text = SCRIPT.read_text("utf-8")
    domains = re.findall(r"(?:https?://|@)([\w.-]+\.\w+)", text)
    assert len(domains) >= 5
    assert all(domain.endswith((".test", "example.com")) for domain in domains), domains


def test_private_text_is_noticed_and_common_words_are_not():
    terms = ["ana", "C:\\Users\\ana", "\\Users\\"]
    assert capturas.leaks("toda semana na Banana", terms) == []
    assert capturas.leaks("Olá, Ana.", terms) == ["ana"]
    assert capturas.leaks("d:\\users\\outra", terms) == ["\\Users\\"]


def test_folder_on_screen_is_noticed_wherever_it_is_and_hidden_text_is_not(qapp):
    from PySide6.QtWidgets import QLabel, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget

    work = Path("D:/trabalho/arquivos-light")
    window, table, label = QWidget(), QTableWidget(1, 2), QLabel("Prévia")
    layout = QVBoxLayout(window)
    layout.addWidget(table)
    layout.addWidget(label)
    cell = QTableWidgetItem("IMG_0001")
    cell.setToolTip(str(work / "Fotos"))
    table.setItem(0, 0, cell)
    table.setItem(0, 1, QTableWidgetItem(str(work)))
    table.setColumnHidden(1, True)
    terms = capturas.private_terms(work)
    assert "IMG_0001" in capturas.shown_text(window)
    assert capturas.leaks(capturas.shown_text(window), terms) == []
    table.setColumnHidden(1, False)
    assert str(work) in capturas.leaks(capturas.shown_text(window), terms)
    table.setColumnHidden(1, True)
    label.setText(str(work))
    assert str(work) in capturas.leaks(capturas.shown_text(window), terms)


def test_published_images_are_the_expected_ones():
    assert {file.name for file in IMAGES.iterdir()} == NAMES


@pytest.mark.parametrize("name", sorted(NAMES))
def test_image_is_small_and_has_no_metadata(name):
    data = (IMAGES / name).read_bytes()
    assert len(data) <= capturas.MAX_BYTES
    position, kinds = 8, set()
    while position < len(data):
        size, kind = struct.unpack(">I4s", data[position : position + 8])
        kinds.add(kind)
        position += size + 12
    assert kinds == {b"IHDR", b"PLTE", b"IDAT", b"IEND"}


# Um ponto de borda diferente muda a paleta do PNG e, com ela, o tom de outros: na CI já deu 49.
# Um dígito trocado passa de 130, mesmo em cinza.
PALETTE_NOISE = 64


def biggest_difference(one, other):
    """A maior diferença de um ponto, de 0 a 255, em qualquer das três cores."""
    with Image.open(one) as first, Image.open(other) as second:
        assert first.size == second.size
        difference = ImageChops.difference(first.convert("RGB"), second.convert("RGB"))
    return max(high for _, high in difference.getextrema())


@pytest.mark.skipif(sys.platform != "win32", reason="fonte do Windows")
def test_a_changed_digit_is_a_difference(tmp_path):
    for name, text in (("a.png", "10:40:00"), ("b.png", "10:41:00")):
        picture = Image.new("RGB", (200, 60), "#ffffff")
        font = ImageFont.truetype("segoeui.ttf", 13)
        ImageDraw.Draw(picture).text((20, 20), text, "#1d2733", font)
        picture.quantize(256, dither=Image.Dither.NONE).save(tmp_path / name)
    assert biggest_difference(tmp_path / "a.png", tmp_path / "b.png") > PALETTE_NOISE
    assert biggest_difference(tmp_path / "a.png", tmp_path / "a.png") == 0


@pytest.mark.skipif(sys.platform != "win32", reason="áreas de trabalho do Windows")
def test_two_runs_make_the_same_images(tmp_path, monkeypatch):
    """Uma das pastas temporárias imita a do Windows, que fica dentro de Users, e é funda."""
    deep = "Users/ana/AppData/Local/Temp/"
    deep += "f" * max(1, 180 - len(str(tmp_path / deep)) - 1)
    for folder, place in (("a", deep), ("b", "t")):
        (tmp_path / place).mkdir(parents=True)
        monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / place))
        capturas.generate(tmp_path / folder, ["light"])
    first, second = (sorted((tmp_path / folder).iterdir()) for folder in ("a", "b"))
    assert [file.name for file in first] == [file.name for file in second]
    assert len(first) == len(capturas.SCENES)
    for one, other in zip(first, second, strict=True):
        assert biggest_difference(one, other) <= PALETTE_NOISE, one.name
