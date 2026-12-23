import io
import random
import struct
import zlib

import pytest
from PIL import Image, ImageChops, PngImagePlugin

from .. import render
from ..logic import Arrow, CaptureError, Rect, Redaction, Shape, Text, physical_rect

AREA = Rect(13, 9, 30, 20)
FORMATS = ["png", "jpg"]


def noise(seed, width=64, height=48):
    return Image.frombytes(
        "RGB", (width, height), random.Random(seed).randbytes(width * height * 3)
    )


def box(rect):
    return rect.x, rect.y, rect.right, rect.bottom


def reopen(data):
    image = Image.open(io.BytesIO(data))
    image.load()
    return image


def colors(image, rect):
    return {color for _, color in image.crop(box(rect)).getcolors(rect.width * rect.height)}


def png_blocks(data):
    names, position = [], 8
    while position < len(data):
        size, name = struct.unpack_from(">I4s", data, position)
        names.append(name)
        position += 12 + size
    assert position == len(data)  # nada depois do fim da imagem
    return names


# -- tarja ----------------------------------------------------------------
def test_no_original_pixel_survives_under_the_redaction():
    original = noise(1)
    saved = reopen(render.encode(render.render(original, [Redaction(AREA, "#123456")]), "png"))
    assert colors(original, AREA) != {(0x12, 0x34, 0x56)}
    assert colors(saved, AREA) == {(0x12, 0x34, 0x56)}
    # em volta, nada muda: a tarja tem exatamente o tamanho pedido
    expected = original.copy()
    expected.paste((0x12, 0x34, 0x56), box(AREA))
    assert saved.tobytes() == expected.tobytes()


@pytest.mark.parametrize("fmt", FORMATS)
def test_file_does_not_depend_on_what_was_covered(fmt):
    """A prova mais forte: segredos diferentes geram o mesmo arquivo, byte a byte."""
    files = set()
    for seed in (2, 3, 4):
        image = noise(1)
        image.paste(noise(seed, AREA.width, AREA.height), box(AREA))
        files.add(render.encode(render.render(image, [Redaction(AREA)]), fmt))
    assert len(files) == 1


@pytest.mark.parametrize("scale", [1.0, 1.25, 1.5, 1.75, 2.0])
def test_redaction_chosen_on_a_scaled_screen_covers_the_whole_secret(scale):
    """O segredo ocupa todo pixel que a área lógica toca, mesmo em parte; nenhum pode sobrar."""
    secret = (255, 0, 255)
    side = round(40 * scale)
    for start in range(1, 12):
        image = Image.new("RGB", (side, side), "white")
        for y in range(side):
            for x in range(side):
                if all(p + 1 > start * scale and p < (start + 9) * scale for p in (x, y)):
                    image.putpixel((x, y), secret)
        area = physical_rect(scale, start, start, start + 9, start + 9, side, side)
        result = render.render(image, [Redaction(area)])
        assert colors(image, Rect(0, 0, side, side)) == {WHITE, secret}
        assert colors(result, Rect(0, 0, side, side)) == {WHITE, (0, 0, 0)}


def test_redaction_past_the_border_covers_up_to_it():
    result = render.render(
        noise(1), [Redaction(Rect(-10, -10, 20, 20)), Redaction(Rect(60, 40, 99, 99))]
    )
    assert colors(result, Rect(0, 0, 10, 10)) == {(0, 0, 0)}
    assert colors(result, Rect(60, 40, 4, 8)) == {(0, 0, 0)}
    assert result.getpixel((10, 10)) == noise(1).getpixel((10, 10))


def variants():
    base = noise(5)
    alpha = base.convert("RGBA")
    alpha.putalpha(noise(6).convert("L"))
    transparent_palette = base.quantize(16)
    transparent_palette.info["transparency"] = 3
    sixteen = Image.frombytes("I;16", base.size, random.Random(7).randbytes(64 * 48 * 2))
    return {
        "RGBA": alpha,
        "LA": alpha.convert("LA"),
        "P": base.quantize(16),
        "P com transparência": transparent_palette,
        "I;16": sixteen,
        "I": sixteen.convert("I"),
        "L": base.convert("L"),
        "1": base.convert("1"),
        "CMYK": base.convert("CMYK"),
    }


