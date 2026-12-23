"""Testes da limpeza de imagens. Os dados pessoais são fictícios e postos na hora."""

import base64
import json
import struct
import zlib
from pathlib import Path

import pytest

from .. import logic
from ..report import CleanError

IMAGES = {
    name: base64.b64decode(data)
    for name, data in json.loads(
        Path(__file__).with_name("imagens.json").read_text("utf-8")
    ).items()
}
SECRET = "SEGREDO"  # presente em todo dado fictício
TINY = b"\xff\xd8\xff\xdb SEGREDO miniatura \xff\xd9"
VIDEO = b"\0\0\0\x18ftypmp42" + b"SEGREDO -23.5505/"
XMP = b"<x:xmpmeta><dc:creator>SEGREDO Fulana</dc:creator></x:xmpmeta>"


def tiff(orientation=None, order="<"):
    """EXIF com câmera, autor, data, GPS e miniatura."""

    def text(tag, value):
        raw = value.encode() + b"\0"
        return tag, 2, len(raw), raw

    def short(tag, value):
        return tag, 3, 1, struct.pack(order + "H", value)

    def long(tag, value):
        return tag, 4, 1, struct.pack(order + "I", value)

    def ifd(entries, start, following=0):
        heap = start + 6 + 12 * len(entries)
        table, extra = struct.pack(order + "H", len(entries)), b""
        for tag, kind, count, raw in sorted(entries):
            if len(raw) > 4:
                table += struct.pack(order + "HHII", tag, kind, count, heap + len(extra))
                extra += raw
            else:
                table += struct.pack(order + "HHI", tag, kind, count) + raw.ljust(4, b"\0")
        return table + struct.pack(order + "I", following) + extra

    degrees = struct.pack(order + "6I", 23, 1, 33, 1, 5, 1)
    main = [
        text(0x010F, "SEGREDO Camera"),
        text(0x013B, "SEGREDO Fulana"),
        text(0x0132, "2024:01:31 12:00:00"),
        *([short(0x0112, orientation)] if orientation else []),
    ]
    exif = [text(0x9003, "2024:01:31 12:00:00"), text(0xA431, "SEGREDO-123")]
    gps = [text(1, "S"), (2, 5, 3, degrees), text(3, "W"), (4, 5, 3, degrees)]
    at_exif = 8 + len(ifd([*main, long(0x8769, 0), long(0x8825, 0)], 8))
    at_gps = at_exif + len(ifd(exif, at_exif))
    at_thumb = at_gps + len(ifd(gps, at_gps))
    at_tiny = at_thumb + len(ifd([long(0x201, 0), long(0x202, 0)], at_thumb))
    return b"".join(
        [
            {"<": b"II*\0", ">": b"MM\0*"}[order] + struct.pack(order + "I", 8),
            ifd([*main, long(0x8769, at_exif), long(0x8825, at_gps)], 8, at_thumb),
            ifd(exif, at_exif),
            ifd(gps, at_gps),
            ifd([long(0x201, at_tiny), long(0x202, len(TINY))], at_thumb),
            TINY,
        ]
    )


def clean(tmp_path, data, suffix):
    """Limpa ``data`` e devolve os bytes da cópia e o relatório, conferindo o original."""
    source, partial = tmp_path / f"foto{suffix}", tmp_path / f"copia{suffix}"
    source.write_bytes(data)
    partial.unlink(missing_ok=True)
    try:
        report = logic.clean(source, partial)
    except CleanError:
        assert not partial.exists()
        raise
    finally:
        assert source.read_bytes() == data
    return partial.read_bytes(), report


def names(findings):
    return {finding.name for finding in findings}


# -- JPEG --------------------------------------------------------------------
def segment(marker, payload):
    return b"\xff" + bytes([marker]) + struct.pack(">H", len(payload) + 2) + payload


