"""Vídeo pelo ffmpeg instalado pelo usuário: só as faixas são copiadas, sem recodificar.

O arquivo recebido pode ser hostil. O leitor do ffmpeg é imposto pelo tipo já conferido e só pode
abrir arquivos locais: uma lista de arquivos (``ffconcat``, HLS) com nome de vídeo não é seguida.
"""

from __future__ import annotations

import json
import re
import shutil
import threading
from collections import Counter
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

from featherbox_kit.programs import (
    ProgramCancelled,
    ProgramError,
    ProgramResult,
    find_program,
    is_script,
    run_program,
)

from .report import Cancelled, CleanError, Finding, Report

INSTALL_FFMPEG = "winget install --id Gyan.FFmpeg -e"
MAX_BYTES = 20 * 1024**3
MAX_FINDINGS = 200
MAX_ERRORS = 2000  # linhas de erro antes de desistir do arquivo
PROBE_SECONDS = 60

# Tipo: leitor e gravador do ffmpeg.
FORMATS = {
    "mp4": ("mov", "mp4"),
    "m4v": ("mov", "mp4"),
    "mov": ("mov", "mov"),
    "mkv": ("matroska", "matroska"),
    "webm": ("matroska", "webm"),
}
CONTENT = (
    "O som e a imagem não foram alterados: o que se ouve e se vê, e o que o gravador tenha posto "
    "dentro deles, como o nome do codificador, continua na cópia."
)
DAMAGED = "O arquivo tem trechos danificados. Confira a cópia inteira antes de usar."
UNKNOWN_TRACK = "Uma faixa que o ffmpeg não reconhece ficou de fora da cópia."
_NOT_COPIED = "O ffmpeg não conseguiu copiar este arquivo. Nada foi salvo."
_BROKEN = "O arquivo está corrompido ou não é do tipo indicado pela extensão. Nada foi salvo."
_NOT_VERIFIED = "A conferência da cópia contra o original falhou. Nada foi salvo."

_STILL_IMAGES = (b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"mif1", b"msf1", b"avif")
_PROGRESS = re.compile(r"[a-z_0-9]+=\s*\S*\s*")
_HASH = re.compile(r"\d+,([vas]),SHA256=([0-9a-f]{64})")


