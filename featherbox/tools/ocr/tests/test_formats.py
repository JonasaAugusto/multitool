"""Imagens aceitas, com arquivos gerados no próprio teste; o resto é recusado sem leitura."""

import pytest
from PIL import Image

from featherbox.tools.ocr import engine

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
    path = tmp_path / f"a.{suffix}"
    frames = [Image.new("RGB", (40, 30), color) for color in ("red", "blue")]
    extra = {"save_all": True, "append_images": frames[1:]} if several else {}
    frames[0].save(path, kind, **extra)
    pages = engine.load_pages(path)
    count = 2 if several and kind == "TIFF" else 1
    assert len(pages) == count
    assert pages[0].getpixel((5, 5))[0] > 240
    assert count == 1 or pages[1].getpixel((5, 5))[2] > 240


def test_other_readers_are_never_tried(tmp_path, monkeypatch):
    """A extensão não basta: só os leitores da lista podem ser tentados."""
    path = tmp_path / "a.png"
    path.write_bytes(b"conteudo de outro formato")
    Image.init()
    called = []
    for kind in set(Image.OPEN) - {"PNG", "JPEG", "WEBP", "BMP", "GIF", "TIFF"}:

        def reader(*args, kind=kind):
            called.append(kind)
            raise SyntaxError

        monkeypatch.setitem(Image.OPEN, kind, (reader, None))
    with pytest.raises(engine.OcrError, match="PNG, JPEG, WebP, BMP, GIF ou TIFF"):
        engine.load_pages(path)
    assert not called
