"""Imagens aceitas, com arquivos gerados no próprio teste; o resto é recusado sem leitura."""

import io
import zipfile

import pytest
from PIL import Image
from pypdf import PdfReader

from .. import compress, images
from ..formats import ConversionError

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
    ("ico", "ICO", False),
]


def _save(path, kind, several):
    frames = [Image.new("RGB", (40, 30), color) for color in ("red", "blue")]
    frames[0].save(
        path, kind, **({"save_all": True, "append_images": frames[1:]} if several else {})
    )
    return path


@pytest.mark.parametrize("suffix,kind,several", ACCEPTED)
def test_accepted_images(tmp_path, suffix, kind, several):
    source = _save(tmp_path / f"a.{suffix}", kind, several)
    images.convert(source, tmp_path / "b.png", "png", "alta")
    with Image.open(tmp_path / "b.png") as result:
        assert result.convert("RGB").getpixel((15, 15))[0] > 240  # o primeiro quadro
    images.to_pdf([source], tmp_path / "b.pdf", "alta")
    pages = len(PdfReader(tmp_path / "b.pdf").pages)
    assert pages == (2 if several and kind == "TIFF" else 1)


EPS = b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 9 9\n%%EndComments\n%%EOF\n"


@pytest.fixture
def others(monkeypatch):
    """Leitores do Pillow, fora os aceitos, que foram tentados."""
    Image.init()
    called = []
    for kind in set(Image.OPEN) - {"PNG", "JPEG", "WEBP", "BMP", "GIF", "TIFF", "ICO"}:

        def reader(*args, kind=kind):
            called.append(kind)
            raise SyntaxError

        monkeypatch.setitem(Image.OPEN, kind, (reader, None))
    return called


@pytest.mark.parametrize("suffix", ["png", "jpg"])
def test_other_readers_are_never_tried(tmp_path, others, suffix):
    """O Pillow escolhe o leitor pelo conteúdo; um EPS renomeado não pode chegar ao dele."""
    path = tmp_path / f"a.{suffix}"
    path.write_bytes(EPS)
    with pytest.raises(ConversionError) as caught:
        images.convert(path, tmp_path / "b.png", "png", "alta")
    assert not others
    assert "PNG, JPEG, WebP, BMP, GIF, TIFF ou ICO" in str(caught.value)


def test_pictures_inside_docx(tmp_path, others):
    picture = io.BytesIO()
    Image.effect_noise((300, 300), 60).convert("RGB").save(picture, "JPEG", quality=95)
    source, result = tmp_path / "a.docx", tmp_path / "b.docx"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("word/document.xml", "<w/>")
        archive.writestr("word/media/1.png", EPS)
        archive.writestr("word/media/2.jpg", picture.getvalue())
    compress.compress_docx(source, result, "baixa")
    with zipfile.ZipFile(result) as archive:
        assert archive.read("word/media/1.png") == EPS  # fica como está
        assert len(archive.read("word/media/2.jpg")) < len(picture.getvalue())
    assert not others


def test_animation_has_a_total_limit(tmp_path, monkeypatch):
    source = _save(tmp_path / "a.gif", "GIF", True)
    images.convert(source, tmp_path / "b.webp", "webp", "alta")
    with Image.open(tmp_path / "b.webp") as result:
        assert result.n_frames == 2
    monkeypatch.setattr(images, "MAX_ANIMATION_PIXELS", 2 * 40 * 30 - 1)
    with pytest.raises(ConversionError, match="2 quadros"):
        images.convert(source, tmp_path / "c.webp", "webp", "alta")
    images.convert(source, tmp_path / "c.webp", "webp", "alta", max_side=20)
