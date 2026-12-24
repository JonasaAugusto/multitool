"""Leitura e gravação: orientação, cor, transparência, limites e arquivos hostis."""

from __future__ import annotations

import io
import struct
import zlib

import numpy as np
import pytest
from PIL import Image, ImageCms

from .. import images
from ..images import UpscaleError


def enlarged(source, destination):
    """Repete cada ponto em 4x, no lugar da rede, e grava."""
    original = images.load(source)
    color = original.color.repeat(4, 0).repeat(4, 1)
    notes = original.notes + images.save(destination, color, original)
    with Image.open(destination) as result:
        result.load()
        return result, notes


def noise(width, height, channels=3):
    return np.random.default_rng(4).integers(0, 256, (height, width, channels), np.uint8)


def png_header(width, height, bits=8, color=2):
    """PNG com cabeçalho válido e quase nenhum dado."""

    def chunk(kind, data):
        check = struct.pack(">I", zlib.crc32(kind + data))
        return struct.pack(">I", len(data)) + kind + data + check

    header = struct.pack(">IIBBBBB", width, height, bits, color, 0, 0, 0)
    body = chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(b"\0" * 99)) + chunk(b"IEND", b"")
    return b"\x89PNG\r\n\x1a\n" + body


def profile(space):
    """Perfil sRGB de verdade; para os outros espaços, só o cabeçalho muda."""
    data = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    return data if space == "RGB " else data[:16] + space.encode() + data[20:]


# -- cabeçalho ---------------------------------------------------------------
@pytest.mark.parametrize(
    "extension, kind",
    [("png", "PNG"), ("jpg", "JPEG"), ("webp", "WEBP"), ("bmp", "BMP"), ("tif", "TIFF")],
)
def test_format_comes_from_the_content(tmp_path, extension, kind):
    path = tmp_path / "imagem.dat"
    Image.fromarray(noise(7, 5)).save(path, kind)
    info = images.inspect(path)
    assert info == images.ImageInfo(7, 5, kind, False, ())
    assert images.load(path).color.shape == (5, 7, 3)


@pytest.mark.parametrize("kind", ["JPEG", "PNG", "WEBP", "TIFF"])
@pytest.mark.parametrize("orientation", [1, 3, 6, 8])
def test_photo_comes_out_upright(tmp_path, kind, orientation):
    upright = np.zeros((16, 32, 3), np.uint8)
    upright[:8, :16] = 255  # só o canto superior esquerdo é claro
    turn = {1: 0, 3: 2, 6: 1, 8: 3}[orientation]
    exif = Image.Exif()
    exif[274] = orientation
    exif.get_ifd(0x8825)[1] = "S"  # GPS
    source = tmp_path / "foto"
    Image.fromarray(np.rot90(upright, turn)).save(source, kind, exif=exif)

    info = images.inspect(source)
    assert (info.width, info.height) == (32, 16)
    result, notes = enlarged(source, tmp_path / "saida.png")
    assert result.size == (128, 64)
    assert np.abs(np.asarray(result).astype(int) - upright.repeat(4, 0).repeat(4, 1)).max() < 12
    # O Pillow não grava o GPS em TIFF: o aviso dele tem teste próprio.
    assert notes == info.notes == (() if kind == "TIFF" else (images.NOTE_METADATA,))
    assert not result.getexif() and "exif" not in result.info


@pytest.mark.parametrize("extension", ["png", "jpg", "webp"])
def test_metadata_never_reaches_the_result(tmp_path, extension):
    exif = Image.Exif()
    exif[271] = "MARCA-SECRETA"
    source, destination = tmp_path / "foto.jpg", tmp_path / f"saida.{extension}"
    Image.fromarray(noise(9, 9)).save(
        source, exif=exif, xmp=b"<x>MARCA-SECRETA</x>", comment=b"MARCA-SECRETA"
    )
    assert source.read_bytes().count(b"MARCA-SECRETA") == 3
    enlarged(source, destination)
    assert b"SECRETA" not in destination.read_bytes()


def test_tiff_metadata_is_noticed(tmp_path):
    source = tmp_path / "a.tif"
    Image.fromarray(noise(5, 5)).save(source, tiffinfo={700: b"<x/>"})
    assert images.inspect(source).notes == (images.NOTE_METADATA,)


def test_png_metadata_after_the_pixels(tmp_path):
    exif = Image.Exif()
    exif[271] = "x"
    data = io.BytesIO()
    Image.fromarray(noise(5, 5)).save(data, "PNG", exif=exif)
    raw = data.getvalue()
    start = raw.index(b"eXIf") - 4
    size = 12 + struct.unpack(">I", raw[start : start + 4])[0]
    end = raw.index(b"IEND") - 4
    source = tmp_path / "a.png"
    source.write_bytes(
        raw[:start] + raw[start + size : end] + raw[start : start + size] + raw[end:]
    )
    assert images.load(source).notes == (images.NOTE_METADATA,)


