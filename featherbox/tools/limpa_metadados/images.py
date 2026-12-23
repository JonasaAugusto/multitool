"""Limpeza de imagens por blocos, sem recodificar: os dados da imagem são copiados como estão.

Vale a lista do que fica. Um bloco que não está nela sai, mesmo desconhecido.
"""

from __future__ import annotations

import contextlib
import os
import re
import struct
import zlib
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from .report import CleanError, Finding, Report

MAX_BYTES = 500 * 1024 * 1024
MAX_BLOCKS = 100_000
MAX_FINDINGS = 200
MAX_FIELDS = 1000  # por EXIF; blocos que apontam uns para os outros não têm fim

VISIBLE = (
    "O que aparece na foto não muda: rostos, placas, textos e lugares visíveis continuam nela."
)
COLOR_KEPT = "O perfil de cor foi mantido, para as cores não mudarem."
COLOR_LOST = "O perfil de cor estava inválido e foi removido; as cores podem mudar um pouco."
MOTION = "Havia um vídeo junto da foto (foto em movimento); ele foi removido."
SECOND_IMAGE = "Havia uma segunda imagem dentro do arquivo; ela foi removida."
TURNED = "A posição da foto foi mantida: sem esse campo, ela apareceria virada em alguns programas."
UNREADABLE_EXIF = "O EXIF estava ilegível e foi removido; se a foto aparecer virada, gire-a."
HDR = "O mapa de brilho HDR foi removido; em telas HDR a foto pode parecer menos brilhante."

_CUT = "O arquivo está cortado ou corrompido. Nada foi salvo."
_TOO_MANY = "A imagem tem blocos demais. Nada foi salvo."
Check = Callable[[], None]
Piece = bytes | memoryview


@dataclass
class _Draft:
    """O que vai para a cópia e o que ficou de fora dela."""

    pieces: list[Piece] = field(default_factory=list)
    removed: list[Finding] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    orientation: int = 1

    def drop(self, name: str, detail: str = "") -> None:
        self.removed.append(Finding(name, detail))


def detect(head: bytes) -> str | None:
    """Tipo da imagem pelos primeiros 12 bytes: ``jpeg``, ``png``, ``webp`` ou ``None``."""
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head.startswith(_PNG_SIGNATURE):
        return "png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    return None


def clean_image(source: Path, partial: Path, check: Check = lambda: None) -> Report:
    """Grava em ``partial``, que não pode existir, a cópia limpa de ``source``."""
    with source.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    kind, draft = _clean(data, check)
    with partial.open("xb") as stream:
        for piece in draft.pieces:
            stream.write(piece)
        stream.flush()
        os.fsync(stream.fileno())
    return _report(kind, draft)


def _clean(data: bytes, check: Check) -> tuple[str, _Draft]:
    if len(data) > MAX_BYTES:
        raise CleanError("A imagem passa do limite de 500 MB. Nada foi salvo.")
    kind = detect(data[:12])
    if kind is None:
        raise CleanError("O conteúdo não é uma imagem JPEG, PNG ou WebP. Nada foi salvo.")
    return kind, _CLEANERS[kind](data, check)


def _report(kind: str, draft: _Draft) -> Report:
    warnings = dict.fromkeys([*draft.warnings, VISIBLE])
    return Report(kind, _tidy(draft.removed), (), tuple(warnings))


def _tidy(findings: Iterable[Finding]) -> tuple[Finding, ...]:
    """Sem repetição e com um teto, para um arquivo hostil não gerar uma lista sem fim."""
    unique = list(dict.fromkeys(findings))
    if len(unique) > MAX_FINDINGS:
        extra = len(unique) - MAX_FINDINGS
        unique[MAX_FINDINGS:] = [Finding("Outros itens", f"mais {extra}")]
    return tuple(unique)


def _size(count: int) -> str:
    return f"{count} byte" if count == 1 else f"{count} bytes"


def _drop_tail(draft: _Draft, data: bytes, start: int) -> None:
    """Relata o que vinha depois do fim da imagem, que nunca é copiado."""
    size = len(data) - start
    if size <= 0:
        return
    name = "Dados depois do fim da imagem"
    if data.find(b"ftyp", start) >= 0:
        name = "Vídeo depois do fim da imagem"
        draft.warnings.append(MOTION)
    elif data.find(b"\xff\xd8\xff", start) >= 0:
        name = "Outra imagem depois do fim da principal"
        draft.warnings.append(SECOND_IMAGE)
    elif data.count(0, start) == size:
        name = "Bytes vazios depois do fim da imagem"
    draft.drop(name, _size(size))