def dirty_jpeg(base, exif=None):
    """Põe dados pessoais em todos os lugares do JPEG que os aceitam."""
    extras = [
        segment(0xE1, b"Exif\0\0" + (exif or tiff())),
        segment(0xE1, b"http://ns.adobe.com/xap/1.0/\0" + XMP),
        segment(0xE1, b"http://ns.adobe.com/xmp/extension/\0" + b"0" * 40 + XMP),
        segment(0xED, b"Photoshop 3.0\x008BIM\x04\x04\0\0\0\0\0\x0f\x1c\x02\x50\0\x07SEGREDO"),
        segment(0xE0, b"JFXX\0\x10" + TINY),
        segment(0xE2, b"MPF\0SEGREDO"),
        segment(0xE7, b"fabricante SEGREDO"),
        segment(0xFE, b"SEGREDO comentario"),
    ]
    size = 2 + 2 + int.from_bytes(base[4:6], "big") if base[3] in (0xE0, 0xEE) else 2
    first_scan = base.index(b"\xff\xda")
    between = b"\xff\xff" + segment(0xFE, b"SEGREDO antes da varredura")
    head = base[:size] + b"".join(extras) + base[size:first_scan] + between
    return head + base[first_scan:] + TINY + VIDEO


@pytest.mark.parametrize("name", ["jpeg_simples", "jpeg_progressivo", "jpeg_cmyk"])
def test_jpeg_loses_everything_but_the_picture(tmp_path, name):
    base = IMAGES[name]
    assert clean(tmp_path, base, ".jpg")[0] == base  # nada a tirar: idêntico byte a byte
    dirty = dirty_jpeg(base)
    assert dirty.count(SECRET.encode()) >= 14
    result, report = clean(tmp_path, dirty, ".jpg")
    assert result == base
    assert report.kind == "jpeg"
    assert names(report.removed) >= {
        "XMP",
        "XMP (continuação)",
        "IPTC e dados do Photoshop",
        "Miniatura (JFXX)",
        "Índice de imagens extras (MPF)",
        "Bloco APP7",
        "Comentário",
        "Vídeo depois do fim da imagem",
    }
    assert any("vídeo" in text for text in report.warnings)
    assert any("não muda" in text for text in report.warnings)


def test_jpeg_samples_cover_the_hard_cases():
    assert b"\xff\xdd" in IMAGES["jpeg_progressivo"]  # marcadores de reinício
    assert IMAGES["jpeg_progressivo"].count(b"\xff\xda") > 1
    assert b"ICC_PROFILE\0" in IMAGES["jpeg_simples"]
    assert b"\xff\xee\x00\x0eAdobe" in IMAGES["jpeg_cmyk"]


def test_jpeg_thumbnail_inside_jfif_is_zeroed(tmp_path):
    base = IMAGES["jpeg_simples"]
    thumb = segment(0xE0, base[6:18] + b"\x01\x02" + b"SEGRED")
    result, report = clean(tmp_path, base[:2] + thumb + base[20:], ".jpg")
    assert result == base
    assert "Miniatura (JFIF)" in names(report.removed)


def test_jpeg_false_color_profile_does_not_carry_text(tmp_path):
    base = IMAGES["jpeg_progressivo"]
    fake = segment(0xE2, b"ICC_PROFILE\0\x01\x01" + b"SEGREDO " * 40)
    result, report = clean(tmp_path, base[:20] + fake + base[20:], ".jpg")
    assert result == base
    assert "Perfil de cor inválido" in names(report.removed)
    assert any("cores podem mudar" in text for text in report.warnings)


def test_jpeg_gain_map_and_second_image_are_announced(tmp_path):
    base = IMAGES["jpeg_simples"]
    hdr = segment(0xE1, b"http://ns.adobe.com/xap/1.0/\0<a hdrgm:Version='1.0'/>")
    result, report = clean(tmp_path, base[:20] + hdr + base[20:] + base, ".jpg")
    assert result == base
    assert any("HDR" in text for text in report.warnings)
    assert any("segunda imagem" in text for text in report.warnings)


@pytest.mark.parametrize("name", ["jpeg_simples", "jpeg_progressivo"])
def test_cut_jpeg_is_refused_at_any_point(tmp_path, name):
    base = IMAGES[name]
    for size in range(1, len(base), 61):
        with pytest.raises(CleanError):
            clean(tmp_path, base[:size], ".jpg")


