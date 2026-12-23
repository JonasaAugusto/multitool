import asyncio

from PIL import Image
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from featherbox.ui import dialogs

from .test_logic import _sample


def test_page(qtbot, tool_context, tmp_path, monkeypatch):
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    def wait():
        loop.run_until_complete(asyncio.wait([page.task]))
        loop.run_until_complete(asyncio.sleep(0))

    ctx = tool_context("color_palette")
    page = ctx.app.registry.page_class("color_palette")(ctx)
    qtbot.addWidget(page)
    page.apply_params({"cores": 3})
    page.load(_sample(tmp_path / "a.png"))
    wait()
    assert len(page.swatch_buttons) == 3
    page.swatch_buttons[0].click()
    assert QApplication.clipboard().text() == "#F0F0F0"
    page.export()
    target = tmp_path / "paleta.css"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    assert page.save.save() == target and "#112233" in target.read_text()

    page.load(b"lixo")
    wait()
    assert "abrir" in page.status.text() and not page.export_button.isEnabled()
    assert not page.swatch_buttons

    QApplication.clipboard().clear()
    page.paste_image()
    assert "área de transferência" in page.status.text()
    clip = Image.open(tmp_path / "a.png").convert("RGB")
    image = QImage(
        clip.tobytes(), clip.width, clip.height, 3 * clip.width, QImage.Format.Format_RGB888
    )
    QApplication.clipboard().setImage(image.copy())
    page.paste_image()
    wait()
    assert page.swatch_buttons[0].text().startswith("#F0F0F0")
    loop.run_until_complete(loop.shutdown_default_executor())
    loop.close()
    asyncio.set_event_loop(None)
