"""Imagens (Pillow) e PDF como imagem. Importe só no processo de conversão ou em testes."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from PIL import Image, ImageOps, ImageSequence, UnidentifiedImageError

from featherbox_kit.images import FORMATS

from .formats import ConversionError

_JPEG = {"alta": 92, "media": 80, "baixa": 60}
_WEBP = {"alta": 90, "media": 78, "baixa": 55}
_PALETTE = {"media": 256, "baixa": 96}
_DPI = {"alta": 200, "media": 150, "baixa": 96}
_A4_LONG_INCHES = 11.69
MAX_PDF_PAGES = 500
MAX_ANIMATION_PIXELS = 1_000_000_000  # soma dos quadros já reduzidos: cerca de 4 GB na memória
_FORMATS = (*FORMATS, "ICO")
# Estimativa de memória de uma conversão (``memory_estimate``). Medido com 24 megapixels: 17 bytes
# por pixel para WebP, 29 para ICO (o pior caso), mais o que o processo ocupa antes de abrir nada.
_PROCESS_BYTES = 48 * 2**20
_STILL_BYTES = 28
_FRAME_BYTES = 4  # cada quadro de animação fica guardado em RGBA


def _open(path: Path) -> Image.Image:
    try:
        image = Image.open(path, formats=_FORMATS)
        image.load()
    except Image.DecompressionBombError as error:
        raise ConversionError("A imagem é grande demais para processar com segurança.") from error
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as error:
        raise ConversionError(
            f"{path.name}: imagem corrompida ou não suportada. "
            "Use PNG, JPEG, WebP, BMP, GIF, TIFF ou ICO."
        ) from error
    return image


def memory_estimate(source: Path, target: str, max_side: int = 0) -> int:
    """Bytes que ``convert`` deve pedir para esta imagem. Lê só o cabeçalho: nada é decodificado.

    Conta os quadros de uma animação, até o limite que ``_save_animation`` aceita. Arquivo ilegível
    ou grande demais custa só o processo: quem recusa, com o motivo, é ``convert``.
    """
    try:
        with Image.open(source, formats=_FORMATS) as image:
            width, height = image.size
            frames = getattr(image, "n_frames", 1)
    except Exception:
        return _PROCESS_BYTES
    needed = width * height * _STILL_BYTES
    if frames > 1 and target in ("gif", "webp"):
        scale = min(1, max_side / max(width, height)) if max_side else 1
        kept = min(int(width * height * scale**2 * frames), MAX_ANIMATION_PIXELS)
        needed += kept * _FRAME_BYTES
    return _PROCESS_BYTES + needed


def _shrink(image: Image.Image, max_side: int) -> Image.Image:
    if max_side and max(image.size) > max_side:
        image = image.copy()
        image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    return image


def _has_alpha(image: Image.Image) -> bool:
    return image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info


def _flatten(image: Image.Image) -> Image.Image:
    """RGB com a transparência sobre fundo branco."""
    if _has_alpha(image):
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, "white")
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    return image if image.mode in ("RGB", "L") else image.convert("RGB")


def _prepare(image: Image.Image, max_side: int) -> Image.Image:
    return _shrink(ImageOps.exif_transpose(image), max_side)


def convert(
    source: Path,
    destination: Path,
    target: str,
    quality: str,
    max_side: int = 0,
    compress: bool = False,
) -> None:
    """Metadados (EXIF, localização) não são copiados; o perfil de cor é preservado."""
    original = _open(source)
    profile = original.info.get("icc_profile")
    extra = {"icc_profile": profile} if profile and original.mode != "CMYK" else {}
    if getattr(original, "n_frames", 1) > 1 and target in ("gif", "webp"):
        _save_animation(original, destination, target, quality, max_side)
        return
    image = _prepare(original, max_side)
    if target == "jpg":
        _flatten(image).save(
            destination, "JPEG", quality=_JPEG[quality], optimize=True, progressive=True, **extra
        )
    elif target == "png":
        if image.mode == "CMYK":
            image = image.convert("RGB")
        if compress and quality in _PALETTE:
            rgba = _has_alpha(image)
            method = Image.Quantize.FASTOCTREE if rgba else Image.Quantize.MEDIANCUT
            image = image.convert("RGBA" if rgba else "RGB").quantize(_PALETTE[quality], method)
        image.save(destination, "PNG", optimize=True, **extra)
    elif target == "webp":
        mode = "RGBA" if _has_alpha(image) else "RGB"
        image.convert(mode).save(destination, "WEBP", quality=_WEBP[quality], method=6, **extra)
    elif target == "tiff":
        image.save(destination, "TIFF", compression="tiff_deflate", **extra)
    elif target == "bmp":
        _flatten(image).save(destination, "BMP")
    elif target == "gif":
        image.convert("RGBA" if _has_alpha(image) else "RGB").save(destination, "GIF")
    elif target == "ico":
        square = image.convert("RGBA")
        side = max(square.size)
        canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        canvas.paste(square, ((side - square.width) // 2, (side - square.height) // 2))
        sizes = [(s, s) for s in (16, 32, 48, 64, 128, 256) if s <= max(side, 16)]
        canvas.save(destination, "ICO", sizes=sizes)
    elif target == "pdf":
        to_pdf([source], destination, quality, max_side)
    else:
        raise ConversionError(f"Formato de imagem não suportado: {target}")


def _save_animation(image, destination: Path, target: str, quality: str, max_side: int) -> None:
    width, height = image.size
    scale = min(1, max_side / max(width, height)) if max_side else 1
    if width * height * scale**2 * image.n_frames > MAX_ANIMATION_PIXELS:
        raise ConversionError(
            f"A animação é grande demais ({image.n_frames} quadros de {width} x {height}). "
            "Reduza o tamanho dela antes ou limite o lado maior."
        )
    frames, durations = [], []
    for frame in ImageSequence.Iterator(image):
        durations.append(frame.info.get("duration", 100))
        frames.append(_shrink(frame.convert("RGBA"), max_side).copy())
    options = {
        "save_all": True,
        "append_images": frames[1:],
        "duration": durations,
        "loop": image.info.get("loop", 0),
    }
    if target == "webp":
        options["quality"] = _WEBP[quality]
    else:
        options["disposal"] = 2
        options["optimize"] = True
    frames[0].save(destination, target.upper(), **options)


def to_pdf(sources: list[Path], destination: Path, quality: str, max_side: int = 0) -> None:
    """Uma página por imagem, com o lado maior no tamanho de uma folha A4."""
    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter()
    for source in sources:
        original = _open(source)
        # Um TIFF escaneado pode ter várias páginas; GIF animado entra só com o primeiro quadro.
        count = getattr(original, "n_frames", 1) if original.format == "TIFF" else 1
        if count > MAX_PDF_PAGES:
            raise ConversionError(f"{source.name}: {count} páginas; o limite é {MAX_PDF_PAGES}.")
        for index in range(count):
            if count > 1:
                original.seek(index)
            image = _flatten(_prepare(original.copy() if count > 1 else original, max_side))
            buffer = io.BytesIO()
            resolution = max(image.size) / _A4_LONG_INCHES
            image.copy().save(buffer, "PDF", resolution=resolution, quality=_JPEG[quality])
            buffer.seek(0)
            writer.append(PdfReader(buffer))
    with destination.open("wb") as stream:
        writer.write(stream)


def pdf_to_images(
    source: Path, destination: Path, target: str, quality: str, max_side: int = 0
) -> str:
    """Renderiza as páginas. Várias páginas viram um ZIP; devolve a extensão gerada."""
    import pypdfium2 as pdfium

    try:
        document = pdfium.PdfDocument(source)
    except pdfium.PdfiumError as error:
        raise ConversionError("O PDF está corrompido ou protegido por senha.") from error
    try:
        count = len(document)
        if count == 0:
            raise ConversionError("O PDF não tem páginas.")
        if count > MAX_PDF_PAGES:
            raise ConversionError(f"O PDF tem {count} páginas; o limite é {MAX_PDF_PAGES}.")

        def render(index: int) -> bytes:
            page = document[index]
            scale = _DPI[quality] / 72
            longest = max(page.get_size()) * scale
            limit = max_side or 10000
            if longest > limit:
                scale *= limit / longest
            image = page.render(scale=scale).to_pil()
            buffer = io.BytesIO()
            if target == "jpg":
                image.convert("RGB").save(buffer, "JPEG", quality=_JPEG[quality], optimize=True)
            else:
                image.save(buffer, "PNG", optimize=True)
            return buffer.getvalue()

        if count == 1:
            destination.write_bytes(render(0))
            return target
        width = len(str(count))
        with zipfile.ZipFile(destination, "w", zipfile.ZIP_STORED) as archive:
            for index in range(count):
                archive.writestr(f"pagina-{index + 1:0{width}d}.{target}", render(index))
        return "zip"
    finally:
        document.close()
