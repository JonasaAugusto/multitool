"""Leitura da imagem do usuário e gravação da ampliada, sem Qt. O original só é lido.

``inspect`` lê só o cabeçalho e serve ao app. ``load`` e ``save`` decodificam e gravam: rode-as no
processo separado, já com teto de memória.
"""

from __future__ import annotations

import io
import warnings
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from featherbox_kit import images

if TYPE_CHECKING:
    from numpy import ndarray
    from PIL.Image import Image as Picture

MAX_OUTPUT_PIXELS = 100_000_000
MAX_INPUT_PIXELS = MAX_OUTPUT_PIXELS // 4  # acima disto, nem em 2x cabe no limite
FORMATS = tuple(name for name in images.FORMATS if name != "GIF")
OUTPUTS = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WebP"}
_MAX_SIDE = {"JPEG": 65_500, "WebP": 16_383}  # limites dos próprios formatos
_GRAY = ("1", "L", "LA", "La")
_MODES = (*_GRAY, "P", "PA", "RGB", "RGBA", "RGBa", "RGBX", "YCbCr", "CMYK")
_METADATA = ("exif", "Raw profile type exif", "xmp", "XML:com.adobe.xmp", "photoshop", "comment")
# Mapa de ganho do HDR: Ultra HDR do Android, ISO 21496-1 e fotos do iPhone.
_HDR_MARKS = (b"hdrgm:Version", b"urn:iso:std:iso:ts:21496", b"hdrgainmap")
_CHUNK = 1024 * 1024
_TIFF_METADATA = (700, 33723, 34665, 34853)  # XMP, IPTC, EXIF e GPS
_UNREADABLE = (
    "Não foi possível abrir a imagem. "
    "O arquivo precisa ser PNG, JPEG, WebP, BMP ou TIFF e estar inteiro."
)

NOTE_METADATA = (
    "Os dados da câmera e de localização (EXIF e GPS) não são copiados para a imagem ampliada."
)
NOTE_16_BITS = "A imagem tem 16 bits por cor e sai com 8."
NOTE_CMYK = "A imagem está em CMYK e sai em RGB: as cores podem mudar um pouco."
NOTE_HDR = (
    "Esta foto tem HDR, guardado à parte pelo celular. A imagem ampliada sai sem ele: em telas "
    "HDR, as partes claras vão brilhar menos que na original."
)
NOTE_PROFILE = "O perfil de cor da imagem não serve para o resultado e não foi mantido."


class UpscaleError(Exception):
    """A ampliação não pôde ser feita. A mensagem pode ser mostrada ao usuário."""


@dataclass(frozen=True)
class ImageInfo:
    width: int  # já na posição certa, conforme a orientação da foto
    height: int
    format: str
    alpha: bool
    notes: tuple[str, ...]


@dataclass(frozen=True)
class Decoded:
    color: ndarray  # uint8 [altura, largura, 3]
    alpha: ndarray | None  # uint8 [altura, largura]
    gray: bool
    profile: bytes | None
    notes: tuple[str, ...]


# -- leitura -----------------------------------------------------------------
def inspect(source: Path) -> ImageInfo:
    """Tamanho, formato, transparência e avisos, sem decodificar os pontos da imagem."""
    with _opened(source) as image:
        return _describe(image)


@contextmanager
def _opened(source: Path) -> Iterator[Picture]:
    from PIL import Image

    try:
        with warnings.catch_warnings():
            # O limite daqui é menor que o do Pillow; o aviso dele iria para o terminal.
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            with Image.open(source, formats=FORMATS) as image:
                _check(image)
                yield image
    except (UpscaleError, MemoryError):
        raise
    except Image.DecompressionBombError:
        raise UpscaleError(_too_big()) from None
    except OSError as error:
        if error.errno is None:  # é o Pillow, e não o sistema de arquivos
            raise UpscaleError(_UNREADABLE) from None
        reason = error.strerror or type(error).__name__
        raise UpscaleError(f"Não foi possível ler a imagem: {reason}.") from None
    except Exception:  # num arquivo malformado, cada leitor falha de um jeito
        raise UpscaleError(_UNREADABLE) from None


