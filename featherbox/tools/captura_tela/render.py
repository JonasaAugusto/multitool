"""Desenho do print com Pillow, sem Qt. A tela mostra esta mesma imagem: vê-se o que se salva.

O resultado é sempre uma imagem RGB nova, sem camadas, transparência ou metadados. Não há desfoque
nem mosaico, de propósito: os dois podem ser revertidos. A tarja apaga os pixels de verdade.
"""

from __future__ import annotations

import io
import math
import os
import warnings
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import TYPE_CHECKING

from .logic import Arrow, CaptureError, Rect, Redaction, Shape, Text

if TYPE_CHECKING:
    from PIL.Image import Image
    from PIL.ImageDraw import ImageDraw
    from PIL.ImageFont import FreeTypeFont

MAX_BYTES = 100 * 1024 * 1024
MAX_PIXELS = 100_000_000
_FORMATS = ("PNG", "JPEG", "WEBP", "BMP", "GIF", "TIFF")  # os demais nem são tentados
_SMOOTH = 4  # cada pixel da borda vem de 4 x 4 pontos
_TILE = 256  # pixels de lado; o contorno suave é desenhado aos poucos, para gastar pouca memória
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


def _fill(image: Image, rect: Rect, color: str) -> None:
    area = rect.clipped(*image.size)
    if area:
        image.paste(color, (area.x, area.y, area.right, area.bottom))


def _draw_smooth(
    image: Image,
    bounds: tuple[float, float, float, float],
    color: str,
    touches: Callable[[float, float, float], bool],
    draw: Callable[[ImageDraw, Callable[[float, float], tuple[int, int]]], None],
) -> None:
    """Desenha com bordas suaves só nos ladrilhos de ``bounds`` que o contorno pode tocar.

    ``touches`` recebe o centro e o raio de um ladrilho; ``draw`` desenha com a conversão dada.
    """
    from PIL import Image, ImageDraw

    left, top = max(0, math.floor(bounds[0])), max(0, math.floor(bounds[1]))
    right, bottom = min(image.width, math.ceil(bounds[2])), min(image.height, math.ceil(bounds[3]))
    for y in range(top, bottom, _TILE):
        for x in range(left, right, _TILE):
            width, height = min(_TILE, right - x), min(_TILE, bottom - y)
            if not touches(x + width / 2, y + height / 2, math.hypot(width, height) / 2):
                continue
            mask = Image.new("L", (width * _SMOOTH, height * _SMOOTH))

            def place(px: float, py: float, x: int = x, y: int = y) -> tuple[int, int]:
                # arredonda antes de descontar o ladrilho, para não haver emenda entre eles
                return round(px * _SMOOTH) - x * _SMOOTH, round(py * _SMOOTH) - y * _SMOOTH

            draw(ImageDraw.Draw(mask), place)
            image.paste(color, (x, y, x + width, y + height), mask.reduce(_SMOOTH))


def _draw_arrow(image: Image, item: Arrow) -> None:
    # +0,5: a coordenada é o meio do pixel
    x1, y1, x2, y2 = (value + 0.5 for value in (item.x1, item.y1, item.x2, item.y2))
    length = math.hypot(x2 - x1, y2 - y1)
    ux, uy = (x2 - x1) / length, (y2 - y1) / length
    head = min(length, 8 + 3 * item.width)
    half_head, half_line = head * 0.5, min(item.width, head) / 2
    bx, by = x2 - ux * head, y2 - uy * head  # base da ponta

    def side(x: float, y: float, distance: float) -> tuple[float, float]:
        return x - uy * distance, y + ux * distance

    points = [
        side(x1, y1, half_line),
        side(bx, by, half_line),
        side(bx, by, half_head),
        (x2, y2),
        side(bx, by, -half_head),
        side(bx, by, -half_line),
        side(x1, y1, -half_line),
    ]
    reach = max(half_head, half_line) + 1

    def touches(cx: float, cy: float, radius: float) -> bool:
        along = min(length, max(0.0, (cx - x1) * ux + (cy - y1) * uy))
        return math.hypot(cx - x1 - ux * along, cy - y1 - uy * along) <= radius + reach

    xs, ys = [point[0] for point in points], [point[1] for point in points]
    _draw_smooth(
        image,
        (min(xs) - 1, min(ys) - 1, max(xs) + 1, max(ys) + 1),
        item.color,
        touches,
        lambda canvas, place: canvas.polygon([place(*point) for point in points], fill=255),
    )


