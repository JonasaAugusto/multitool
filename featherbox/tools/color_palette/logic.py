"""Extração das cores principais de uma imagem, sem Qt."""

from __future__ import annotations

import io
import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from featherbox.core import images

IMAGE_TYPES = ("png", "jpg", "jpeg", "webp", "bmp", "gif", "tif", "tiff")
FORMATS = ("css", "json", "png", "txt")
MAX_PIXELS = 60_000_000
SAMPLE_SIDE = 400
PREVIEW_SIDE = 600
MIN_COUNT, MAX_COUNT = 2, 16


class PaletteError(ValueError):
    pass


@dataclass(frozen=True)
class Swatch:
    rgb: tuple[int, int, int]
    percent: float

    @property
    def hex(self) -> str:
        return "#{:02X}{:02X}{:02X}".format(*self.rgb)

    @property
    def text_color(self) -> str:
        """Preto ou branco, o que contrastar mais com a cor."""
        r, g, b = self.rgb
        return "#000000" if 0.299 * r + 0.587 * g + 0.114 * b > 140 else "#FFFFFF"


@dataclass(frozen=True)
class Palette:
    swatches: list[Swatch]
    preview_png: bytes


def distance(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    """Distância "redmean": próxima da percepção humana e barata. 0 a ~765."""
    mean = (a[0] + b[0]) / 2
    dr, dg, db = a[0] - b[0], a[1] - b[1], a[2] - b[2]
    return ((2 + mean / 256) * dr * dr + 4 * dg * dg + (2 + (255 - mean) / 256) * db * db) ** 0.5


def pick(colors: Counter, count: int, min_distance: float) -> list[Swatch]:
    """Escolhe, das mais frequentes às menos, cores existentes e distintas entre si."""
    total = sum(colors.values())
    # Agrupa tons quase idênticos; cada grupo é representado pela sua cor exata mais comum.
    bins: dict[tuple[int, int, int], list] = {}
    for rgb, amount in colors.most_common():
        key = (rgb[0] >> 3, rgb[1] >> 3, rgb[2] >> 3)
        if key in bins:
            bins[key][1] += amount
        else:
            bins[key] = [rgb, amount]
    ranked = sorted(bins.values(), key=lambda item: (-item[1], item[0]))
    chosen: list[tuple[int, int, int]] = []
    for rgb, _ in ranked:
        if all(distance(rgb, other) >= min_distance for other in chosen):
            chosen.append(rgb)
            if len(chosen) == count:
                break
    weights = [0] * len(chosen)
    for rgb, amount in ranked:
        nearest = min(range(len(chosen)), key=lambda i: distance(rgb, chosen[i]))
        weights[nearest] += amount
    swatches = [Swatch(rgb, 100.0 * w / total) for rgb, w in zip(chosen, weights, strict=True)]
    return sorted(swatches, key=lambda s: -s.percent)


def extract(source: Path | bytes, count: int = 6, *, min_distance: float = 48) -> Palette:
    from PIL import Image, ImageOps

    if not MIN_COUNT <= count <= MAX_COUNT:
        raise PaletteError(f"Escolha de {MIN_COUNT} a {MAX_COUNT} cores.")
    if not 0 <= min_distance <= 300:
        raise PaletteError("Diferença mínima fora dos limites.")
    try:
        with Image.open(
            io.BytesIO(source) if isinstance(source, bytes) else source, formats=images.FORMATS
        ) as image:
            if image.width * image.height > MAX_PIXELS:
                raise PaletteError("Imagem grande demais (limite de 60 megapixels).")
            full = ImageOps.exif_transpose(image).convert("RGBA")
    except PaletteError:
        raise
    except Image.DecompressionBombError as error:
        raise PaletteError("Imagem grande demais.") from error
    except (OSError, SyntaxError, ValueError) as error:
        raise PaletteError(f"Não foi possível abrir a imagem. {images.HINT}") from error

    sample = full
    if max(full.size) > SAMPLE_SIDE:
        ratio = SAMPLE_SIDE / max(full.size)
        size = (max(1, round(full.width * ratio)), max(1, round(full.height * ratio)))
        # Vizinho mais próximo: amostra cores que existem, sem inventar misturas.
        sample = full.resize(size, Image.Resampling.NEAREST)
    colors = Counter(p[:3] for p in sample.get_flattened_data() if p[3] >= 128)
    if not colors:
        raise PaletteError("A imagem é totalmente transparente.")

    preview = full.copy()
    preview.thumbnail((PREVIEW_SIDE, PREVIEW_SIDE))
    buffer = io.BytesIO()
    preview.save(buffer, "PNG")
    return Palette(pick(colors, count, min_distance), buffer.getvalue())


# -- exportação -------------------------------------------------------------
def as_text(swatches: list[Swatch]) -> str:
    return "\n".join(s.hex for s in swatches)


def export(swatches: list[Swatch], fmt: str) -> bytes:
    if not swatches:
        raise PaletteError("Extraia uma paleta primeiro.")
    if fmt == "txt":
        return (as_text(swatches) + "\n").encode()
    if fmt == "css":
        lines = [f"  --color-{i}: {s.hex};" for i, s in enumerate(swatches, 1)]
        return (":root {\n" + "\n".join(lines) + "\n}\n").encode()
    if fmt == "json":
        data = [
            {"hex": s.hex, "rgb": list(s.rgb), "percentual": round(s.percent, 2)} for s in swatches
        ]
        return json.dumps(data, indent=2).encode()
    if fmt == "png":
        return _strip(swatches)
    raise PaletteError("Formato inválido.")


def _strip(swatches: list[Swatch]) -> bytes:
    from PIL import Image, ImageDraw, ImageFont

    width, height = 180, 220
    image = Image.new("RGB", (width * len(swatches), height))
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=24)
    for index, swatch in enumerate(swatches):
        left = index * width
        draw.rectangle((left, 0, left + width - 1, height), fill=swatch.rgb)
        draw.text(
            (left + width / 2, height - 36),
            swatch.hex,
            fill=swatch.text_color,
            font=font,
            anchor="mm",
        )
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()
