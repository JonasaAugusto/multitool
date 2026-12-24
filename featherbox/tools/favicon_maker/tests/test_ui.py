import asyncio
import base64
import zipfile

import pytest
from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from featherbox.tools.favicon_maker.logic import IconError
from featherbox.tools.favicon_maker.ui import render_svg
from featherbox.ui import dialogs

from .test_logic import _logo, _open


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