def _drop_xmp(draft: _Draft, payload: bytes, name: str = "XMP") -> None:
    draft.drop(name, _size(len(payload)))
    if b"hdrgm:" in payload or b"HDRGainMap" in payload:
        draft.warnings.append(HDR)


def _drop_exif(draft: _Draft, payload: bytes) -> None:
    """Tira o EXIF, conta o que havia nele e guarda só a orientação, a do primeiro que a tiver."""
    draft.drop("EXIF", _size(len(payload)))
    exif = _read_exif(payload)
    if exif is None:
        draft.warnings.append(UNREADABLE_EXIF)
        return
    draft.removed.extend(exif.found)
    if draft.orientation == 1:
        draft.orientation = exif.orientation


# -- EXIF --------------------------------------------------------------------
_ORIENTATION, _EXIF_IFD, _GPS_IFD, _THUMBNAIL = 0x0112, 0x8769, 0x8825, 0x0201
_EXIF_NAMES = {
    0x010E: "Descrição",
    0x010F: "Marca da câmera",
    0x0110: "Modelo da câmera",
    0x0131: "Programa",
    0x0132: "Data",
    0x013B: "Autor",
    0x8298: "Direitos autorais",
    0x9003: "Data da foto",
    0x927C: "Dados do fabricante",
    0x9286: "Comentário no EXIF",
    0x9C9B: "Título",
    0x9C9C: "Comentário no EXIF",
    0x9C9D: "Autor",
    0x9C9E: "Palavras-chave",
    0x9C9F: "Assunto",
    0xA430: "Dono da câmera",
    0xA431: "Número de série da câmera",
    0xA435: "Número de série da lente",
}


@dataclass
class _Exif:
    orientation: int = 1
    found: list[Finding] = field(default_factory=list)
    fields: int = 0


def _read_exif(tiff: bytes) -> _Exif | None:
    """O que interessa ao relatório; ``None`` se o bloco principal for ilegível."""
    order = {b"II*\0": "<", b"MM\0*": ">"}.get(tiff[:4])
    if order is None:
        return None
    exif = _Exif()
    try:
        (start,) = struct.unpack_from(order + "I", tiff, 4)
        following = _read_ifd(tiff, order, start, exif)
    except struct.error:  # cortado no meio: vale o que já foi lido
        return exif if exif.found or exif.orientation > 1 else None
    with contextlib.suppress(struct.error):  # o segundo bloco descreve a miniatura
        if following:
            _read_ifd(tiff, order, following, exif, nested=True)
    return exif


def _read_ifd(tiff: bytes, order: str, start: int, exif: _Exif, *, nested: bool = False) -> int:
    """Lê um bloco de campos e devolve a posição do seguinte. Só desce um nível."""
    (count,) = struct.unpack_from(order + "H", tiff, start)
    for number in range(count):
        exif.fields += 1
        if exif.fields > MAX_FIELDS:
            raise struct.error("campos demais")
        entry = start + 2 + 12 * number
        tag, kind, amount, value = struct.unpack_from(order + "HHII", tiff, entry)
        if tag == _ORIENTATION and not nested:
            if kind == 3:
                (value,) = struct.unpack_from(order + "H", tiff, entry + 8)
            exif.orientation = value if 1 <= value <= 8 else 1
        elif tag == _GPS_IFD:
            exif.found.append(Finding("Localização (GPS)"))
        elif tag == _THUMBNAIL:
            exif.found.append(Finding("Miniatura"))
        elif tag in _EXIF_NAMES:
            place = entry + 8 if amount <= 4 else value
            raw = tiff[place : place + min(amount, 400)] if kind in (1, 2) else b""
            encoding = "utf-16-le" if 0x9C9B <= tag <= 0x9C9F else "utf-8"
            exif.found.append(Finding(_EXIF_NAMES[tag], raw.decode(encoding, "replace")))
        elif tag == _EXIF_IFD and not nested:
            with contextlib.suppress(struct.error):
                _read_ifd(tiff, order, value, exif, nested=True)
    (following,) = struct.unpack_from(order + "I", tiff, start + 2 + 12 * count)
    return following