def detect(head: bytes, suffix: str) -> str | None:
    """Tipo pelo começo do arquivo. A extensão só desempata os que têm o mesmo conteúdo."""
    named = suffix.lstrip(".")
    if head[4:8] in (b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip"):
        if head[4:8] == b"ftyp" and head[8:12] in (*_STILL_IMAGES, b"avis"):
            return None
        return named if named in ("mp4", "m4v", "mov") else "mp4"
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return "webm" if b"webm" in head[:64] else "mkv"
    return None


def programs() -> tuple[str, str]:
    """Caminhos do ffmpeg e do ffprobe; ``CleanError`` diz como instalar se faltarem."""
    found = find_program("ffmpeg"), find_program("ffprobe")
    if not all(found) or any(is_script(program) for program in found if program):
        raise CleanError(
            "Para limpar áudio e vídeo é preciso ter o ffmpeg e o ffprobe neste computador. "
            f"Instale com: {INSTALL_FFMPEG}"
        )
    return found[0] or "", found[1] or ""


def clean_media(source: Path, partial: Path, kind: str, cancel: Any = None) -> Report:
    """Grava em ``partial``, que não pode existir, só som, imagem e legendas de ``source``."""
    ffmpeg, ffprobe = programs()
    source, partial = source.resolve(), partial.resolve()
    reader, writer = FORMATS[kind]
    size = source.stat().st_size
    if shutil.disk_usage(partial.parent).free < size:
        raise CleanError("Não há espaço livre na pasta de destino para a cópia. Nada foi salvo.")
    seconds = 300 + size / 5_000_000

    original = _probe(ffprobe, source, reader, cancel)
    tracks, warnings = _kept(original)
    maps = [arg for track in tracks for arg in ("-map", f"0:{track['index']}")]
    result = _run(
        [
            *_ffmpeg(ffmpeg, source, reader),
            *maps,
            *("-map_metadata", "-1", "-map_metadata:s", "-1", "-map_chapters", "-1"),
            *("-c", "copy", "-fflags", "+bitexact", "-flags:v", "+bitexact"),
            *("-flags:a", "+bitexact", "-n", "-f", writer, str(partial)),
        ],
        cancel,
        seconds,
    )
    if result.returncode or not partial.is_file() or not partial.stat().st_size:
        raise CleanError(_NOT_COPIED)
    if _errors(result):
        warnings.append(DAMAGED)

    copy = _probe(ffprobe, partial, reader, cancel)
    removed = _removed(original, copy, tracks)
    return Report(
        kind,
        _tidy(removed),
        _tidy(_remaining(copy)),
        tuple(dict.fromkeys([*warnings, CONTENT])),
    )


# -- programas ----------------------------------------------------------------
def _input(source: Path, reader: str) -> list[str]:
    limits = ["-protocol_whitelist", "file", "-format_whitelist", reader, "-f", reader]
    return [*limits, "-i", str(source)]


def _ffmpeg(ffmpeg: str, source: Path, reader: str) -> list[str]:
    quiet = ["-nostdin", "-hide_banner", "-loglevel", "error", "-nostats"]
    return [ffmpeg, *quiet, *_input(source, reader)]


def _run(args: Sequence[str], cancel: threading.Event | None, seconds: float) -> ProgramResult:
    lines = 0

    def count(line: str) -> None:
        nonlocal lines
        lines += not _PROGRESS.fullmatch(line)
        if lines > MAX_ERRORS:
            raise CleanError(_BROKEN)

    try:
        return run_program(args, on_line=count, cancel=cancel, timeout=seconds)
    except ProgramCancelled:
        raise Cancelled from None
    except ProgramError as error:
        raise CleanError(f"{error} Nada foi salvo.") from error


def _errors(result: ProgramResult) -> bool:
    return any(
        line.strip() and not _PROGRESS.fullmatch(line) for line in result.stderr.splitlines()
    )


def _probe(ffprobe: str, source: Path, reader: str, cancel: Any) -> dict[str, Any]:
    show = ["-show_format", "-show_streams", "-show_chapters", "-of", "json"]
    args = [ffprobe, "-v", "error", *show, *_input(source, reader)]
    result = _run(args, cancel, PROBE_SECONDS)
    try:
        data = json.loads(result.stdout.decode("utf-8", "replace"))
    except ValueError:
        data = {}
    if result.returncode or not data.get("streams"):
        raise CleanError(_BROKEN)
    return data


# -- faixas -------------------------------------------------------------------
def _is_picture(track: dict[str, Any]) -> bool:
    """Capa ou miniatura, que o ffmpeg apresenta como se fosse vídeo."""
    marks = track.get("disposition", {})
    return bool(marks.get("attached_pic") or marks.get("timed_thumbnails"))


def _kept(data: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """Faixas que vão para a cópia, com imagem antes de som e de legenda, e os avisos."""
    kept: list[dict[str, Any]] = []
    warnings = []
    for wanted in ("video", "audio", "subtitle"):
        for track in data["streams"]:
            if track.get("codec_type") != wanted or _is_picture(track):
                continue
            if track.get("codec_name", "unknown") in ("unknown", "none"):
                warnings.append(UNKNOWN_TRACK)
            else:
                kept.append(track)
    types = {track["codec_type"] for track in kept}
    if not types & {"video", "audio"}:
        raise CleanError("O arquivo não tem faixa de som ou imagem conhecida. Nada foi salvo.")
    return kept, warnings


# -- relatório ----------------------------------------------------------------
_NAMES = {
    "title": "Título",
    "artist": "Artista",
    "album_artist": "Artista do álbum",
    "album": "Álbum",
    "author": "Autor",
    "composer": "Compositor",
    "performer": "Intérprete",
    "publisher": "Editora",
    "genre": "Gênero",
    "date": "Data",
    "year": "Data",
    "creation_time": "Data de criação",
    "creationdate": "Data de criação",
    "comment": "Comentário",
    "description": "Descrição",
    "synopsis": "Sinopse",
    "copyright": "Direitos autorais",
    "encoder": "Programa que gravou",
    "encoded_by": "Quem gravou",
    "software": "Programa que gravou",
    "make": "Marca do aparelho",
    "model": "Modelo do aparelho",
    "lyrics": "Letra",
    "track": "Número da faixa",
    "language": "Idioma da faixa",
    "handler_name": "Nome da faixa",
    "vendor_id": "Fabricante do programa",
    "major_brand": "Marca do formato",
    "minor_version": "Versão do formato",
    "compatible_brands": "Formatos compatíveis",
    "duration": "Duração da faixa",
    "filename": "Nome do anexo",
}
_GENERIC = {("language", "und"), ("handler_name", "VideoHandler"), ("handler_name", "SoundHandler")}
_TRACKS = {"data": "Faixa de dados, como a de localização", "attachment": "Anexo"}


def _describe(key: str, value: str) -> Finding:
    key = key.lower()
    if "location" in key or "gps" in key or key.endswith("xyz"):
        return Finding("Localização (GPS)")
    short = key.rpartition(".")[2].partition("-")[0]
    return Finding(_NAMES.get(short, f"Campo {key}"), value)


def _tags(data: dict[str, Any], tracks: list[dict[str, Any]]) -> Iterator[tuple[str, str]]:
    for item in (data.get("format", {}), *tracks):
        yield from ((key, str(value)) for key, value in item.get("tags", {}).items())


def _removed(
    original: dict[str, Any], copy: dict[str, Any], tracks: list[dict[str, Any]]
) -> list[Finding]:
    left = Counter(_tags(copy, copy["streams"]))
    gone = Counter(_tags(original, tracks)) - left
    found = [_describe(*tag) for tag in gone if (tag[0].lower(), tag[1]) not in _GENERIC]
    kept = {track["index"] for track in tracks}
    for track in original["streams"]:
        if track["index"] in kept:
            continue
        name = "Capa ou miniatura" if _is_picture(track) else _TRACKS.get(track.get("codec_type"))
        tags = {key.lower(): str(value) for key, value in track.get("tags", {}).items()}
        found.append(Finding(name or "Faixa desconhecida", tags.get("filename", "")))
    chapters = [str(item.get("tags", {}).get("title", "")) for item in original.get("chapters", [])]
    return found + [Finding("Capítulo", title) for title in chapters]


def _rotation(track: dict[str, Any]) -> int:
    turns = (item.get("rotation") for item in track.get("side_data_list", []))
    return next((int(turn) % 360 for turn in turns if turn is not None), 0)


def _remaining(copy: dict[str, Any]) -> list[Finding]:
    found = [_describe(*tag) for tag in _tags(copy, copy["streams"])]
    for track in copy["streams"]:
        if turn := _rotation(track):
            found.append(Finding("Rotação do vídeo", f"{turn} graus"))
    subtitles = sum(track.get("codec_type") == "subtitle" for track in copy["streams"])
    if subtitles:
        found.append(Finding("Legendas, com o texto delas", str(subtitles)))
    return found


def _tidy(findings: list[Finding]) -> tuple[Finding, ...]:
    unique = list(dict.fromkeys(findings))
    if extra := len(unique) - MAX_FINDINGS:
        if extra > 0:
            unique[MAX_FINDINGS:] = [Finding("Outros itens", f"mais {extra}")]
    return tuple(unique)