def test_jpeg_with_false_sizes_is_refused(tmp_path):
    base = IMAGES["jpeg_simples"]
    table = base.index(b"\xff\xdb")
    longer = segment(0xDB, base[table + 4 : table + 69] + b"SEGREDO")
    for bad in (
        base[:20] + b"\xff\xfe\xff\xff" + base[20:],  # maior que o arquivo
        base[:20] + b"\xff\xfe\x00\x01" + base[20:],  # menor que o próprio campo
        base[:20] + b"lixo" + base[20:],
        base[:table] + longer + base[table + 69 :],  # tabela com sobra escondida
        b"\xff\xd8\xff\xd9" + base,
    ):
        with pytest.raises(CleanError, match="cortado ou corrompido"):
            clean(tmp_path, bad, ".jpg")


def test_jpeg_with_too_many_blocks_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(logic.images, "MAX_BLOCKS", 50)
    base = IMAGES["jpeg_simples"]
    with pytest.raises(CleanError, match="blocos demais"):
        clean(tmp_path, base[:20] + segment(0xFE, b"a") * 60 + base[20:], ".jpg")


def test_report_has_a_ceiling(tmp_path):
    base = IMAGES["jpeg_simples"]
    many = b"".join(segment(0xFE, str(number).encode()) for number in range(500))
    _, report = clean(tmp_path, base[:20] + many + base[20:], ".jpg")
    assert len(report.removed) == logic.images.MAX_FINDINGS + 1
    assert report.removed[-1].detail == "mais 300"


def oriented(value):
    """O único EXIF que a cópia pode ter."""
    return b"MM\0*\0\0\0\x08\0\x01\x01\x12\0\x03\0\0\0\x01\0" + bytes([value]) + b"\0" * 6


@pytest.mark.parametrize("order", ["<", ">"])
@pytest.mark.parametrize("value", [None, 0, 1, 2, 6, 8, 9])
def test_jpeg_keeps_only_the_orientation(tmp_path, order, value):
    for name in ("jpeg_simples", "jpeg_cmyk"):
        base = IMAGES[name]
        result, report = clean(tmp_path, dirty_jpeg(base, tiff(value, order)), ".jpg")
        turned = value in (2, 6, 8)
        start = 20 if name == "jpeg_simples" else 2  # depois do JFIF, se houver
        extra = segment(0xE1, b"Exif\0\0" + oriented(value)) if turned else b""
        assert result == base[:start] + extra + base[start:]
        assert any("posição" in text for text in report.warnings) == turned


@pytest.mark.parametrize(
    "exif", [b"SEGREDO", b"II*\0\xff\xff\xff\xff", b"II*\0\x08\0\0\0\xff\xff", b""]
)
def test_unreadable_exif_leaves_with_a_warning(tmp_path, exif):
    base = IMAGES["jpeg_simples"]
    dirty = base[:20] + segment(0xE1, b"Exif\0\0" + exif) + base[20:]
    result, report = clean(tmp_path, dirty, ".jpg")
    assert result == base
    assert any("ilegível" in text for text in report.warnings)


def test_exif_content_is_listed(tmp_path):
    _, report = clean(tmp_path, dirty_jpeg(IMAGES["jpeg_simples"], tiff(6, ">")), ".jpg")
    found = {(item.name, item.detail) for item in report.removed}
    assert found >= {
        ("Localização (GPS)", ""),
        ("Miniatura", ""),
        ("Marca da câmera", "SEGREDO Camera"),
        ("Autor", "SEGREDO Fulana"),
        ("Data da foto", "2024:01:31 12:00:00"),
        ("Número de série da câmera", "SEGREDO-123"),
    }


def test_exif_that_points_to_itself_ends(tmp_path):
    loop = b"II*\0\x08\0\0\0\x02\0" + struct.pack("<HHII", 0x8769, 4, 1, 8) * 2 + b"\x08\0\0\0"
    base = IMAGES["jpeg_simples"]
    dirty = base[:20] + segment(0xE1, b"Exif\0\0" + loop) + base[20:]
    assert clean(tmp_path, dirty, ".jpg")[0] == base


def test_exif_cut_after_the_orientation_still_counts(tmp_path):
    cut = oriented(6)[:-4]  # sem o ponteiro final, como gravam alguns programas
    base = IMAGES["jpeg_simples"]
    dirty = base[:20] + segment(0xE1, b"Exif\0\0" + cut) + base[20:]
    assert oriented(6) in clean(tmp_path, dirty, ".jpg")[0]


# -- PNG ---------------------------------------------------------------------
def chunk(kind, payload=b"", crc=None):
    crc = zlib.crc32(kind + payload) if crc is None else crc
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", crc)


