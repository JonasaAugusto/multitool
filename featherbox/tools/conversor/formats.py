"""Quais formatos existem, o que cada um pode virar e como interpretar os parâmetros (sem Qt)."""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable
from pathlib import Path

AUDIO = "audio"
VIDEO = "video"
IMAGE = "imagem"
DOCUMENT = "documento"

INPUTS = {
    AUDIO: ("mp3", "wav", "flac", "ogg", "opus", "m4a", "aac", "wma", "aiff", "amr"),
    VIDEO: ("mp4", "mkv", "webm", "avi", "mov", "wmv", "flv", "m4v", "mpg", "mpeg", "ts", "3gp"),
    IMAGE: ("jpg", "jpeg", "png", "webp", "bmp", "tiff", "tif", "gif", "ico"),
    DOCUMENT: ("docx", "txt", "md", "markdown", "pdf"),
}
ALIASES = {"jpeg": "jpg", "tif": "tiff", "markdown": "md", "mpeg": "mpg"}

AUDIO_OUT = ("mp3", "wav", "flac", "ogg", "opus", "m4a", "aac")
VIDEO_OUT = ("mp4", "mkv", "webm", "mov", "avi")
IMAGE_OUT = ("jpg", "png", "webp", "tiff", "bmp", "gif", "ico")
DOCUMENT_OUT = ("pdf", "docx", "txt", "md")
PDF_OUT = ("txt", "md", "docx", "png", "jpg")
ALL_TARGETS = tuple(dict.fromkeys((*AUDIO_OUT, *VIDEO_OUT, *IMAGE_OUT, *DOCUMENT_OUT, "zip")))

MODES = ("converter", "compactar")
QUALITIES = ("alta", "media", "baixa")

_WORDS = {
    "audio": AUDIO,
    "som": AUDIO,
    "musica": AUDIO,
    "video": VIDEO,
    "filme": VIDEO,
    "imagem": IMAGE,
    "image": IMAGE,
    "foto": IMAGE,
    "figura": IMAGE,
    "picture": IMAGE,
    "documento": DOCUMENT,
    "document": DOCUMENT,
    "texto": DOCUMENT,
    "word": "docx",
    "markdown": "md",
    "jpeg": "jpg",
    "tif": "tiff",
}


class ConversionError(Exception):
    pass


def extension(path: Path | str) -> str:
    suffix = Path(path).suffix.lower().lstrip(".")
    return ALIASES.get(suffix, suffix)


def category_of(ext: str) -> str:
    for category, extensions in INPUTS.items():
        if ext in extensions:
            return category
    return ""


def all_inputs() -> tuple[str, ...]:
    return tuple(e for extensions in INPUTS.values() for e in extensions)


def normalize_term(text: object) -> str:
    """ "Foto" -> "imagem", ".JPEG" -> "jpg". Devolve "" se não reconhecer."""
    if not isinstance(text, str):
        return ""
    plain = unicodedata.normalize("NFKD", text.strip().lower().lstrip("."))
    plain = "".join(c for c in plain if not unicodedata.combining(c))
    plain = _WORDS.get(plain, plain)
    plain = ALIASES.get(plain, plain)
    if plain in INPUTS or category_of(plain) or plain in ALL_TARGETS:
        return plain
    return ""


def extensions_for(origin: str) -> tuple[str, ...]:
    """Extensões aceitas quando a origem é uma categoria ou um formato; vazio = todas."""
    if origin in INPUTS:
        return INPUTS[origin]
    if category_of(origin):
        return (origin, *(a for a, real in ALIASES.items() if real == origin))
    return all_inputs()


def targets_for(ext: str, mode: str = "converter") -> tuple[str, ...]:
    ext = ALIASES.get(ext, ext)
    category = category_of(ext)
    if mode == "compactar":
        return _compression_targets(ext, category)
    if category == AUDIO:
        options = AUDIO_OUT
    elif category == VIDEO:
        options = (*VIDEO_OUT, "gif", *AUDIO_OUT)
    elif category == IMAGE:
        options = (*IMAGE_OUT, "pdf")
    elif ext == "pdf":
        options = PDF_OUT
    elif category == DOCUMENT:
        options = DOCUMENT_OUT
    else:
        return ()
    return tuple(o for o in options if o != ext)


def _compression_targets(ext: str, category: str) -> tuple[str, ...]:
    """O primeiro é o padrão: mantém o formato quando dá para reduzir nele."""
    lossy_audio = ("mp3", "opus", "ogg", "m4a")
    if category == AUDIO:
        first = (ext,) if ext in (*lossy_audio, "aac") else ()
        return tuple(dict.fromkeys((*first, *lossy_audio)))
    if category == VIDEO:
        first = (ext,) if ext in ("mp4", "mkv", "webm", "mov") else ()
        return tuple(dict.fromkeys((*first, "mp4", "webm")))
    if category == IMAGE:
        first = (ext,) if ext in ("jpg", "png", "webp") else ()
        return tuple(dict.fromkeys((*first, "webp", "jpg")))
    if ext in ("pdf", "docx"):
        return (ext,)
    if category == DOCUMENT:
        return ("zip",)
    return ()


def common_targets(extensions: Iterable[str], mode: str) -> tuple[str, ...]:
    """Destinos válidos para todos os arquivos escolhidos, na ordem do primeiro."""
    lists = [targets_for(e, mode) for e in extensions]
    if not lists:
        return ()
    if mode == "converter":
        # Num lote, quem já está no formato de destino simplesmente é copiado.
        lists = [
            (*options, ALIASES.get(e, e)) if len(lists) > 1 else options
            for e, options in zip(extensions, lists, strict=True)
        ]
    shared = [t for t in lists[0] if all(t in other for other in lists[1:])]
    if len(lists) > 1 and mode == "converter":
        sources = {ALIASES.get(e, e) for e in extensions}
        if len(sources) == 1:
            shared = [t for t in shared if t not in sources]
    return tuple(shared)


def engine_for(source_ext: str, target: str) -> str:
    """ "ffmpeg" para áudio e vídeo; "python" para imagem, documento e zip."""
    if target != "zip" and category_of(source_ext) in (AUDIO, VIDEO):
        return "ffmpeg"
    return "python"