def _check(image: Picture) -> None:
    if image.width * image.height > MAX_INPUT_PIXELS:
        raise UpscaleError(_too_big(image.width, image.height))
    # Em JPEG, o quadro a mais é a miniatura ou o HDR das fotos de celular (MPO).
    if image.format != "MPO" and getattr(image, "n_frames", 1) > 1:
        kind = "várias páginas" if image.format == "TIFF" else "animação"
        raise UpscaleError(f"Esta imagem tem {kind}. Use um arquivo com uma imagem só.")
    if image.mode not in _MODES and not image.mode.startswith("I;16"):
        raise UpscaleError(
            f"O modo de cor desta imagem ({image.mode}) não é aceito. Converta para RGB de 8 bits."
        )


def _too_big(width: int = 0, height: int = 0) -> str:
    size = f" ({width} x {height})" if width else ""
    limit = MAX_INPUT_PIXELS // 1_000_000
    return f"A imagem é grande demais{size}: o limite é de {limit} megapixels na entrada."


def _describe(image: Picture) -> ImageInfo:
    width, height = image.size
    if _orientation(image) in (5, 6, 7, 8):
        width, height = height, width
    alpha = image.mode in ("RGBA", "RGBa", "LA", "La", "PA") or "transparency" in image.info
    notes = []
    if _is_16_bits(image):
        notes.append(NOTE_16_BITS)
    if image.mode == "CMYK":
        notes.append(NOTE_CMYK)
    if _has_hdr(image):
        notes.append(NOTE_HDR)
    if _has_metadata(image):
        notes.append(NOTE_METADATA)
    kind = "JPEG" if image.format == "MPO" else image.format
    return ImageInfo(width, height, kind or "", alpha, tuple(notes))


def _orientation(image: Picture) -> int:
    from PIL import ExifTags, Image

    if image.format == "TIFF":  # o Pillow já entrega o TIFF em pé
        return 1
    # O getexif do PNG decodificaria a imagem inteira; o da classe comum só lê o cabeçalho.
    return Image.Image.getexif(image).get(ExifTags.Base.Orientation, 1)


def _is_16_bits(image: Picture) -> bool:
    if image.mode.startswith("I;16"):
        return True
    for tile in image.tile:  # em cores, só o formato bruto diz: o Pillow já reduz a 8 bits
        raw = tile[3][0] if isinstance(tile[3], tuple) and tile[3] else tile[3]
        if isinstance(raw, str) and ";16" in raw:
            return True
    return False


def _has_hdr(image: Picture) -> bool:
    if image.format not in ("JPEG", "MPO"):
        return False
    if any(mark in content for _, content in image.applist for mark in _HDR_MARKS):
        return True
    if image.format == "JPEG" or image.fp is None:
        return False
    # No iPhone, a marca fica no segundo quadro, depois da foto principal.
    position, tail = image.fp.tell(), b""
    try:
        image.fp.seek(0)
        while piece := image.fp.read(_CHUNK):
            if any(mark in tail + piece for mark in _HDR_MARKS):
                return True
            tail = piece[-32:]
    finally:
        image.fp.seek(position)
    return False


def _has_metadata(image: Picture) -> bool:
    if any(key in image.info for key in _METADATA):
        return True
    return image.format == "TIFF" and any(tag in image.tag_v2 for tag in _TIFF_METADATA)


def load(source: Path) -> Decoded:
    """Decodifica em RGB de 8 bits, com a foto em pé e a transparência separada."""
    import numpy as np
    from PIL import ImageOps

    with _opened(source) as image:
        info = _describe(image)
        image.load()
        notes = list(info.notes)
        if NOTE_METADATA not in notes and _has_metadata(image):  # no PNG, pode vir no fim
            notes.append(NOTE_METADATA)
        profile = image.info.get("icc_profile") or None
        gray = image.mode in _GRAY or image.mode.startswith("I;16")
        upright = ImageOps.exif_transpose(image)
        if upright.mode.startswith("I;16"):
            upright = _reduce(upright, image)
        elif upright.mode == "CMYK":
            upright, profile = _from_cmyk(upright, profile), None
        if profile and _profile_space(profile) != ("GRAY" if gray else "RGB"):
            profile = None
            notes.append(NOTE_PROFILE)
        if not info.alpha:
            return Decoded(np.array(upright.convert("RGB")), None, gray, profile, tuple(notes))
        pixels = np.array(upright.convert("RGBA"))
    color, alpha = pixels[:, :, :3], pixels[:, :, 3]
    _fill_transparent(color, alpha)
    return Decoded(color, alpha, gray, profile, tuple(notes))


