import io
import json

import pytest
from PIL import Image, ImageDraw

from .. import logic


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
