import io
import random
import threading
import zipfile

import pytest
from PIL import Image, ImageDraw

from featherbox_kit.processes import ProcessCancelled

from .. import logic
from ..background import Mask

BLUE, RED, GREEN = (90, 140, 190), (210, 60, 40), (0, 255, 0)


def _load(data):
    return Image.open(io.BytesIO(data))


def _mask(size, box, value=255):
    """Máscara de um ponto por pixel, com o assunto no retângulo."""
    image = Image.new("L", size, 0)
    image.paste(value, box)
    return Mask(*size, image.tobytes())


def _scene(path, size=(900, 300), box=(40, 60, 220, 240), color=BLUE):
    image = Image.new("RGBA" if len(color) == 4 else "RGB", size, color)
    ImageDraw.Draw(image).rectangle((box[0], box[1], box[2] - 1, box[3] - 1), fill=RED)
    image.save(path)
    return path, _mask(size, box)


# -- fundo -------------------------------------------------------------------
@pytest.mark.parametrize("kind", ["keep", "png", "webp"])
def test_transparent_background(tmp_path, kind):
    path, mask = _scene(tmp_path / "a.png")
    options = logic.Options(background="transparent", format=kind)
    image = _load(logic.process(path, options, mask=mask)[1])
    assert image.mode == "RGBA" and image.size == (900, 300)
    assert image.getpixel((500, 150))[3] == 0 and image.getpixel((130, 150))[3] == 255
    assert image.getpixel((130, 150))[:3] == pytest.approx(RED, abs=6)
    assert image.getchannel("A").getbbox() == pytest.approx((40, 60, 220, 240), abs=1)


def test_removed_background_cannot_be_recovered(tmp_path):
    path, _ = _scene(tmp_path / "a.png")
    faint = _mask((900, 300), (0, 0, 900, 300), 5)
    subject = Image.frombytes("L", (900, 300), faint.data)
    subject.paste(255, (40, 60, 220, 240))
    mask = Mask(900, 300, subject.tobytes())
    options = logic.Options(background="transparent")
    image = _load(logic.process(path, options, mask=mask)[1])
    assert image.getpixel((500, 150)) == (0, 0, 0, 0)


@pytest.mark.parametrize("name", ["a.png", "a.jpg", "a.bmp", "a.gif"])
def test_colored_background(tmp_path, name):
    path, mask = _scene(tmp_path / name)
    image = _load(logic.process(path, logic.Options(background="#00ff00"), mask=mask)[1])
    image = image.convert("RGB")
    assert image.getpixel((500, 150)) == pytest.approx(GREEN, abs=6)
    assert image.getpixel((130, 150)) == pytest.approx(RED, abs=10)


def test_formats_without_transparency_are_refused_before_processing(tmp_path, monkeypatch):
    path, mask = _scene(tmp_path / "a.png")
    with pytest.raises(logic.ImageError, match="cor de fundo"):
        logic.process(path, logic.Options(background="transparent", format="jpg"), mask=mask)
    monkeypatch.setattr(logic, "_cut_out", lambda *_: pytest.fail("não devia processar"))
    for name in ("a.jpg", "a.bmp", "a.gif"):
        path, mask = _scene(tmp_path / name)
        with pytest.raises(logic.ImageError, match=f"^{name}: .*cor de fundo"):
            logic.process(path, logic.Options(background="transparent"), mask=mask)
    with pytest.raises(logic.ImageError, match="#RRGGBB"):
        logic.Options(background="verde").validate()


def test_existing_transparency_is_kept(tmp_path):
    path, _ = _scene(tmp_path / "a.png", (100, 100), (0, 0, 50, 100), (0, 0, 0, 0))
    options = logic.Options(background="transparent")
    both = _mask((100, 100), (0, 0, 100, 50))
    alpha = _load(logic.process(path, options, mask=both)[1]).getchannel("A")
    assert alpha.getbbox() == (0, 0, 50, 50)
    with pytest.raises(logic.ImageError, match="^a.png: .*já era transparente"):
        logic.process(path, options, mask=_mask((100, 100), (60, 0, 100, 100)))