@pytest.mark.parametrize("name", variants())
def test_redaction_is_opaque_in_every_kind_of_image(name):
    image = variants()[name]
    before = image.tobytes()
    saved = reopen(render.encode(render.render(image, [Redaction(AREA)]), "png"))
    assert saved.mode == "RGB" and not saved.has_transparency_data
    assert colors(saved, AREA) == {(0, 0, 0)}
    assert len(colors(saved, Rect(0, 0, 64, 9))) > 1  # o resto continua lá
    assert image.tobytes() == before


def test_colors_hidden_by_transparency_are_dropped():
    image = Image.new("RGBA", (4, 4), (200, 10, 10, 0))
    assert colors(render.render(image, []), Rect(0, 0, 4, 4)) == {(255, 255, 255)}


def test_sixteen_bits_keep_the_brightness():
    image = Image.new("I;16", (2, 1))
    image.putpixel((0, 0), 65_535)
    image.putpixel((1, 0), 0x8000)
    result = render.render(image, [])
    assert [result.getpixel((x, 0))[0] for x in (0, 1)] == [255, 128]


def test_original_is_not_changed():
    image = noise(1)
    image.info["comment"] = "x"
    result = render.render(image, [Redaction(AREA)])
    assert image.tobytes() == noise(1).tobytes()
    assert result.info == {}
    assert render.render(image, []) is not image


def test_unknown_annotation_is_refused():
    with pytest.raises(CaptureError):
        render.render(noise(1), ["tarja"])


def test_crop():
    assert render.crop(noise(1), AREA).tobytes() == noise(1).crop(box(AREA)).tobytes()
    assert render.crop(noise(1), Rect(60, 40, 50, 50)).size == (4, 8)
    with pytest.raises(CaptureError, match="fora"):
        render.crop(noise(1), Rect(64, 0, 5, 5))


# -- setas e formas -------------------------------------------------------
WHITE, RED = (255, 255, 255), (255, 0, 0)


def drawn(*items, size=(120, 100)):
    return render.render(Image.new("RGB", size, "white"), items)


def bounds(image):
    """Área com alguma tinta."""
    return Image.eval(image.convert("L"), lambda value: 255 - value).getbbox()


def test_rectangle_is_exact_and_stays_inside_the_area():
    image = drawn(Shape("retangulo", Rect(10, 20, 50, 30), "#ff0000", 3))
    expected = Image.new("RGB", (120, 100), "white")
    expected.paste(RED, (10, 20, 60, 50))
    expected.paste("white", (13, 23, 57, 47))
    assert image.tobytes() == expected.tobytes()


def test_thick_outline_in_a_small_area_fills_it():
    for kind in ("retangulo", "elipse"):
        image = drawn(Shape(kind, Rect(10, 20, 9, 9), "#ff0000", 64))
        assert image.getpixel((14, 24)) == RED and bounds(image) == (10, 20, 19, 29)


def test_ellipse_touches_the_four_sides_and_is_smooth():
    image = drawn(Shape("elipse", Rect(10, 20, 80, 60), "#ff0000", 4))
    assert bounds(image) == (10, 20, 90, 80)
    for point in [(12, 50), (87, 50), (50, 22), (50, 77)]:
        assert image.getpixel(point) == RED
    assert image.getpixel((50, 50)) == WHITE and image.getpixel((11, 21)) == WHITE
    assert len(colors(image, Rect(0, 0, 120, 100))) > 3  # tons intermediários na borda


def test_arrow_points_to_the_end():
    image = drawn(Arrow(10, 50, 100, 50, "#ff0000", 4))
    left, top, right, bottom = bounds(image)
    assert left == 10 and right in (100, 101)

    def thickness(x):
        return sum(image.getpixel((x, y)) != WHITE for y in range(100))

    assert thickness(40) in (4, 5) and thickness(82) > 12 > thickness(97)
    assert abs((top + bottom) / 2 - 50.5) <= 0.5
    backwards = drawn(Arrow(100, 50, 10, 50, "#ff0000", 4))
    assert sum(backwards.getpixel((28, y)) != WHITE for y in range(100)) > 12


