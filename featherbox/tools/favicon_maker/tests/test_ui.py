import asyncio
import zipfile

from PySide6.QtWidgets import QApplication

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