def _minimal_exif(orientation: int) -> bytes:
    """EXIF de 26 bytes com um campo só."""
    return b"MM\0*" + struct.pack(">IHHHIHHI", 8, 1, _ORIENTATION, 3, 1, orientation, 0, 0)


# -- perfil de cor -----------------------------------------------------------
def _valid_profile(profile: bytes) -> bool:
    """Se é mesmo um perfil ICC, sem nada escondido depois do tamanho que ele declara."""
    if len(profile) < 132 or profile[36:40] != b"acsp":
        return False
    declared = int.from_bytes(profile[:4], "big")
    return 132 <= declared <= len(profile) and not profile[declared:].strip(b"\0")


# -- JPEG --------------------------------------------------------------------
_SOI, _EOI, _SOS, _APP0, _APP2, _APP14 = 0xD8, 0xD9, 0xDA, 0xE0, 0xE2, 0xEE
_ICC = b"ICC_PROFILE\0"
_FRAMES = {*range(0xC0, 0xD0)} - {0xC4, 0xC8, 0xCC}
_TABLES = {0xC4, 0xCC, 0xDB, 0xDC, 0xDD, 0xDE, 0xDF}  # DHT, DAC, DQT, DNL, DRI, DHP e EXP
_FILL = re.compile(rb"\xff+")
# Dentro da varredura, FF 00 é o byte FF, FF D0-D7 são reinícios e FF FF é preenchimento.
_SCAN_END = re.compile(rb"\xff[\x01-\xcf\xd8-\xfe]")
_APP_NAMES = (
    (b"http://ns.adobe.com/xap/1.0/\0", "XMP"),
    (b"http://ns.adobe.com/xmp/extension/\0", "XMP (continuação)"),
    (b"Photoshop 3.0\0", "IPTC e dados do Photoshop"),
    (b"MPF\0", "Índice de imagens extras (MPF)"),
    (b"JFXX\0", "Miniatura (JFXX)"),
    (b"urn:iso:std:iso:ts:21496", "Mapa de brilho HDR"),
)


def _jpeg_segments(data: bytes, check: Check) -> Iterator[tuple[int, int, int]]:
    """(marcador, início, fim) de cada segmento até o EOI. O do SOS inclui a varredura."""
    position, frame, scan = 2, False, False
    for count in range(MAX_BLOCKS + 1):
        if count % 1000 == 0:
            check()
        fill = _FILL.match(data, position)
        if fill is None or fill.end() >= len(data):
            raise CleanError(_CUT)
        start, marker = fill.end() - 1, data[fill.end()]
        if marker == _EOI:
            if not scan:
                raise CleanError(_CUT)
            yield marker, start, start + 2
            return
        length = int.from_bytes(data[start + 2 : start + 4], "big")
        end = start + 2 + length
        if marker < 0xC0 or 0xD0 <= marker <= _SOI or length < 2 or end > len(data):
            raise CleanError(_CUT)
        if marker == _SOS:
            check()
            found = _SCAN_END.search(data, end)
            if not frame or found is None:
                raise CleanError(_CUT)
            end, scan = found.start(), True
        frame = frame or marker in _FRAMES
        yield marker, start, end
        position = end
    raise CleanError(_TOO_MANY)


def _clean_jpeg(data: bytes, check: Check) -> _Draft:
    draft, view = _Draft(), memoryview(data)
    segments = list(_jpeg_segments(data, check))
    keep_profile = _valid_profile(_jpeg_profile(data, segments))
    draft.pieces.append(b"\xff\xd8")
    jfif, exif_position = False, 1
    for marker, start, end in segments:
        payload = b"" if marker == _SOS else data[start + 4 : end]
        if marker in (_SOS, _EOI) or marker in _FRAMES or marker in _TABLES:
            if marker not in (_SOS, _EOI) and not _regular(marker, payload):
                raise CleanError(_CUT)
            draft.pieces.append(view[start:end])
        elif marker == _APP0 and payload.startswith(b"JFIF\0") and len(payload) >= 14 and not jfif:
            jfif = True
            draft.pieces.append(b"\xff\xe0\x00\x10" + payload[:12] + b"\0\0")
            exif_position = len(draft.pieces)
            if len(payload) > 14 or payload[12:14] != b"\0\0":
                draft.drop("Miniatura (JFIF)", _size(len(payload) - 14))
        elif marker == _APP14 and payload.startswith(b"Adobe") and len(payload) >= 12:
            draft.pieces.append(b"\xff\xee\x00\x0e" + payload[:12])
            if len(payload) > 12:
                draft.drop("Dados extras da Adobe", _size(len(payload) - 12))
        elif marker == _APP2 and payload.startswith(_ICC) and keep_profile:
            draft.pieces.append(view[start:end])
        else:
            _drop_segment(draft, marker, payload)
    if draft.orientation > 1:
        payload = b"Exif\0\0" + _minimal_exif(draft.orientation)
        header = b"\xff\xe1" + struct.pack(">H", len(payload) + 2)
        draft.pieces.insert(exif_position, header + payload)
        draft.warnings.append(TURNED)
    if keep_profile:
        draft.warnings.append(COLOR_KEPT)
    _drop_tail(draft, data, segments[-1][2])
    return draft