@pytest.mark.parametrize(
    "item",
    [
        Arrow(5, 90, 115, 8, width=6),
        Arrow(-300, -200, 400, 250, width=12),
        Arrow(60, 95, 60, 3),
        Arrow(3, 3, 4, 4, width=64),
        Shape("elipse", Rect(2, 3, 110, 90), width=5),
        Shape("elipse", Rect(-200, -100, 300, 180), width=9),
        Shape("elipse", Rect(20, 5, 9, 90), width=2),
    ],
)
def test_drawing_in_tiles_leaves_no_seams_or_gaps(item, monkeypatch):
    """Tolera um dos 16 pontos de um pixel: o Pillow arredonda conforme a posição na máscara."""
    whole = drawn(item)
    for tile in (7, 16, 33):
        monkeypatch.setattr(render, "_TILE", tile)
        difference = ImageChops.difference(drawn(item), whole)
        assert max(high for _, high in difference.getextrema()) <= 16


def test_drawing_outside_the_image_changes_nothing():
    items = [
        Arrow(500, 500, 600, 600),
        Shape("elipse", Rect(-50, -50, 20, 20)),
        Shape("retangulo", Rect(300, 0, 20, 20)),
    ]
    assert bounds(drawn(*items)) is None


def test_text_has_accents():
    accented, plain = drawn(Text(5, 5, "ação", size=40)), drawn(Text(5, 5, "acao", size=40))
    assert bounds(accented)[1] < bounds(plain)[1]  # o til fica acima
    assert bounds(accented)[3] > bounds(plain)[3]  # a cedilha, abaixo
    missing = drawn(Text(5, 5, "a\uffff\uffffo", size=40))
    assert accented.tobytes() != missing.tobytes()


def test_text_position_color_and_lines():
    one, two = drawn(Text(20, 10, "H", "#ff0000", 30)), drawn(Text(20, 10, "H\nH", "#ff0000", 30))
    left, top, _, bottom = bounds(one)
    assert 20 <= left < 28 and 10 <= top < 30
    assert RED in colors(one, Rect(0, 0, 120, 100))
    assert bounds(two)[3] > bottom + 20
    assert drawn(Text(20, 10, "H\r\nH", "#ff0000", 30)).tobytes() == two.tobytes()


def test_text_past_the_border_is_cut():
    assert bounds(drawn(Text(-10, -10, "texto comprido " * 5, size=60)))[2] == 120


def test_font_never_comes_from_the_current_folder(tmp_path, monkeypatch):
    expected = drawn(Text(5, 5, "ação"))
    for name in ("segoeui.ttf", "arial.ttf", "DejaVuSans.ttf"):
        (tmp_path / name).write_bytes(b"isto nao e uma fonte")
    monkeypatch.chdir(tmp_path)
    assert drawn(Text(5, 5, "ação")).tobytes() == expected.tobytes()


def test_items_are_drawn_in_order():
    cover, line = Redaction(Rect(0, 0, 120, 100)), Arrow(10, 50, 100, 50, "#ff0000")
    assert colors(drawn(line, cover), Rect(0, 0, 120, 100)) == {(0, 0, 0)}
    assert drawn(cover, line).getpixel((50, 50)) == RED


@pytest.mark.parametrize("fmt", FORMATS)
def test_drawing_over_the_redaction_does_not_bring_pixels_back(fmt):
    over = [
        Redaction(AREA),
        Arrow(15, 12, 40, 26),
        Shape("elipse", AREA, width=2),
        Shape("retangulo", Rect(16, 12, 20, 12), width=1),
        Text(14, 8, "ação", size=16),
    ]
    files = set()
    for seed in (2, 3):
        image = noise(1)
        image.paste(noise(seed, AREA.width, AREA.height), box(AREA))
        files.add(render.encode(render.render(image, over), fmt))
    assert len(files) == 1


# -- arquivo --------------------------------------------------------------
def with_metadata(fmt):
    """Imagem com EXIF, texto, comentário, perfil de cor e miniatura, todos com um segredo."""
    image = noise(1)
    exif = Image.Exif()
    exif[0x010E] = "SEGREDO-exif"
    exif[0x0112] = 1
    options = {"exif": exif.tobytes(), "icc_profile": b"SEGREDO-perfil" * 20}
    if fmt == "png":
        text = PngImagePlugin.PngInfo()
        text.add_text("Comment", "SEGREDO-texto")
        text.add_itxt("XML:com.adobe.xmp", "SEGREDO-xmp")
        options["pnginfo"] = text
    else:
        options["comment"] = b"SEGREDO-comentario"
    output = io.BytesIO()
    image.save(output, {"png": "PNG", "jpg": "JPEG"}[fmt], **options)
    assert output.getvalue().count(b"SEGREDO") >= 3
    return output.getvalue()