# -- cor ---------------------------------------------------------------------
@pytest.mark.parametrize("extension", ["png", "jpg", "webp"])
def test_color_profile_is_kept(tmp_path, extension):
    source, colors = tmp_path / "a.png", profile("RGB ")  # um só: leva a hora da criação
    Image.fromarray(noise(6, 6)).save(source, icc_profile=colors)
    result, notes = enlarged(source, tmp_path / f"b.{extension}")
    assert result.info["icc_profile"] == colors
    assert notes == ()


def test_profile_of_another_space_is_dropped(tmp_path):
    source = tmp_path / "a.png"
    Image.fromarray(noise(6, 6)).save(source, icc_profile=profile("GRAY"))
    result, notes = enlarged(source, tmp_path / "b.png")
    assert "icc_profile" not in result.info
    assert notes == (images.NOTE_PROFILE,)


def test_gray_stays_gray(tmp_path):
    source = tmp_path / "a.png"
    Image.fromarray(noise(6, 6)[:, :, 0]).save(source, icc_profile=profile("GRAY"))
    result, notes = enlarged(source, tmp_path / "b.png")
    assert result.mode == "L" and result.info["icc_profile"] == profile("GRAY")
    assert notes == ()
    # O WebP só guarda RGB. Este perfil é falso: não dá para converter, e o aviso conta.
    result, notes = enlarged(source, tmp_path / "b.webp")
    assert "icc_profile" not in result.info
    assert notes == (images.NOTE_PROFILE,)


def test_gray_with_transparency(tmp_path):
    source = tmp_path / "a.png"
    Image.fromarray(noise(6, 6, 2), "LA").save(source)
    result, _ = enlarged(source, tmp_path / "b.png")
    assert result.mode == "LA" and result.size == (24, 24)


def test_16_bit_gray_is_scaled_not_cut(tmp_path):
    values = np.array([[0, 257, 32_896, 65_535]], np.uint16)
    for name in ("a.png", "a.tif"):
        Image.fromarray(values).save(tmp_path / name)
        assert images.NOTE_16_BITS in images.inspect(tmp_path / name).notes
        original = images.load(tmp_path / name)
        assert original.color[0, :, 0].tolist() == [0, 1, 128, 255] and original.gray


def test_16_bit_color_is_noticed(tmp_path):
    row = b"\0" + struct.pack(">6H", 0xFFFF, 0x8080, 0, 0, 0x8080, 0xFFFF)
    header = struct.pack(">IIBBBBB", 2, 1, 16, 2, 0, 0, 0)
    data = b"\x89PNG\r\n\x1a\n"
    for kind, body in ((b"IHDR", header), (b"IDAT", zlib.compress(row)), (b"IEND", b"")):
        check = struct.pack(">I", zlib.crc32(kind + body))
        data += struct.pack(">I", len(body)) + kind + body + check
    source = tmp_path / "a.png"
    source.write_bytes(data)
    assert images.inspect(source).notes == (images.NOTE_16_BITS,)
    assert images.load(source).color.tolist() == [[[255, 128, 0], [0, 128, 255]]]


def test_cmyk_becomes_rgb(tmp_path):
    source = tmp_path / "a.tif"
    Image.new("CMYK", (4, 4), (0, 255, 255, 0)).save(source)
    assert images.inspect(source).notes == (images.NOTE_CMYK,)
    original = images.load(source)
    assert original.color[0, 0].tolist() == [255, 0, 0] and original.profile is None


def test_float_image_is_refused(tmp_path):
    source = tmp_path / "a.tif"
    Image.new("F", (4, 4), 0.5).save(source)
    with pytest.raises(UpscaleError, match="modo de cor"):
        images.inspect(source)


# -- transparência -----------------------------------------------------------
def test_hidden_color_does_not_leak(tmp_path):
    pixels = np.zeros((24, 24, 4), np.uint8)
    pixels[:, :, 1] = 255  # verde escondido em volta
    pixels[8:16, 8:16] = (200, 0, 0, 255)
    source = tmp_path / "a.png"
    Image.fromarray(pixels).save(source)
    assert images.inspect(source).alpha
    original = images.load(source)
    assert (original.color == (200, 0, 0)).all()  # é o que a rede recebe
    result, _ = enlarged(source, tmp_path / "b.png")
    out = np.asarray(result)
    assert out.shape == (96, 96, 4)
    assert out[48, 48, 3] > 250 and out[4, 4, 3] == 0
    assert (out[:, :, 1] == 0).all()


@pytest.mark.parametrize("extension", ["png", "webp"])
def test_palette_transparency(tmp_path, extension):
    image = Image.new("P", (8, 8), 0)
    image.putpalette([0, 255, 0, 200, 10, 10])
    image.paste(1, (0, 0, 4, 8))
    source = tmp_path / "a.png"
    image.save(source, transparency=0)
    result, _ = enlarged(source, tmp_path / f"b.{extension}")
    alpha = np.asarray(result.convert("RGBA"))[:, :, 3]
    assert (alpha[:, :12] > 200).all() and (alpha[:, 20:] < 55).all()


