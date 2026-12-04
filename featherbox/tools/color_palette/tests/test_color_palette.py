import asyncio
import io
import json

import pytest
from PIL import Image, ImageDraw
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from featherbox.tools.color_palette import logic
from featherbox.ui import dialogs


def _sample(path):
    image = Image.new("RGB", (1000, 800), (240, 240, 240))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 999, 199), fill=(17, 34, 51))
    draw.rectangle((0, 700, 199, 799), fill=(220, 40, 60))
    draw.rectangle((200, 700, 399, 799), fill=(221, 41, 61))  # quase igual: agrupa
    image.save(path)
    return path


def test_exact_colors_sorted_by_share(tmp_path):
    swatches = logic.extract(_sample(tmp_path / "a.png"), 8).swatches
    assert [s.hex for s in swatches[:2]] == ["#F0F0F0", "#112233"]
    assert len(swatches) == 3 and swatches[2].hex in ("#DC283C", "#DD293D")
    assert sum(s.percent for s in swatches) == pytest.approx(100)
    assert swatches[2].percent == pytest.approx(5, abs=0.5)
    assert swatches[0].text_color == "#000000" and swatches[1].text_color == "#FFFFFF"


def test_transparency_and_bytes():
    image = Image.new("RGBA", (10, 10), (255, 0, 0, 0))
    image.paste((0, 0, 255, 255), (0, 0, 5, 10))
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    assert [s.hex for s in logic.extract(buffer.getvalue(), 4).swatches] == ["#0000FF"]


def test_exports(tmp_path):
    swatches = logic.extract(_sample(tmp_path / "a.png"), 2).swatches
    assert b"--color-1: #F0F0F0;" in logic.export(swatches, "css")
    assert json.loads(logic.export(swatches, "json"))[1]["rgb"] == [17, 34, 51]
    assert logic.export(swatches, "txt") == b"#F0F0F0\n#112233\n"
    strip = Image.open(io.BytesIO(logic.export(swatches, "png")))
    assert strip.size == (360, 220) and strip.getpixel((5, 5)) == (240, 240, 240)
    with pytest.raises(logic.PaletteError):
        logic.export(swatches, "gif")


def test_errors(tmp_path):
    bad = tmp_path / "x.png"
    bad.write_text("nada")
    with pytest.raises(logic.PaletteError, match="abrir"):
        logic.extract(bad)
    with pytest.raises(logic.PaletteError, match="cores"):
        logic.extract(_sample(tmp_path / "a.png"), 99)
    Image.new("RGBA", (2, 2), (0, 0, 0, 0)).save(tmp_path / "t.png")
    with pytest.raises(logic.PaletteError, match="transparente"):
        logic.extract(tmp_path / "t.png")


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
