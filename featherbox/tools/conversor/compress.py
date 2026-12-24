"""Compactação de PDF, DOCX e arquivos em geral (ZIP). Importe só no processo ou em testes."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from featherbox.core.images import FORMATS
from featherbox.tools.conversor.formats import ConversionError

_JPEG = {"alta": 85, "media": 70, "baixa": 45}
_MAX_SIDE = {"alta": 0, "media": 2000, "baixa": 1280}
_MAX_DOCX_BYTES = 1024 * 1024 * 1024  # limite descompactado (proteção contra "zip bomb")


def _recompress(image, quality: str, max_side: int):
    from PIL import Image

    limit = max_side or _MAX_SIDE[quality]
    if limit and max(image.size) > limit:
        image = image.copy()
        image.thumbnail((limit, limit), Image.Resampling.LANCZOS)
    return image


def compress_pdf(source: Path, destination: Path, quality: str, max_side: int = 0) -> None:
    """Recomprime as imagens embutidas, os fluxos de conteúdo e remove objetos repetidos."""
    from pypdf import PdfReader, PdfWriter
    from pypdf.errors import PyPdfError

    try:
        reader = PdfReader(source)
        if reader.is_encrypted:
            raise ConversionError("O PDF está protegido por senha.")
        writer = PdfWriter(clone_from=reader)
        for page in writer.pages:
            for index in range(len(page.images)):
                try:
                    _shrink_pdf_image(page.images[index], quality, max_side)
                except Exception:  # imagem em formato incomum: fica como está
                    continue
            page.compress_content_streams()
        writer.compress_identical_objects(remove_duplicates=True, remove_unreferenced=True)
        with destination.open("wb") as stream:
            writer.write(stream)
    except ConversionError:
        raise
    except (PyPdfError, ValueError, KeyError, OSError) as error:
        raise ConversionError("O PDF está corrompido ou não pôde ser processado.") from error


def _shrink_pdf_image(item, quality: str, max_side: int) -> None:
    reference = item.indirect_reference
    if reference is None:
        return
    original = reference.get_object()
    # Máscaras e transparência não sobrevivem a JPEG: não mexe.
    if any(key in original for key in ("/SMask", "/Mask", "/ImageMask", "/Decode")):
        return
    image = item.image
    if image is None or image.mode not in ("RGB", "L"):
        return
    image = _recompress(image, quality, max_side)
    trial = io.BytesIO()
    image.save(trial, "JPEG", quality=_JPEG[quality])
    if trial.tell() < len(original._data) * 0.9:
        item.replace(image, quality=_JPEG[quality])


def compress_docx(source: Path, destination: Path, quality: str, max_side: int = 0) -> None:
    """Recompacta o pacote e reduz as imagens, sem mudar nomes nem formatos."""
    from PIL import Image

    try:
        with zipfile.ZipFile(source) as original:
            if "word/document.xml" not in original.namelist():
                raise ConversionError("O arquivo não é um DOCX válido.")
            if sum(i.file_size for i in original.infolist()) > _MAX_DOCX_BYTES:
                raise ConversionError("O DOCX é grande demais depois de descompactado.")
            with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as result:
                for info in original.infolist():
                    data = original.read(info)
                    suffix = Path(info.filename).suffix.lower()
                    if info.filename.startswith("word/media/") and suffix in (
                        ".jpg",
                        ".jpeg",
                        ".png",
                    ):
                        data = _shrink_media(Image, data, suffix, quality, max_side)
                    result.writestr(info.filename, data)
    except (zipfile.BadZipFile, OSError) as error:
        raise ConversionError("O DOCX está corrompido ou protegido por senha.") from error


def _shrink_media(pil, data: bytes, suffix: str, quality: str, max_side: int) -> bytes:
    try:
        image = pil.open(io.BytesIO(data), formats=FORMATS)
        image.load()
        exif = image.info.get("exif")
        image = _recompress(image, quality, max_side)
        out = io.BytesIO()
        if suffix == ".png":
            image.save(out, "PNG", optimize=True)
        else:
            extra = {"exif": exif} if exif else {}  # mantém a orientação
            image.save(out, "JPEG", quality=_JPEG[quality], optimize=True, **extra)
    except Exception:  # imagem que a Pillow não entende: fica como está
        return data
    return out.getvalue() if out.tell() < len(data) else data


def make_zip(sources: list[tuple[Path, str]], destination: Path) -> None:
    """sources: (arquivo, nome dentro do ZIP)."""
    used: set[str] = set()
    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path, name in sources:
            candidate, counter = name, 2
            while candidate.lower() in used:
                candidate = f"{Path(name).stem} ({counter}){Path(name).suffix}"
                counter += 1
            used.add(candidate.lower())
            archive.write(path, candidate)