def test_fully_transparent_image(tmp_path):
    source = tmp_path / "a.png"
    Image.fromarray(np.full((5, 5, 4), (9, 9, 9, 0), np.uint8)).save(source)
    original = images.load(source)
    assert not original.color.any() and not original.alpha.any()


# -- limites e arquivos hostis -----------------------------------------------
@pytest.mark.parametrize("side", [5_001, 9_000, 60_000])
def test_huge_image_is_refused_by_the_header(tmp_path, side):
    source = tmp_path / "a.png"
    source.write_bytes(png_header(side, side))
    with pytest.raises(UpscaleError, match="grande demais"):
        images.inspect(source)


def test_truncated_image(tmp_path):
    source = tmp_path / "a.jpg"
    Image.fromarray(noise(200, 200)).save(source)
    source.write_bytes(source.read_bytes()[:9_000])
    images.inspect(source)
    with pytest.raises(UpscaleError, match="estar inteiro"):
        images.load(source)


@pytest.mark.parametrize("data", [b"", b"texto qualquer", b"\x89PNG\r\n\x1a\n", b"II*\0\xff\xff"])
def test_not_an_image(tmp_path, data):
    source = tmp_path / "segredo.png"
    source.write_bytes(data)
    with pytest.raises(UpscaleError, match="Não foi possível abrir") as caught:
        images.inspect(source)
    assert "segredo" not in str(caught.value)


def test_gif_and_postscript_are_not_opened(tmp_path):
    source = tmp_path / "a.png"
    Image.new("P", (4, 4)).save(source, "GIF")
    with pytest.raises(UpscaleError):
        images.inspect(source)
    source.write_bytes(b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 10 10\n")
    with pytest.raises(UpscaleError):
        images.inspect(source)


def test_missing_file(tmp_path):
    with pytest.raises(UpscaleError, match="Não foi possível ler") as caught:
        images.inspect(tmp_path / "segredo.png")
    assert "segredo" not in str(caught.value)


@pytest.mark.parametrize("kind, text", [("PNG", "animação"), ("WEBP", "animação"), ("TIFF", "pág")])
def test_more_than_one_image(tmp_path, kind, text):
    source = tmp_path / "a"
    frames = [Image.fromarray(noise(8, 8)), Image.fromarray(255 - noise(8, 8))]
    frames[0].save(source, kind, save_all=True, append_images=frames[1:])
    with pytest.raises(UpscaleError, match=text):
        images.inspect(source)


@pytest.mark.parametrize(
    "name, size, alpha, text",
    [
        ("a.jpg", (8, 8), True, "transparência"),
        ("a.webp", (16_384, 8), False, "16.383"),
        ("a.jpeg", (8, 65_504), False, "65.500"),
        ("a.gif", (8, 8), False, "terminar em"),
        ("a", (8, 8), False, "terminar em"),
    ],
)
def test_output_that_does_not_fit(name, size, alpha, text):
    with pytest.raises(UpscaleError, match=text):
        images.check_output(name, *size, alpha=alpha)


def test_output_that_fits():
    assert images.check_output("a.WEBP", 16_383, 8, alpha=True) == "WebP"
    assert images.check_output("a.png", 90_000, 8, alpha=True) == "PNG"


# -- HDR de celular ----------------------------------------------------------
def _segment(marker, content):
    return bytes([0xFF, marker]) + struct.pack(">H", len(content) + 2) + content


def _with_segment(data, content):
    return data[:2] + _segment(0xE1, b"http://ns.adobe.com/xap/1.0/\0" + content) + data[2:]


@pytest.mark.parametrize(
    "mark, where",
    [(b' hdrgm:Version="1.0"', "principal"), (b"photo:2020:aux:hdrgainmap", "mapa"), (b"", "")],
)
def test_phone_hdr_is_noted(tmp_path, mark, where):
    path = tmp_path / "foto.jpg"
    picture, gain = (Image.new("RGB", (64, 48), color) for color in ("red", "gray"))
    # O Pillow grava os dois quadros; a marca entra em um deles, como no celular.
    picture.save(path, "MPO", save_all=True, append_images=[gain])
    data = path.read_bytes()
    if where == "principal":
        path.write_bytes(_with_segment(data, mark))
    elif where == "mapa":
        second = data.rindex(b"\xff\xd8\xff")
        path.write_bytes(data[:second] + _with_segment(data[second:], mark))
    before = path.read_bytes()
    assert (images.NOTE_HDR in images.inspect(path).notes) is bool(mark)
    loaded = images.load(path)
    assert (images.NOTE_HDR in loaded.notes) is bool(mark)
    assert loaded.color.shape == (48, 64, 3)
    assert abs(loaded.color[20, 20].astype(int) - (254, 0, 0)).max() < 4
    assert path.read_bytes() == before
