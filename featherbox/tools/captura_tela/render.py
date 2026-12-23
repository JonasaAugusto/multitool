"""Desenho do print com Pillow, sem Qt. A tela mostra esta mesma imagem: vê-se o que se salva.

O resultado é sempre uma imagem RGB nova, sem camadas, transparência ou metadados. Não há desfoque
nem mosaico, de propósito: os dois podem ser revertidos. A tarja apaga os pixels de verdade.
"""

from __future__ import annotations

import io
from collections.abc import Iterable
from typing import TYPE_CHECKING

from .logic import CaptureError, Rect, Redaction

if TYPE_CHECKING:
    from PIL.Image import Image

_JPEG_QUALITY = 95
_JPEG_MAX_SIDE = 65_535


def _flatten(image: Image) -> Image:
    """Cópia RGB sobre branco. Nasce vazia para não herdar ``info`` (EXIF, textos, perfil)."""
    from PIL import Image

    if image.mode.startswith("I"):  # 16 bits por canal: fica com os 8 mais altos
        image = image.convert("I")
        if image.getextrema()[1] > 255:
            image = image.point(lambda value: value * (1 / 256))
        image = image.convert("L")
    result = Image.new("RGB", image.size, "white")
    if image.has_transparency_data:
        image = image.convert("RGBA")
        result.paste(image, mask=image)
    else:
        result.paste(image.convert("RGB"))
    return result


def _draw_redaction(image: Image, item: Redaction) -> None:
    area = item.rect.clipped(*image.size)
    if area:
        image.paste(item.color, (area.x, area.y, area.right, area.bottom))


def render(image: Image, items: Iterable[object]) -> Image:
    """Imagem nova com as anotações desenhadas na ordem; a original não muda."""
    result = _flatten(image)
    for item in items:
        if isinstance(item, Redaction):
            _draw_redaction(result, item)
        else:
            raise CaptureError("Anotação desconhecida.")
    return result


def crop(image: Image, rect: Rect) -> Image:
    """Só a parte pedida, limitada à imagem."""
    area = rect.clipped(*image.size)
    if area is None:
        raise CaptureError("O recorte está fora da imagem.")
    return image.crop((area.x, area.y, area.right, area.bottom))


def encode(image: Image, fmt: str) -> bytes:
    """Bytes de um arquivo "png" ou "jpg", só com os pixels: sem metadados nem miniatura."""
    output = io.BytesIO()
    if fmt == "png":
        _flatten(image).save(output, "PNG")
    elif fmt == "jpg":
        if max(image.size) > _JPEG_MAX_SIDE:
            raise CaptureError(f"O JPEG vai até {_JPEG_MAX_SIDE} pixels de lado; salve em PNG.")
        _flatten(image).save(output, "JPEG", quality=_JPEG_QUALITY, subsampling=0)
    else:
        raise CaptureError("O formato é png ou jpg.")
    return output.getvalue()