def _jpeg_profile(data: bytes, segments: Iterable[tuple[int, int, int]]) -> bytes:
    """Junta as partes do perfil de cor; vazio se faltar, sobrar ou repetir alguma."""
    parts: dict[int, bytes] = {}
    totals, count = set(), 0
    for marker, start, end in segments:
        payload = data[start + 4 : end] if marker == _APP2 else b""
        if payload.startswith(_ICC) and len(payload) > 14:
            parts[payload[12]] = payload[14:]
            totals.add(payload[13])
            count += 1
    if totals != {count} or sorted(parts) != list(range(1, count + 1)):
        return b""
    return b"".join(parts[number] for number in sorted(parts))


def _regular(marker: int, payload: bytes) -> bool:
    """Se o segmento tem o tamanho exato do que declara, sem sobra que esconda dados."""
    size = len(payload)
    if marker in _FRAMES or marker == 0xDE:
        return size >= 6 and size == 6 + 3 * payload[5]
    if marker in (0xDC, 0xDD):
        return size == 2
    if marker == 0xDF:
        return size == 1
    if marker == 0xCC:
        return size % 2 == 0
    position = 0
    while position < size:
        if marker == 0xDB:
            position += 129 if payload[position] >> 4 else 65
        else:
            position += 17 + sum(payload[position + 1 : position + 17])
    return position == size


def _drop_segment(draft: _Draft, marker: int, payload: bytes) -> None:
    if marker == 0xFE:
        draft.drop("Comentário", payload.decode("utf-8", "replace"))
        return
    if payload.startswith((b"Exif\0\0", b"Exif\0\xff")):
        _drop_exif(draft, payload[6:])
        return
    if marker == _APP2 and payload.startswith(_ICC):
        draft.drop("Perfil de cor inválido")
        draft.warnings.append(COLOR_LOST)
        return
    for prefix, name in _APP_NAMES:
        if payload.startswith(prefix):
            _drop_xmp(draft, payload, name)
            if name == "Mapa de brilho HDR":
                draft.warnings.append(HDR)
            return
    if marker == 0xEB and b"jumb" in payload[:32]:
        draft.drop("Credenciais de conteúdo (C2PA)", _size(len(payload)))
        return
    label = f"APP{marker - 0xE0}" if 0xE0 <= marker <= 0xEF else f"{marker:02X}"
    draft.drop(f"Bloco {label}", _size(len(payload)))


# -- PNG ---------------------------------------------------------------------
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_PROFILE = 16 * 1024 * 1024
# Blocos que ficam e os tamanhos que podem ter; ``None`` é livre.
_PNG_KEPT: dict[bytes, range | tuple[int, ...] | None] = {
    b"IHDR": (13,),
    b"PLTE": range(3, 769, 3),
    b"IDAT": None,
    b"IEND": (0,),
    b"acTL": (8,),
    b"fcTL": (26,),
    b"fdAT": None,
    b"tRNS": range(1, 257),
    b"gAMA": (4,),
    b"cHRM": (32,),
    b"sRGB": (1,),
    b"iCCP": None,
    b"sBIT": range(1, 5),
    b"bKGD": (1, 2, 6),
    b"pHYs": (9,),
    b"cICP": (4,),
    b"mDCV": (24,),
    b"cLLI": (8,),
}
_PNG_IMAGE = {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"acTL", b"fcTL", b"fdAT", b"tRNS"}


