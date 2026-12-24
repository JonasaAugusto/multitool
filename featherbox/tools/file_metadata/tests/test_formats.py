"""Imagens aceitas, com arquivos gerados no próprio teste; o resto é recusado sem leitura."""

import pytest
from PIL import Image

from .. import logic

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


def _save(path, kind, several):
    frames = [Image.new("RGB", (40, 30), color) for color in ("red", "blue")]
    frames[0].save(
        path, kind, **({"save_all": True, "append_images": frames[1:]} if several else {})
    )
    return path


@pytest.mark.parametrize("suffix,kind,several", ACCEPTED)
def test_accepted_images(tmp_path, suffix, kind, several):
    report = logic.extract(_save(tmp_path / f"a.{suffix}", kind, several))
    basic = dict(report.sections[1].items)
    assert basic["Formato"] == kind and basic["Dimensões"] == "40 x 30 px"
    assert basic.get("Quadros/páginas") == ("2" if several else None)


# O Pillow escolhe o leitor pelo conteúdo: um EPS renomeado e um que nenhum leitor reconhece.
OTHERS = [
    b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 9 9\n%%EndComments\n%%EOF\n",
    b"conteudo de outro formato",
]


@pytest.mark.parametrize("content", OTHERS, ids=["eps", "desconhecido"])
@pytest.mark.parametrize("suffix", ["png", "jpg"])
def test_other_readers_are_never_tried(tmp_path, monkeypatch, suffix, content):
    """A extensão não basta: só os leitores da lista podem ser tentados."""
    path = tmp_path / f"a.{suffix}"
    path.write_bytes(content)
    Image.init()
    called = []
    for kind in set(Image.OPEN) - {"PNG", "JPEG", "WEBP", "BMP", "GIF", "TIFF"}:

        def reader(*args, kind=kind):
            called.append(kind)
            raise SyntaxError

        monkeypatch.setitem(Image.OPEN, kind, (reader, None))
    with pytest.raises(logic.MetadataError) as caught:
        logic.extract(path)
    assert not called
    assert "PNG, JPEG, WebP, BMP, GIF ou TIFF" in str(caught.value)