def _reduce(image: Picture, original: Picture) -> Picture:
    """Cinza de 16 bits para 8. O convert do Pillow cortaria os valores em vez de reduzir."""
    import numpy as np
    from PIL import Image

    bits = 16
    if original.format == "TIFF":
        bits = original.tag_v2.get(258, (16,))[0]  # BitsPerSample: há TIFF de 12
    top = (1 << bits) - 1
    values = np.asarray(image).astype(np.uint32)
    result = Image.fromarray(((values * 255 + top // 2) // top).astype(np.uint8))
    key = image.info.get("transparency")
    if key is not None:
        result.putalpha(Image.fromarray(np.where(values == key, 0, 255).astype(np.uint8)))
    return result


def _from_cmyk(image: Picture, profile: bytes | None) -> Picture:
    if profile and _profile_space(profile) == "CMYK":
        converted = _to_srgb(image, profile)
        if converted is not None:
            return converted
    return image.convert("RGB")


def _profile_space(profile: bytes) -> str:
    """Espaço de cor declarado no cabeçalho do perfil ICC."""
    return profile[16:20].decode("latin-1").strip()


def _to_srgb(image: Picture, profile: bytes) -> Picture | None:
    from PIL import ImageCms

    try:
        return ImageCms.profileToProfile(
            image, io.BytesIO(profile), ImageCms.createProfile("sRGB"), outputMode="RGB"
        )
    except (ImageCms.PyCMSError, OSError, ValueError):
        return None


def _fill_transparent(color: ndarray, alpha: ndarray) -> None:
    """Troca a cor escondida nos pontos invisíveis pela média dos visíveis.

    Sem isto, a rede misturaria essa cor, que ninguém vê, à borda do objeto.
    """
    hidden = alpha == 0
    if hidden.any():
        visible = color[~hidden]
        color[hidden] = visible.mean(0).round() if visible.size else 0


# -- gravação ----------------------------------------------------------------
def check_output(destination: Path, width: int, height: int, *, alpha: bool) -> str:
    """Formato da saída pela extensão. Levanta UpscaleError se ele não comporta o resultado."""
    kind = OUTPUTS.get(Path(destination).suffix.lower())
    if kind is None:
        raise UpscaleError("A imagem ampliada precisa terminar em .png, .jpg ou .webp.")
    if alpha and kind == "JPEG":
        raise UpscaleError("JPEG não guarda transparência. Salve em PNG ou WebP.")
    limit = _MAX_SIDE.get(kind)
    if limit and max(width, height) > limit:
        side = f"{limit:,}".replace(",", ".")
        raise UpscaleError(
            f"O formato {kind} vai até {side} pixels de lado, e o resultado teria "
            f"{width} x {height}. Salve em PNG."
        )
    return kind


def save(destination: Path, color: ndarray, original: Decoded) -> tuple[str, ...]:
    """Grava o resultado com a transparência ampliada e o perfil de cor. Devolve novos avisos."""
    from PIL import Image

    height, width = color.shape[:2]
    kind = check_output(destination, width, height, alpha=original.alpha is not None)
    image = Image.fromarray(color)
    profile, notes = original.profile, ()
    if original.gray:
        image = image.convert("L")  # a rede pode pôr um leve tom de cor no cinza
        if profile and kind == "WebP":  # só guarda RGB, e o perfil é de cinza
            converted = _to_srgb(image, profile)
            profile = None
            if converted is None:
                notes = (NOTE_PROFILE,)
            else:
                image = converted
    if original.alpha is not None:
        alpha = Image.fromarray(original.alpha)
        image.putalpha(alpha.resize((width, height), Image.Resampling.LANCZOS))
    options: dict[str, Any] = {"icc_profile": profile} if profile else {}
    if kind == "JPEG":
        options |= {"quality": 95, "subsampling": 0}
    elif kind == "WebP":
        options |= {"quality": 95}
    image.save(destination, kind.upper(), **options)
    return notes