def _png_chunks(data: bytes, check: Check) -> Iterator[tuple[bytes, int, int]]:
    """(tipo, início, fim) de cada bloco até o IEND, com o tamanho e o CRC conferidos."""
    view, position = memoryview(data), len(_PNG_SIGNATURE)
    for count in range(MAX_BLOCKS):
        if count % 1000 == 0:
            check()
        size = int.from_bytes(data[position : position + 4], "big")
        end = position + 12 + size
        if end > len(data):
            raise CleanError(_CUT)
        crc = int.from_bytes(data[end - 4 : end], "big")
        if zlib.crc32(view[position + 4 : end - 4]) != crc:
            raise CleanError(_CUT)
        kind = data[position + 4 : position + 8]
        if (kind == b"IHDR") != (count == 0):
            raise CleanError(_CUT)
        yield kind, position, end
        if kind == b"IEND":
            return
        position = end
    raise CleanError(_TOO_MANY)


def _clean_png(data: bytes, check: Check) -> _Draft:
    draft, view = _Draft([_PNG_SIGNATURE]), memoryview(data)
    exif_position, end = 0, 0
    for kind, start, end in _png_chunks(data, check):
        sizes = _PNG_KEPT.get(kind, ())
        regular = sizes is None or end - start - 12 in sizes
        if kind in _PNG_IMAGE and not regular:
            raise CleanError(_CUT)
        if kind == b"IDAT" and not exif_position:
            exif_position = len(draft.pieces)
        if kind == b"iCCP":
            regular = _png_profile(data[start + 8 : end - 4]) is not None
            draft.warnings.append(COLOR_KEPT if regular else COLOR_LOST)
        if regular:
            draft.pieces.append(view[start:end])
        elif kind[:1].isupper():  # obrigatório para montar a imagem, e desconhecido
            raise CleanError("O PNG usa um recurso desconhecido. Nada foi salvo.")
        else:
            _drop_chunk(draft, kind, data[start + 8 : end - 4])
    if not exif_position:
        raise CleanError(_CUT)
    if draft.orientation > 1:
        body = b"eXIf" + _minimal_exif(draft.orientation)
        chunk = struct.pack(">I", len(body) - 4) + body + struct.pack(">I", zlib.crc32(body))
        draft.pieces.insert(exif_position, chunk)
        draft.warnings.append(TURNED)
    _drop_tail(draft, data, end)
    return draft


def _png_profile(payload: bytes) -> bytes | None:
    """Perfil de cor descomprimido, ou ``None`` se não for um perfil de verdade."""
    _name, _, packed = payload.partition(b"\0")
    reader = zlib.decompressobj()
    try:
        profile = reader.decompress(packed[1:], MAX_PROFILE)
    except zlib.error:
        return None
    whole = packed[:1] == b"\0" and reader.eof and not reader.unused_data
    return profile if whole and _valid_profile(profile) else None


def _drop_chunk(draft: _Draft, kind: bytes, payload: bytes) -> None:
    if kind == b"eXIf":
        _drop_exif(draft, payload.removeprefix(b"Exif\0\0"))
    elif kind in (b"tEXt", b"zTXt", b"iTXt"):
        keyword, _, text = payload.partition(b"\0")
        if keyword == b"XML:com.adobe.xmp":
            _drop_xmp(draft, payload)
            return
        detail = keyword[:79].decode("latin-1")
        if kind == b"tEXt":
            detail += ": " + text[:400].decode("latin-1")
        draft.drop("Texto", detail)
    elif kind == b"tIME":
        draft.drop("Data de alteração")
    elif kind == b"caBX":
        draft.drop("Credenciais de conteúdo (C2PA)", _size(len(payload)))
    elif kind == b"iCCP":
        draft.drop("Perfil de cor inválido")
    else:
        draft.drop(f"Bloco {kind.decode('latin-1')}", _size(len(payload)))


# -- WebP --------------------------------------------------------------------
_WEBP_ICC, _WEBP_ALPHA, _WEBP_EXIF, _WEBP_ANIMATION = 0x20, 0x10, 0x08, 0x02
_FRAME_HEADER = 16  # posição, tamanho e duração, no começo do ANMF


def _riff_chunks(data: bytes, start: int, stop: int) -> Iterator[tuple[bytes, int, int]]:
    """(tipo, início, fim) do conteúdo de cada bloco, sem o byte que completa o par."""
    position = start
    while position < stop:
        size = int.from_bytes(data[position + 4 : position + 8], "little")
        begin = position + 8
        if begin + size > stop:
            raise CleanError(_CUT)
        yield data[position : position + 4], begin, begin + size
        position = begin + size + size % 2


