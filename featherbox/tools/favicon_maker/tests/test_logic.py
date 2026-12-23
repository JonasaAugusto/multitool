import io
import json
import zipfile

import pytest
from PIL import Image, ImageDraw

from .. import logic


def _logo(path, size=(600, 600)):
    image = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(image).rectangle((0, 0, size[0] - 1, size[1] - 1), fill=(200, 0, 0, 255))
    image.save(path)
    return path


def _files(result):
    with zipfile.ZipFile(io.BytesIO(result.data)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def _open(data):
    return Image.open(io.BytesIO(data))


def test_full_set_with_exact_sizes(tmp_path):
    result = logic.generate(_logo(tmp_path / "a.png"), logic.Options(name="Loja Ação"))
    files = _files(result)
    assert set(files) == {*logic.PNG_ICONS, *logic.ICO_FILES, "site.webmanifest", "head.html"}
    for name, (side, _) in logic.PNG_ICONS.items():
        assert _open(files[name]).size == (side, side), name
    for name, sizes in logic.ICO_FILES.items():
        assert _open(files[name]).info["sizes"] == {(s, s) for s in sizes}, name
    manifest = json.loads(files["site.webmanifest"])
    assert manifest["name"] == "Loja Ação"
    assert all(icon["src"].lstrip("/") in files for icon in manifest["icons"])
    for reference in ("favicon.ico", "apple-touch-icon.png", "mstile-150x150.png"):
        assert reference in result.html
    assert not result.warnings


def test_transparency_padding_and_maskable(tmp_path):
    options = logic.Options(padding=25, solid="#0000ff")
    files = _files(logic.generate(_logo(tmp_path / "a.png"), options))
    small = _open(files["favicon-32x32.png"]).convert("RGBA")
    assert small.getpixel((0, 0))[3] == 0 and small.getpixel((16, 16)) == (200, 0, 0, 255)
    apple = _open(files["apple-touch-icon.png"])
    assert apple.mode == "RGB" and apple.getpixel((0, 0)) == (0, 0, 255)
    maskable = _open(files["maskable-icon-512x512.png"])
    assert maskable.getpixel((150, 150)) == (0, 0, 255)
    assert maskable.getpixel((256, 256)) == (200, 0, 0)
    painted = _files(
        logic.generate(_logo(tmp_path / "a.png"), logic.Options(background="#00ff00", padding=10))
    )
    assert _open(painted["favicon-48x48.png"]).convert("RGB").getpixel((0, 0)) == (0, 255, 0)


@pytest.mark.parametrize("fit,corner_alpha", [("pad", 0), ("crop", 255)])
def test_non_square_and_small(tmp_path, fit, corner_alpha):
    result = logic.generate(_logo(tmp_path / "a.png", (100, 50)), logic.Options(fit=fit))
    assert len(result.warnings) == 2
    assert _open(result.previews["favicon-48x48.png"]).convert("RGBA").getpixel((0, 0))[3] == (
        corner_alpha
    )


def test_errors(tmp_path):
    bad = tmp_path / "x.png"
    bad.write_text("nada")
    with pytest.raises(logic.IconError, match="abrir"):
        logic.generate(bad)
    Image.new("RGBA", (10, 10)).save(tmp_path / "t.png")
    with pytest.raises(logic.IconError, match="transparente"):
        logic.generate(tmp_path / "t.png")
    for options in (
        logic.Options(padding=90),
        logic.Options(theme='"><script>'),
        logic.Options(fit="x"),
    ):
        with pytest.raises(logic.IconError):
            logic.generate(_logo(tmp_path / "a.png"), options)