def _draw_rectangle(image: Image, item: Shape) -> None:
    """Quatro faixas inteiras: em pixels exatos, não há borda a suavizar."""
    rect = item.rect
    if 2 * item.width >= min(rect.width, rect.height):
        bands = [rect]
    else:
        inner = rect.height - 2 * item.width
        bands = [
            Rect(rect.x, rect.y, rect.width, item.width),
            Rect(rect.x, rect.bottom - item.width, rect.width, item.width),
            Rect(rect.x, rect.y + item.width, item.width, inner),
            Rect(rect.right - item.width, rect.y + item.width, item.width, inner),
        ]
    for band in bands:
        _fill(image, band, item.color)


def _draw_ellipse(image: Image, item: Shape) -> None:
    rect = item.rect
    cx, cy = rect.x + rect.width / 2, rect.y + rect.height / 2
    hole_x, hole_y = rect.width / 2 - item.width - 1, rect.height / 2 - item.width - 1

    def touches(x: float, y: float, radius: float) -> bool:
        if hole_x <= 0 or hole_y <= 0:
            return True
        # o ponto do ladrilho mais longe do centro ainda está no vão: não há contorno ali
        far_x, far_y = abs(x - cx) + radius, abs(y - cy) + radius
        return (far_x / hole_x) ** 2 + (far_y / hole_y) ** 2 > 1

    def draw(canvas: ImageDraw, place: Callable[[float, float], tuple[int, int]]) -> None:
        left, top = place(rect.x, rect.y)
        right, bottom = place(rect.right, rect.bottom)
        # no Pillow, o canto final entra no desenho
        canvas.ellipse((left, top, right - 1, bottom - 1), outline=255, width=item.width * _SMOOTH)

    _draw_smooth(image, (rect.x, rect.y, rect.right, rect.bottom), item.color, touches, draw)


def _font(size: int) -> FreeTypeFont:
    """Segoe UI ou Arial; fora do Windows, DejaVu Sans. Por último a do Pillow, sem acentos."""
    from PIL import ImageFont

    # caminho completo: só com o nome, o Pillow abriria antes um arquivo da pasta atual
    folder = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    for name in (folder / "segoeui.ttf", folder / "arial.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(str(name), size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def _draw_text(image: Image, item: Text) -> None:
    from PIL import ImageDraw

    text = item.text.replace("\r\n", "\n").replace("\t", "    ")
    ImageDraw.Draw(image).text((item.x, item.y), text, fill=item.color, font=_font(item.size))


def render(image: Image, items: Iterable[object]) -> Image:
    """Imagem nova com as anotações desenhadas na ordem; a original não muda."""
    result = _flatten(image)
    for item in items:
        if isinstance(item, Redaction):
            _fill(result, item.rect, item.color)
        elif isinstance(item, Arrow):
            _draw_arrow(result, item)
        elif isinstance(item, Shape) and item.kind == "elipse":
            _draw_ellipse(result, item)
        elif isinstance(item, Shape):
            _draw_rectangle(result, item)
        elif isinstance(item, Text):
            _draw_text(result, item)
        else:
            raise CaptureError("Anotação desconhecida.")
    return result


def load(data: bytes) -> Image:
    """Abre uma imagem na posição certa, em RGB sobre branco; de animações, o primeiro quadro."""
    from PIL import Image, ImageOps

    if len(data) > MAX_BYTES:
        raise CaptureError("A imagem passa de 100 MB.")
    too_big = CaptureError("A imagem passa de 100 milhões de pixels.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # o limite de pixels é conferido logo abaixo
            with Image.open(io.BytesIO(data), formats=_FORMATS) as source:
                if source.width * source.height > MAX_PIXELS:
                    raise too_big
                source.load()
                return _flatten(ImageOps.exif_transpose(source))
    except CaptureError:
        raise
    except Image.DecompressionBombError:
        raise too_big from None
    except MemoryError:
        raise CaptureError("Não há memória livre para abrir esta imagem.") from None
    except Exception:  # um arquivo estragado faz o Pillow lançar quase qualquer tipo
        raise CaptureError(
            "Não foi possível abrir a imagem. Use PNG, JPEG, WebP, BMP, GIF ou TIFF."
        ) from None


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
