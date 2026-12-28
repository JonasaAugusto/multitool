import io
import threading
import time
import zipfile

import pytest
from PIL import Image

from .. import logic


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


def _photos(folder, count):
    paths = []
    for number in range(count):
        size = (300 + 10 * number, 200)
        paths.append(_image(folder / f"foto{number:02d}.png", size, (number * 9, 40, 200)))
    return paths


def test_parallel_batch_equals_one_image_at_a_time(tmp_path, monkeypatch):
    paths = _photos(tmp_path, 14)
    broken = tmp_path / "ruim.png"
    broken.write_bytes(b"nada")
    paths.insert(5, broken)
    options = logic.Options(resize="fit", width=120, text="marca", format="jpg")
    results = {}
    for workers in (1, 6):
        monkeypatch.setattr(logic, "default_workers", lambda workers=workers: workers)
        out = tmp_path / f"saida{workers}"
        out.mkdir()
        seen = []
        result = logic.run_batch(
            paths, options, out, lambda done, total, seen=seen: seen.append(done)
        )
        assert seen == list(range(1, 16))
        with zipfile.ZipFile(result.path) as archive:
            names = archive.namelist()
            results[workers] = (names, [archive.read(n) for n in names], result.errors)
    assert results[1] == results[6]
    assert results[6][0][:2] == ["foto00_editado.jpg", "foto01_editado.jpg"]
    assert len(results[6][0]) == 14 and "ruim.png" in results[6][2][0]


def test_parallel_batch_really_overlaps_and_respects_the_pixel_budget(tmp_path, monkeypatch):
    paths = _photos(tmp_path, 8)
    active, most, lock = 0, 0, threading.Lock()
    original = logic.process

    def slow(*arguments, **options):
        nonlocal active, most
        with lock:
            active += 1
            most = max(most, active)
        time.sleep(0.05)
        try:
            return original(*arguments, **options)
        finally:
            with lock:
                active -= 1

    monkeypatch.setattr(logic, "process", slow)
    monkeypatch.setattr(logic, "default_workers", lambda: 4)
    out = tmp_path / "saida"
    out.mkdir()
    assert logic.run_batch(paths, logic.Options(format="jpg"), out).count == 8
    assert 2 <= most <= 4
    # Com o teto abaixo de duas imagens, anda uma por vez, e o lote ainda termina.
    most = 0
    monkeypatch.setattr(logic, "_PIXEL_BUDGET", 300 * 200 + 1)
    assert logic.run_batch(paths, logic.Options(format="jpg"), out).count == 8
    assert most == 1


def test_pixel_estimate_counts_the_larger_of_source_and_result(tmp_path):
    path = _image(tmp_path / "a.png", (400, 200))
    assert logic._pixels(path, logic.Options(format="jpg")) == 80_000
    assert logic._pixels(path, logic.Options(resize="percent", percent=200)) == 320_000
    assert logic._pixels(path, logic.Options(resize="percent", percent=10)) == 80_000
    assert logic._pixels(tmp_path / "falta.png", logic.Options(format="jpg")) == 0


def test_cancel_in_a_parallel_batch_stops_and_leaves_nothing(tmp_path, monkeypatch):
    paths = _photos(tmp_path, 12)
    monkeypatch.setattr(logic, "default_workers", lambda: 3)
    out = tmp_path / "saida"
    out.mkdir()
    cancel = threading.Event()
    calls = []
    original = logic.process

    def counted(path, *arguments, **options):
        calls.append(path)
        return original(path, *arguments, **options)

    monkeypatch.setattr(logic, "process", counted)

    def progress(done, total):
        if done == 2:
            cancel.set()

    with pytest.raises(logic.ProcessCancelled):
        logic.run_batch(paths, logic.Options(format="jpg"), out, progress, cancel=cancel)
    assert list(out.iterdir()) == []
    assert len(calls) < 12  # as que ainda estavam na fila não foram tratadas
    assert not [t for t in threading.enumerate() if t.name.startswith("lote-imagens")]