def test_background_comes_before_the_watermark(tmp_path):
    path, mask = _scene(tmp_path / "a.png")
    options = logic.Options(
        background="transparent", text="Marca", position="right", opacity=100, size=30
    )
    alpha = _load(logic.process(path, options, mask=mask)[1]).getchannel("A")
    assert alpha.crop((500, 0, 900, 300)).getextrema()[1] == 255


def test_old_operations_ignore_the_mask(tmp_path):
    path, mask = _scene(tmp_path / "a.png")
    options = logic.Options(resize="percent", percent=50, text="Marca")
    assert not options.needs_mask
    assert logic.process(path, options, mask=mask) == logic.process(path, options)


def test_batch_leaves_out_what_has_no_subject(tmp_path):
    good, mask = _scene(tmp_path / "boa.png")
    lost, _ = _scene(tmp_path / "perdida.png")
    forgotten, _ = _scene(tmp_path / "esquecida.png")
    before = good.read_bytes()
    options = logic.Options(background="transparent")
    masks = {good: mask, lost: "perdida.png: assunto não identificado."}
    result = logic.run_batch([lost, good, forgotten], options, tmp_path, masks=masks)
    assert result.count == 1
    assert result.errors[0] == "perdida.png: assunto não identificado."
    assert result.errors[1].startswith("esquecida.png: falta separar")
    with zipfile.ZipFile(result.path) as archive:
        assert archive.namelist() == ["boa_editado.png"]
    assert good.read_bytes() == before
    with pytest.raises(logic.ImageError, match="não identificado"):
        logic.run_batch([lost], options, tmp_path, masks=masks)
    assert not (tmp_path / "perdida_editado.png").exists()


# -- recorte no assunto ------------------------------------------------------
def test_subject_at_the_left_is_whole_and_centered(tmp_path):
    path, mask = _scene(tmp_path / "a.png", box=(60, 100, 160, 200))
    before = _load(logic.process(path, logic.Options(crop="aspect"))[1])
    assert RED not in {color for _, color in before.getcolors()}  # o recorte no meio o perde
    warnings = []
    options = logic.Options(crop="subject", margin=10)
    data = logic.process(path, options, mask=mask, warn=warnings.append)[1]
    image = _load(data).convert("RGB")
    assert image.size == (120, 120) and not warnings
    assert dict((color, n) for n, color in image.getcolors())[RED] == 100 * 100
    assert image.getpixel((10, 10)) == image.getpixel((109, 109)) == RED
    assert image.getpixel((9, 60)) == image.getpixel((110, 60)) == BLUE


@pytest.mark.parametrize(
    "box,aspect,margin,expected",
    [
        ((400, 100, 500, 200), (1, 1), 0, (400, 100, 500, 200)),
        ((400, 100, 500, 200), (2, 1), 0, (350, 100, 550, 200)),
        ((0, 0, 100, 100), (1, 1), 50, (0, 0, 200, 200)),  # encosta no canto
        ((800, 200, 900, 300), (1, 1), 50, (700, 100, 900, 300)),
        ((400, 20, 660, 280), (1, 1), 50, (380, 0, 680, 300)),  # a folga diminui
        ((100, 100, 700, 200), (1, 1), 0, (250, 0, 550, 300)),  # não cabe
    ],
)
def test_crop_around(box, aspect, margin, expected):
    assert logic.crop_around((900, 300), box, aspect, margin) == expected


