import asyncio
import base64
import io
import json
import zipfile

import pytest
from PIL import Image, ImageDraw
from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from featherbox.tools.favicon_maker import logic
from featherbox.tools.favicon_maker.logic import IconError
from featherbox.tools.favicon_maker.ui import render_svg
from featherbox.ui import dialogs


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


def test_page_with_png_and_svg(qtbot, tool_context, tmp_path, monkeypatch):
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    def wait():
        loop.run_until_complete(asyncio.wait([page.task]))
        loop.run_until_complete(asyncio.sleep(0))

    ctx = tool_context("favicon_maker")
    page = ctx.app.registry.page_class("favicon_maker")(ctx)
    qtbot.addWidget(page)
    page.generate()
    assert "Escolha uma imagem" in page.status.text()
    svg = tmp_path / "logo.svg"
    svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="20" height="10">'
        '<rect width="20" height="10" fill="#00ff00"/></svg>'
    )
    page.apply_params({"nome": "Teste"})
    page.set_source(svg)
    page.generate()
    wait()
    preview = _open(page.result.previews["android-chrome-512x512.png"]).convert("RGBA")
    assert preview.getpixel((256, 256)) == (0, 255, 0, 255) and preview.getpixel((5, 5))[3] == 0
    page.copy_html()
    assert "site.webmanifest" in QApplication.clipboard().text()
    target = tmp_path / "saida.zip"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    assert page.save.save() == target and zipfile.is_zipfile(target)

    page.set_source(_logo(tmp_path / "a.png"))
    page.generate()
    wait()
    assert page.save.isEnabled() and not page.previews["favicon-16x16.png"].pixmap().isNull()
    svg.write_text("não é svg")
    page.set_source(svg)
    page.generate()
    assert "SVG inválido" in page.status.text() and not page.save.isEnabled()
    loop.run_until_complete(loop.shutdown_default_executor())
    loop.close()
    asyncio.set_event_loop(None)


# -- o SVG é desenhado só com o que está dentro dele --
BLUE, RED, NOTHING = 0xFF0000FF, 0xFFFF0000, 0xFF000000
_ROOT = (
    '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"'
    ' width="50" height="50">'
)


def picture() -> bytes:
    image = QImage(8, 8, QImage.Format.Format_RGB32)
    image.fill(BLUE)
    output = QByteArray()
    buffer = QBuffer(output)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(output.data())


def svg(body: str, before: str = "") -> str:
    return f"{before}{_ROOT}{body}</svg>"


def image(href: str, name: str = "xlink:href") -> str:
    return f'<image {name}="{href}" width="50" height="50"/>'


def embedded(content: bytes, kind: str) -> str:
    return f"data:image/{kind};base64,{base64.b64encode(content).decode()}"


@pytest.fixture
def color(qtbot, tmp_path):
    def draw(text: str) -> int:
        path = tmp_path / "logo.svg"
        path.write_text(text, encoding="utf-8")
        return QImage.fromData(render_svg(path)).pixel(25, 25)

    return draw


def test_embedded_picture_gradient_and_link(color):
    assert color(svg(image(embedded(picture(), "png")))) == BLUE
    drawing = (
        '<defs><linearGradient id="a"><stop stop-color="red"/></linearGradient>'
        '<linearGradient id="b" xlink:href="#a"/></defs>'
        '<a xlink:href="https://exemplo.test"><rect width="50" height="50" fill="url(#b)"/></a>'
    )
    assert color(svg(drawing)) == RED


def test_other_files_are_not_used(color, tmp_path):
    other = tmp_path / "outra.png"
    other.write_bytes(picture())
    inner = svg(image(other.as_posix())).encode()
    entity = f'<!DOCTYPE svg [<!ENTITY e "{other.as_posix()}">]>'
    for text in (
        svg(image(other.as_posix())),
        svg(image(other.as_posix(), "href")),
        svg(image("&e;"), entity),
        svg(image(embedded(inner, "svg+xml"))),
        svg(image(embedded(inner, "png"))),
        svg(image("data:image/png;base64,!!!!")),
    ):
        with pytest.raises(IconError, match="Incorpore as imagens"):
            color(text)


def test_style_of_another_file_is_ignored(color, tmp_path):
    style = tmp_path / "estilo.css"
    style.write_text("rect{fill:#00ff00}")
    before = f'<?xml-stylesheet href="{style.as_posix()}" type="text/css"?>'
    assert color(svg('<rect width="50" height="50"/>', before)) == NOTHING


@pytest.mark.parametrize("text", ["", "não é svg", "<svg", "<a>" * 5])
def test_invalid(color, text):
    with pytest.raises(IconError, match="SVG inválido"):
        color(text)
