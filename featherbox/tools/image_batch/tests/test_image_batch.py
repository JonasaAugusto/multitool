import asyncio
import io
import zipfile

import pytest
from PIL import Image

from featherbox.tools.image_batch import logic
from featherbox.ui import dialogs


def _image(path, size=(400, 200), color=(10, 20, 30), **save):
    Image.new("RGBA" if len(color) == 4 else "RGB", size, color).save(path, **save)
    return path


def _load(data):
    return Image.open(io.BytesIO(data))


@pytest.mark.parametrize(
    "options,expected",
    [
        (logic.Options(crop="aspect", aspect=(1, 1)), (200, 200)),
        (logic.Options(crop="aspect", aspect=(4, 1)), (400, 100)),
        (logic.Options(crop="margins", margins=(10, 20, 30, 40)), (360, 140)),
        (logic.Options(resize="fit", width=100, height=100), (100, 50)),
        (logic.Options(resize="fit", width=0, height=100), (200, 100)),
        (logic.Options(resize="fit", width=800), (400, 200)),
        (logic.Options(resize="fit", width=800, upscale=True), (800, 400)),
        (logic.Options(resize="exact", width=30, height=70), (30, 70)),
        (logic.Options(resize="percent", percent=25), (100, 50)),
        (logic.Options(crop="aspect", resize="percent", percent=50), (100, 100)),
    ],
)
def test_geometry(tmp_path, options, expected):
    name, data = logic.process(_image(tmp_path / "a.png"), options)
    assert name == "a_editado.png" and _load(data).size == expected


@pytest.mark.parametrize("position", ["bottom-right", "top-left", "center", "tile"])
def test_text_watermark_position(tmp_path, position):
    source = _image(tmp_path / "a.png", (400, 400), (0, 0, 0))
    options = logic.Options(text="Ação", position=position, opacity=100, size=30)
    image = _load(logic.process(source, options)[1]).convert("L")
    left, top, right, bottom = image.getbbox()
    if position == "bottom-right":
        assert left > 200 and top > 200
    elif position == "top-left":
        assert right < 200 and bottom < 200
    elif position == "center":
        assert abs((left + right) / 2 - 200) < 10 and abs((top + bottom) / 2 - 200) < 10
    else:
        assert right - left > 300 and bottom - top > 300


def test_logo_watermark_opacity(tmp_path):
    source = _image(tmp_path / "a.png", (100, 100), (0, 0, 0))
    logo = _image(tmp_path / "logo.png", (10, 10), (255, 255, 255, 255))
    options = logic.Options(logo=logo, position="center", opacity=50, size=20)
    image = _load(logic.process(source, options)[1])
    assert image.getpixel((50, 50))[0] == pytest.approx(127, abs=2)
    assert image.getpixel((5, 5)) == (0, 0, 0)


def test_formats_strip_metadata_and_flatten(tmp_path):
    exif = Image.Exif()
    exif[0x010F] = "Camera"
    exif[0x0112] = 6  # girada 90 graus
    source = _image(tmp_path / "foto.jpg", (60, 40), exif=exif)
    name, data = logic.process(source, logic.Options(resize="percent", percent=100))
    result = _load(data)
    assert name == "foto_editado.jpg" and result.size == (40, 60) and not dict(result.getexif())
    clear = _image(tmp_path / "t.png", (5, 5), (0, 0, 0, 0))
    name, data = logic.process(clear, logic.Options(format="jpg"))
    assert name == "t_editado.jpg" and _load(data).getpixel((2, 2)) == (255, 255, 255)
    assert _load(logic.process(clear, logic.Options(format="webp"))[1]).format == "WEBP"


@pytest.mark.parametrize(
    "options",
    [
        logic.Options(),
        logic.Options(resize="fit"),
        logic.Options(resize="exact", width=10),
        logic.Options(crop="margins"),
        logic.Options(text="x", opacity=0),
        logic.Options(text="x", color="branco"),
        logic.Options(crop="margins", margins=(500, 0, 0, 0)),
        logic.Options(resize="percent", percent=1000),
    ],
)
def test_invalid(tmp_path, options):
    size = (4000, 200) if options.percent == 1000 else (400, 200)
    with pytest.raises(logic.ImageError):
        logic.process(_image(tmp_path / "a.png", size), options)


def test_batch_zip_errors_and_originals_untouched(tmp_path):
    (tmp_path / "x").mkdir()
    first = _image(tmp_path / "a.png")
    second = _image(tmp_path / "x" / "a.png")
    broken = tmp_path / "ruim.png"
    broken.write_bytes(b"nada")
    animated = tmp_path / "anim.gif"
    frames = [Image.new("RGB", (4, 4), color) for color in ("black", "white")]
    frames[0].save(animated, save_all=True, append_images=frames[1:])
    before = first.read_bytes()
    out = tmp_path / "saida"
    out.mkdir()
    seen = []
    result = logic.run_batch(
        [first, second, broken, animated],
        logic.Options(resize="percent", percent=10),
        out,
        lambda done, total: seen.append(done),
    )
    assert result.count == 2 and len(result.errors) == 2 and seen == [1, 2, 3, 4]
    assert "animadas" in result.errors[1]
    with zipfile.ZipFile(result.path) as archive:
        assert archive.namelist() == ["a_editado.png", "a_editado (2).png"]
    assert first.read_bytes() == before
    nothing = logic.run_batch([broken, broken], logic.Options(format="png"), out)
    assert nothing.path is None and nothing.count == 0
    with pytest.raises(logic.ImageError):
        logic.run_batch([], logic.Options(format="png"), out)


def test_page(qtbot, tool_context, tmp_path, monkeypatch):
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    def wait():
        loop.run_until_complete(asyncio.wait([page.task]))
        loop.run_until_complete(asyncio.sleep(0))

    ctx = tool_context("image_batch")
    page = ctx.app.registry.page_class("image_batch")(ctx)
    qtbot.addWidget(page)
    page.process_all()
    assert "Adicione" in page.status.text()
    first, second = _image(tmp_path / "a.png"), _image(tmp_path / "b.png")
    page.add_files([first, second, first])
    assert page.files.count() == 2
    page.apply_params({"largura": 100, "formato": "jpg", "marca": "teste"})
    page.show_preview()
    wait()
    assert "100 x 50" in page.status.text() and ctx.app.trash.count_pending() == 0
    page.process_all()
    wait()
    assert page.save.artifact.name.endswith(".zip") and ctx.app.trash.count_pending() == 1

    # uma só imagem: sai a própria imagem, e o original não pode ser sobrescrito
    page.clear_files()
    page.add_files([first])
    page.format.setCurrentIndex(0)
    page.process_all()
    wait()
    assert page.save.artifact.name == "a_editado.png"
    before, refused = first.read_bytes(), []
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(first).upper())
    monkeypatch.setattr(dialogs, "error", lambda *a: refused.append(a))
    page.save.click()
    assert refused and first.read_bytes() == before
    target = tmp_path / "saida.png"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    assert page.save.save() == target and _load(target.read_bytes()).size == (100, 50)
    assert not list(ctx.app.trash.temp_root.iterdir())
    loop.run_until_complete(loop.shutdown_default_executor())
    loop.close()
    asyncio.set_event_loop(None)