def test_subject_that_fits_is_never_cut():
    draw = random.Random(7)
    for _ in range(3000):
        size = draw.randint(1, 300), draw.randint(1, 300)
        left, top = draw.randrange(size[0]), draw.randrange(size[1])
        box = left, top, draw.randint(left + 1, size[0]), draw.randint(top + 1, size[1])
        aspect = draw.choice([(1, 1), (16, 9), (4, 5), (9, 16), (3, 2)])
        x, y, right, bottom = logic.crop_around(size, box, aspect, draw.randint(0, 100))
        assert 0 <= x < right <= size[0] and 0 <= y < bottom <= size[1]
        limit = logic.crop_box(size, logic.Options(crop="aspect", aspect=aspect))
        if box[2] - left <= limit[2] - limit[0] and box[3] - top <= limit[3] - limit[1]:
            assert x <= left and y <= top and right >= box[2] and bottom >= box[3]


def test_subject_larger_than_the_crop_is_told(tmp_path):
    path, mask = _scene(tmp_path / "a.png", box=(100, 100, 700, 200))
    options = logic.Options(crop="subject")
    result = logic.run_batch([path], options, tmp_path, masks={path: mask})
    assert result.count == 1 and not result.errors
    [warning] = result.warnings
    assert warning.startswith("a.png: o assunto não cabe")
    assert _load(result.path.read_bytes()).size == (300, 300)
    both = logic.run_batch([path, path], options, tmp_path, masks={path: mask})
    assert both.count == 2 and both.warnings == [warning] * 2


def test_background_crop_and_size_together(tmp_path):
    path, mask = _scene(tmp_path / "a.png", box=(60, 100, 160, 200))
    options = logic.Options(
        background="#00ff00", crop="subject", margin=50, resize="exact", width=50, height=50
    )
    image = _load(logic.process(path, options, mask=mask)[1])
    assert image.size == (50, 50)
    assert image.getpixel((2, 2)) == GREEN and image.getpixel((25, 25)) == RED


def test_crop_needs_a_subject(tmp_path):
    path, _ = _scene(tmp_path / "a.png")
    options = logic.Options(crop="subject")
    with pytest.raises(logic.ImageError, match="^a.png: assunto não identificado"):
        logic.process(path, options, mask=Mask(10, 10, bytes(100)))
    with pytest.raises(logic.ImageError, match="falta separar"):
        logic.process(path, options)
    with pytest.raises(logic.ImageError, match="folga"):
        logic.Options(crop="subject", margin=101).validate()


# -- interrupção -------------------------------------------------------------
def test_cancelled_batch_leaves_nothing(tmp_path):
    paths = [_scene(tmp_path / f"{number}.png")[0] for number in range(3)]
    out = tmp_path / "saida"
    out.mkdir()
    options, seen = logic.Options(format="webp"), []

    for stop_at in (1, 3):  # no meio e depois da última
        cancel = threading.Event()

        def progress(done, total, cancel=cancel, stop_at=stop_at):
            seen.append(done)
            if done == stop_at:
                cancel.set()

        with pytest.raises(ProcessCancelled):
            logic.run_batch(paths, options, out, progress, cancel=cancel)
        assert not any(out.iterdir())
    assert seen == [1, 1, 2, 3]
    with pytest.raises(ProcessCancelled):
        logic.run_batch(paths[:1], options, out, cancel=cancel)
    assert not any(out.iterdir())


def test_failure_to_write_leaves_nothing(tmp_path, monkeypatch):
    paths = [_scene(tmp_path / f"{number}.png")[0] for number in range(2)]
    out = tmp_path / "saida"
    out.mkdir()

    def full(*_):
        raise OSError("disco cheio")

    monkeypatch.setattr(logic.zipfile.ZipFile, "writestr", full)
    with pytest.raises(OSError, match="disco cheio"):
        logic.run_batch(paths, logic.Options(format="webp"), out)
    assert not any(out.iterdir())


def test_models_folder_is_found_from_the_logic(tmp_path):
    folder = logic.default_models_dir({"LOCALAPPDATA": str(tmp_path)})
    assert folder == tmp_path / "image_batch" / "modelos"
