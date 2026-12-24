"""As imagens do README só mostram dados inventados e saem iguais toda vez."""

from __future__ import annotations

import importlib.util
import re
import struct
import sys
from pathlib import Path

import pytest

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


@pytest.mark.skipif(sys.platform != "win32", reason="áreas de trabalho do Windows")
def test_two_runs_make_the_same_images(tmp_path):
    for folder in ("a", "b"):
        capturas.generate(tmp_path / folder, ["light"])
    first, second = (sorted((tmp_path / folder).iterdir()) for folder in ("a", "b"))
    assert [file.name for file in first] == [file.name for file in second]
    assert len(first) == len(capturas.SCENES)
    for one, other in zip(first, second, strict=True):
        assert one.read_bytes() == other.read_bytes(), one.name