def _riff_chunk(kind: bytes, *payload: Piece) -> list[Piece]:
    size = sum(len(piece) for piece in payload)
    return [kind + struct.pack("<I", size), *payload, b"\0" * (size % 2)]


def _picture(data: bytes, kind: bytes, start: int, end: int) -> bool:
    """Se é um bloco com os pontos da imagem; levanta erro se o começo dele não conferir."""
    if kind == b"VP8 ":
        valid = data[start + 3 : start + 6] == b"\x9d\x01\x2a" and end - start >= 10
    elif kind == b"VP8L":
        valid = data[start : start + 1] == b"\x2f" and end - start >= 5
    else:
        return False
    if not valid:
        raise CleanError(_CUT)
    return True


def _clean_webp(data: bytes, check: Check) -> _Draft:
    draft, view = _Draft(), memoryview(data)
    stop = 8 + int.from_bytes(data[4:8], "little")
    if stop > len(data):
        raise CleanError(_CUT)
    flags, canvas, pictures, blocks = None, b"", 0, 0
    for number, (kind, start, end) in enumerate(_riff_chunks(data, 12, stop)):
        if number % 1000 == 0:
            check()
        blocks += 1
        payload = view[start:end]
        if number == 0 and kind == b"VP8X":
            if end - start != 10:
                raise CleanError(_CUT)
            flags, canvas = data[start] & (_WEBP_ALPHA | _WEBP_ANIMATION), data[start + 4 : end]
        elif _picture(data, kind, start, end):
            pictures += 1
            draft.pieces += _riff_chunk(kind, payload)
        elif flags is None:
            _drop_riff(draft, kind, bytes(payload))  # fora do formato estendido, só a imagem
        elif kind == b"ALPH" or (kind == b"ANIM" and end - start == 6):
            draft.pieces += _riff_chunk(kind, payload)
        elif kind == b"ANMF" and end - start > _FRAME_HEADER:
            frame: list[Piece] = [view[start : start + _FRAME_HEADER]]
            for inner, first, last in _riff_chunks(data, start + _FRAME_HEADER, end):
                blocks += 1
                if blocks > MAX_BLOCKS:
                    raise CleanError(_TOO_MANY)
                if _picture(data, inner, first, last) or inner == b"ALPH":
                    pictures += inner != b"ALPH"
                    frame += _riff_chunk(inner, view[first:last])
                else:
                    _drop_riff(draft, inner, data[first:last])
            draft.pieces += _riff_chunk(kind, *frame)
        elif kind == b"ICCP" and _valid_profile(bytes(payload)) and not flags & _WEBP_ICC:
            flags |= _WEBP_ICC
            draft.pieces += _riff_chunk(kind, payload)
            draft.warnings.append(COLOR_KEPT)
        elif kind in (b"ANIM", b"ANMF"):
            raise CleanError(_CUT)
        else:
            _drop_riff(draft, kind, bytes(payload))
        if blocks > MAX_BLOCKS:
            raise CleanError(_TOO_MANY)
    if not pictures:
        raise CleanError(_CUT)
    if flags is not None:
        if draft.orientation > 1:
            flags |= _WEBP_EXIF
            draft.pieces += _riff_chunk(b"EXIF", _minimal_exif(draft.orientation))
            draft.warnings.append(TURNED)
        draft.pieces[:0] = _riff_chunk(b"VP8X", bytes([flags, 0, 0, 0]) + canvas)
    size = 4 + sum(len(piece) for piece in draft.pieces)
    draft.pieces.insert(0, b"RIFF" + struct.pack("<I", size) + b"WEBP")
    _drop_tail(draft, data, stop)
    return draft


def _drop_riff(draft: _Draft, kind: bytes, payload: bytes) -> None:
    if kind == b"EXIF":
        _drop_exif(draft, payload.removeprefix(b"Exif\0\0"))
    elif kind == b"XMP ":
        _drop_xmp(draft, payload)
    elif kind == b"C2PA":
        draft.drop("Credenciais de conteúdo (C2PA)", _size(len(payload)))
    elif kind == b"ICCP":
        draft.drop("Perfil de cor inválido")
        draft.warnings.append(COLOR_LOST)
    else:
        draft.drop(f"Bloco {kind.decode('latin-1')}", _size(len(payload)))


_CLEANERS: dict[str, Callable[[bytes, Check], _Draft]] = {
    "jpeg": _clean_jpeg,
    "png": _clean_png,
    "webp": _clean_webp,
}