@pytest.mark.parametrize("target", FORMATS)
@pytest.mark.parametrize("source", FORMATS)
def test_saved_file_has_only_pixels(source, target):
    image = reopen(with_metadata(source))
    for data in (render.encode(render.render(image, []), target), render.encode(image, target)):
        assert b"SEGREDO" not in data and b"Exif" not in data and b"ICC_PROFILE" not in data
        saved = reopen(data)
        assert not saved.getexif() and "icc_profile" not in saved.info
        if target == "png":
            assert set(png_blocks(data)) == {b"IHDR", b"IDAT", b"IEND"} and saved.info == {}
        else:
            assert data.count(b"\xff\xd8\xff") == 1  # nenhuma miniatura embutida
            assert data.endswith(b"\xff\xd9")
            assert set(saved.info) <= {"jfif", "jfif_version", "jfif_unit", "jfif_density", "dpi"}


def test_jpeg_keeps_full_color_resolution():
    saved = reopen(render.encode(noise(1), "jpg"))
    assert [layer[1:3] for layer in saved.layer] == [(1, 1)] * 3


def test_unsupported_output_is_refused():
    with pytest.raises(CaptureError, match="png ou jpg"):
        render.encode(noise(1), "gif")
    with pytest.raises(CaptureError, match="PNG"):
        render.encode(Image.new("RGB", (65_536, 1)), "jpg")


# -- leitura --------------------------------------------------------------
def saved_as(image, fmt, **options):
    output = io.BytesIO()
    image.save(output, fmt, **options)
    return output.getvalue()


def test_load_returns_clean_rgb():
    for fmt in FORMATS:
        image = render.load(with_metadata(fmt))
        assert image.mode == "RGB" and image.size == (64, 48) and image.info == {}
    assert render.load(saved_as(noise(1), "PNG")).tobytes() == noise(1).tobytes()


def test_load_puts_transparency_over_white():
    data = saved_as(Image.new("RGBA", (4, 4), (200, 10, 10, 0)), "PNG")
    assert colors(render.load(data), Rect(0, 0, 4, 4)) == {WHITE}


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "TIFF", "WEBP"])
def test_load_applies_the_orientation(fmt):
    """Sem isso, a tarja cairia em outro lugar da foto que a pessoa vê."""
    image = Image.new("RGB", (40, 20), "white")
    image.paste(RED, (0, 0, 20, 20))
    exif = Image.Exif()
    exif[0x0112] = 6  # girar 90 graus no sentido horário: a esquerda vai para cima
    options = {"lossless": True} if fmt == "WEBP" else {}
    result = render.load(saved_as(image, fmt, exif=exif, **options))
    assert result.size == (20, 40)
    assert result.getpixel((10, 5))[1] < 20 and result.getpixel((10, 35))[1] > 235


def test_load_reads_only_the_first_frame():
    frames = [Image.new("RGB", (8, 8), color) for color in ("red", "blue")]
    data = saved_as(frames[0], "GIF", save_all=True, append_images=frames[1:])
    assert colors(render.load(data), Rect(0, 0, 8, 8)) == {RED}


def huge_png(width, height):
    """Cabeçalho que promete muito mais do que o arquivo tem."""

    def block(name, body):
        return (
            struct.pack(">I", len(body)) + name + body + struct.pack(">I", zlib.crc32(name + body))
        )

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    pixels = block(b"IDAT", zlib.compress(b"\0" * 10))
    return b"\x89PNG\r\n\x1a\n" + block(b"IHDR", header) + pixels + block(b"IEND", b"")


@pytest.mark.parametrize("side", [10_001, 50_000])
def test_load_refuses_too_many_pixels_before_decoding(side):
    with pytest.raises(CaptureError, match="100 milhões"):
        render.load(huge_png(side, side))


def test_load_refuses_too_many_bytes(monkeypatch):
    monkeypatch.setattr(render, "MAX_BYTES", 10)
    with pytest.raises(CaptureError, match="100 MB"):
        render.load(b"x" * 11)


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"nada",
        saved_as(noise(1), "PNG")[:2000],
        saved_as(noise(1), "JPEG")[:1000],
        saved_as(noise(1), "PPM"),
        b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 10 10\n",
    ],
    ids=["vazio", "texto", "png cortado", "jpeg cortado", "ppm", "eps"],
)
def test_load_explains_invalid_images(data):
    with pytest.raises(CaptureError, match="Não foi possível abrir"):
        render.load(data)