def dirty_png(base, exif=None):
    head = [
        chunk(b"tEXt", b"Author\0SEGREDO Fulana"),
        chunk(b"zTXt", b"Comment\0\0" + zlib.compress(b"SEGREDO comprimido")),
        chunk(b"iTXt", b"XML:com.adobe.xmp\0\0\0\0\0" + XMP),
        chunk(b"tIME", b"\x07\xe8\x01\x1f\x0c\0\0"),
        chunk(b"prVt", b"SEGREDO privado"),
    ]
    # O eXIf pode vir depois dos dados da imagem.
    tail = [chunk(b"eXIf", exif or tiff()), chunk(b"tEXt", b"Software\0SEGREDO")]
    end = base.index(b"IEND") - 4
    return base[:33] + b"".join(head) + base[33:end] + b"".join(tail) + base[end:] + VIDEO


PNGS = ["png_transparente", "png_paleta", "png_animado"]


@pytest.mark.parametrize("name", PNGS)
def test_png_loses_everything_but_the_picture(tmp_path, name):
    base = IMAGES[name]
    assert clean(tmp_path, base, ".png")[0] == base
    result, report = clean(tmp_path, dirty_png(base), ".png")
    assert result == base
    assert report.kind == "png"
    assert names(report.removed) >= {
        "Texto",
        "XMP",
        "EXIF",
        "Localização (GPS)",
        "Miniatura",
        "Data de alteração",
        "Bloco prVt",
        "Vídeo depois do fim da imagem",
    }
    assert "Author: SEGREDO Fulana" in {item.detail for item in report.removed}


def test_png_samples_cover_color_transparency_and_animation():
    assert b"iCCP" in IMAGES["png_transparente"] and b"pHYs" in IMAGES["png_transparente"]
    assert b"tRNS" in IMAGES["png_paleta"]
    assert all(kind in IMAGES["png_animado"] for kind in (b"acTL", b"fcTL", b"fdAT"))


@pytest.mark.parametrize("value", [1, 3, 6])
def test_png_keeps_only_the_orientation(tmp_path, value):
    base = IMAGES["png_transparente"]
    result, report = clean(tmp_path, dirty_png(base, tiff(value)), ".png")
    first = base.index(b"IDAT") - 4
    extra = chunk(b"eXIf", oriented(value)) if value > 1 else b""
    assert result == base[:first] + extra + base[first:]
    assert any("posição" in text for text in report.warnings) == (value > 1)


@pytest.mark.parametrize(
    "payload",
    [
        b"SEGREDO\0\0" + zlib.compress(b"SEGREDO " * 40),
        b"SEGREDO\0\0SEGREDO",
        b"SEGREDO\0\0" + zlib.compress(bytes(20_000_000)),  # descompressão com teto
    ],
)
def test_png_false_color_profile_is_removed(tmp_path, payload):
    base = IMAGES["png_paleta"]
    dirty = base[:33] + chunk(b"iCCP", payload) + base[33:]
    result, report = clean(tmp_path, dirty, ".png")
    assert result == base
    assert any("cores podem mudar" in text for text in report.warnings)


def test_broken_png_is_refused(tmp_path):
    base = IMAGES["png_paleta"]
    end = base.index(b"IEND") - 4
    for bad in (
        base[:10],
        base[:-1],
        base[:end],
        base[:33] + b"\xff\xff\xff\xfftEXt" + base[33:],
        base[:33] + chunk(b"tEXt", b"a\0b", crc=1) + base[33:],
        base[:33] + base[end:],  # sem dados de imagem
        base[:8] + base[33:],  # sem cabeçalho
        base[:end] + chunk(b"IEND", b"SEGREDO"),
    ):
        with pytest.raises(CleanError, match="cortado ou corrompido"):
            clean(tmp_path, bad, ".png")
    with pytest.raises(CleanError, match="recurso desconhecido"):
        clean(tmp_path, base[:33] + chunk(b"CgBI", b"abcd") + base[33:], ".png")


def test_png_with_too_many_blocks_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(logic.images, "MAX_BLOCKS", 50)
    base = IMAGES["png_paleta"]
    with pytest.raises(CleanError, match="blocos demais"):
        clean(tmp_path, base[:33] + chunk(b"tEXt", b"a\0b") * 60 + base[33:], ".png")
