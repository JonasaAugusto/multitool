"""Geração do conjunto de favicons e ícones, sem Qt."""

from __future__ import annotations

import io
import json
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path

from featherbox.core.images import FORMATS, HINT

IMAGE_TYPES = ("png", "jpg", "jpeg", "webp", "bmp", "gif", "tif", "tiff")
FIT_MODES = ("pad", "crop")
MAX_PIXELS = 60_000_000
LARGEST = 512
# nome -> (lado, precisa de fundo opaco)
PNG_ICONS = {
    "favicon-16x16.png": (16, False),
    "favicon-32x32.png": (32, False),
    "favicon-48x48.png": (48, False),
    "favicon-96x96.png": (96, False),
    "apple-touch-icon.png": (180, True),
    "android-chrome-192x192.png": (192, False),
    "android-chrome-512x512.png": (512, False),
    "maskable-icon-512x512.png": (512, True),
    "mstile-150x150.png": (150, False),
}
ICO_FILES = {
    "favicon.ico": (16, 32, 48),
    "app.ico": (16, 24, 32, 48, 64, 128, 256),  # ícone de programa para Windows
}
# O sistema recorta o ícone "maskable": o desenho precisa ficar na área central.
_MASKABLE_CONTENT = 0.72
_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


class IconError(ValueError):
    pass


@dataclass(frozen=True)
class Options:
    fit: str = "pad"  # pad: cabe inteira num quadrado; crop: recorta o centro
    padding: int = 0  # % de margem em cada lado
    background: str = ""  # "" = transparente
    solid: str = "#ffffff"  # fundo dos ícones que não podem ser transparentes
    name: str = "Meu site"
    theme: str = "#ffffff"

    def validate(self) -> None:
        if self.fit not in FIT_MODES:
            raise IconError("Modo de enquadramento inválido.")
        if not 0 <= self.padding <= 40:
            raise IconError("A margem vai de 0 a 40%.")
        colors = [self.solid, self.theme] + ([self.background] if self.background else [])
        if not all(_COLOR.match(c) for c in colors):
            raise IconError("Use cores no formato #RRGGBB.")


@dataclass(frozen=True)
class IconSet:
    data: bytes  # ZIP
    files: list[str]
    previews: dict[str, bytes]  # nome -> PNG
    html: str
    warnings: list[str]


def load(source: Path | bytes):
    from PIL import Image, ImageOps

    try:
        with Image.open(
            io.BytesIO(source) if isinstance(source, bytes) else source, formats=FORMATS
        ) as image:
            if image.width * image.height > MAX_PIXELS:
                raise IconError("Imagem grande demais (limite de 60 megapixels).")
            result = ImageOps.exif_transpose(image).convert("RGBA")
    except IconError:
        raise
    except Image.DecompressionBombError as error:
        raise IconError("Imagem grande demais.") from error
    except (OSError, SyntaxError, ValueError) as error:
        raise IconError(f"Não foi possível abrir a imagem. {HINT}") from error
    if result.getchannel("A").getbbox() is None:
        raise IconError("A imagem é totalmente transparente.")
    return result


def square(image, fit: str):
    from PIL import Image

    width, height = image.size
    if fit == "crop":
        side = min(width, height)
        left, top = (width - side) // 2, (height - side) // 2
        return image.crop((left, top, left + side, top + side))
    side = max(width, height)
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    canvas.paste(image, ((side - width) // 2, (side - height) // 2))
    return canvas


def icon(master, side: int, *, background: str = "", content: float = 1.0):
    """Ícone side x side; content é a fração ocupada pelo desenho."""
    from PIL import Image

    inner = max(1, round(side * content))
    drawing = master.resize((inner, inner), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (side, side), background or (0, 0, 0, 0))
    offset = (side - inner) // 2
    canvas.alpha_composite(drawing, (offset, offset))
    return canvas


def _png(image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "PNG", optimize=True)
    return buffer.getvalue()


def manifest(options: Options) -> str:
    name = " ".join(options.name.split()) or "Meu site"
    icons = [
        {"src": f"/android-chrome-{s}x{s}.png", "sizes": f"{s}x{s}", "type": "image/png"}
        for s in (192, 512)
    ]
    icons.append(
        {
            "src": "/maskable-icon-512x512.png",
            "sizes": "512x512",
            "type": "image/png",
            "purpose": "maskable",
        }
    )
    data = {
        "name": name,
        "short_name": name[:12].strip(),
        "icons": icons,
        "theme_color": options.theme,
        "background_color": options.solid,
        "display": "standalone",
    }
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def html_snippet(options: Options) -> str:
    return "\n".join(
        [
            '<link rel="icon" href="/favicon.ico" sizes="48x48">',
            '<link rel="icon" type="image/png" sizes="96x96" href="/favicon-96x96.png">',
            '<link rel="icon" type="image/png" sizes="32x32" href="/favicon-32x32.png">',
            '<link rel="icon" type="image/png" sizes="16x16" href="/favicon-16x16.png">',
            '<link rel="apple-touch-icon" sizes="180x180" href="/apple-touch-icon.png">',
            '<link rel="manifest" href="/site.webmanifest">',
            f'<meta name="theme-color" content="{options.theme}">',
            f'<meta name="msapplication-TileColor" content="{options.theme}">',
            '<meta name="msapplication-TileImage" content="/mstile-150x150.png">',
            "",
        ]
    )


def generate(source: Path | bytes, options: Options | None = None) -> IconSet:
    options = options or Options()
    options.validate()
    original = load(source)
    warnings = []
    if min(original.size) < LARGEST:
        warnings.append(
            f"A imagem tem {original.width} x {original.height} px; os ícones grandes serão "
            f"ampliados. Use pelo menos {LARGEST} x {LARGEST}."
        )
    if original.width != original.height:
        how = "recortada no centro" if options.fit == "crop" else "centralizada com sobras"
        warnings.append(f"A imagem não é quadrada: foi {how}.")
    master = square(original, options.fit)
    content = 1 - 2 * options.padding / 100

    files: dict[str, bytes] = {}
    previews: dict[str, bytes] = {}
    for name, (side, opaque) in PNG_ICONS.items():
        background = options.background or (options.solid if opaque else "")
        scale = content * (_MASKABLE_CONTENT if name.startswith("maskable") else 1)
        image = icon(master, side, background=background, content=scale)
        if opaque:
            image = image.convert("RGB")
        files[name] = previews[name] = _png(image)
    for name, sizes in ICO_FILES.items():
        images = [icon(master, s, background=options.background, content=content) for s in sizes]
        buffer = io.BytesIO()
        # Cada tamanho é reduzido da imagem original, não do maior ícone.
        images[-1].save(buffer, "ICO", sizes=[(s, s) for s in sizes], append_images=images[:-1])
        files[name] = buffer.getvalue()
    html = html_snippet(options)
    files["site.webmanifest"] = manifest(options).encode("utf-8")
    files["head.html"] = html.encode("utf-8")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return IconSet(buffer.getvalue(), list(files), previews, html, warnings)
