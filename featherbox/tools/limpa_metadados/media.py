"""Áudio e vídeo pelo ffmpeg instalado pelo usuário: só as faixas são copiadas, sem recodificar.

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
HEADER_BYTES = 16 * 1024 * 1024
TOLERANCE = 0.1  # segundos

# Tipo: leitor e gravador do ffmpeg.
AUDIO = {
    "mp3": ("mp3", "mp3"),
    "m4a": ("mov", "ipod"),
    "flac": ("flac", "flac"),
    "ogg": ("ogg", "ogg"),
    "opus": ("ogg", "opus"),
    "wav": ("wav", "wav"),
}
VIDEO = {
    "mp4": ("mov", "mp4"),
    "m4v": ("mov", "mp4"),
    "mov": ("mov", "mov"),
    "mkv": ("matroska", "matroska"),
    "webm": ("matroska", "webm"),
}
FORMATS = AUDIO | VIDEO

CONTENT = (
    "O som e a imagem não foram alterados: o que se ouve e se vê, e o que o gravador tenha posto "
    "dentro deles, como o nome do codificador, continua na cópia."
)
DAMAGED = "O arquivo tem trechos danificados. Confira a cópia inteira antes de usar."
UNKNOWN_TRACK = "Uma faixa que o ffmpeg não reconhece ficou de fora da cópia."
LOOK_LOST = (
    "A cópia perdeu uma indicação de cor, HDR ou proporção que o formato não guardou. Compare a "
    "aparência dela com a do original."
)
_NOT_COPIED = "O ffmpeg não conseguiu copiar este arquivo. Nada foi salvo."
_BROKEN = "O arquivo está corrompido ou não é do tipo indicado pela extensão. Nada foi salvo."
_MAX_END_TAGS = 64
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
        return named if named in ("mp4", "m4v", "mov", "m4a") else "mp4"
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return "webm" if b"webm" in head[:64] else "mkv"
    if head.startswith(b"OggS"):
        return "opus" if b"OpusHead" in head[:64] and named != "ogg" else "ogg"
    if head[:4] in (b"RIFF", b"RF64", b"BW64") and head[8:12] == b"WAVE":
        return "wav"
    if head.startswith(b"fLaC") or (head.startswith(b"ID3") and named == "flac"):
        return "flac"
    if head.startswith(b"ID3") or (head[:1] == b"\xff" and head[1:2] and head[1] & 0xE6 == 0xE2):
        return "mp3"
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

    end = _sound_end(source) if kind in ("mp3", "flac") else size
    original = _probe(ffprobe, source, reader, cancel, end)
    tracks, warnings = _kept(original, kind)
    maps = [arg for track in tracks for arg in ("-map", f"0:{track['index']}")]
    extra = {"mp3": ["-id3v2_version", "0", "-write_id3v1", "0"], "wav": ["-rf64", "auto"]}
    if reader == "matroska":  # sem as somas do cabeçalho, que _blank_vorbis deixaria erradas
        extra[kind] = ["-write_crc32", "0"]
    result = _run(
        [
            *_ffmpeg(ffmpeg, source, reader, end),
            *maps,
            *("-map_metadata", "-1", "-map_metadata:s", "-1", "-map_chapters", "-1"),
            *("-c", "copy", "-fflags", "+bitexact", "-flags:v", "+bitexact"),
            *("-flags:a", "+bitexact", *extra.get(kind, []), "-n", "-f", writer, str(partial)),
        ],
        cancel,
        seconds,
    )
    if result.returncode or not partial.is_file() or not partial.stat().st_size:
        raise CleanError(_NOT_COPIED)
    if _errors(result):
        warnings.append(DAMAGED)

    hidden = _blank_vorbis(partial) if reader == "matroska" else []
    copy = _probe(ffprobe, partial, reader, cancel)
    warnings += _compare(tracks, copy)
    before = _fingerprint(_ffmpeg(ffmpeg, source, reader, end), maps, cancel, seconds)
    after = _fingerprint(_ffmpeg(ffmpeg, partial, reader), ["-map", "0"], cancel, seconds)
    if before[0] != after[0] or abs(before[1] - after[1]) > TOLERANCE:
        raise CleanError(_NOT_VERIFIED)
    removed = _removed(original, copy, tracks) + hidden
    if end < size:
        removed.append(Finding("Etiqueta no fim do arquivo", "ID3, APE ou letra"))
    return Report(
        kind,
        _tidy(removed),
        _tidy(_remaining(copy)),
        tuple(dict.fromkeys([*warnings, CONTENT])),
    )


# -- programas ----------------------------------------------------------------
def _input(source: Path, reader: str, end: int | None = None) -> list[str]:
    """``end`` faz o ffmpeg ler só até ali; sem isso, ele leva junto o que vem depois do som."""
    name, protocols = str(source), "file"
    if end is not None and end < source.stat().st_size:
        name, protocols = f"subfile,,start,0,end,{end},,:{source}", "file,subfile"
    limits = ["-protocol_whitelist", protocols, "-format_whitelist", reader, "-f", reader]
    return [*limits, "-i", name]


def _ffmpeg(ffmpeg: str, source: Path, reader: str, end: int | None = None) -> list[str]:
    quiet = ["-nostdin", "-hide_banner", "-loglevel", "error", "-nostats"]
    return [ffmpeg, *quiet, *_input(source, reader, end)]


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


def _probe(
    ffprobe: str, source: Path, reader: str, cancel: Any, end: int | None = None
) -> dict[str, Any]:
    show = ["-show_format", "-show_streams", "-show_chapters", "-of", "json"]
    args = [ffprobe, "-v", "error", *show, *_input(source, reader, end)]
    result = _run(args, cancel, PROBE_SECONDS)
    try:
        data = json.loads(result.stdout.decode("utf-8", "replace"))
    except ValueError:
        data = {}
    if result.returncode or not data.get("streams"):
        raise CleanError(_BROKEN)
    return data


def _sound_end(source: Path) -> int:
    """Onde acaba o som de um MP3 ou FLAC, antes das etiquetas ID3v1, APE e Lyrics3 do fim."""
    end = source.stat().st_size
    with source.open("rb") as stream:

        def before(back: int, amount: int) -> bytes:
            if back > end:
                return b""
            stream.seek(end - back)
            return stream.read(amount)

        # Um arquivo de verdade tem poucas etiquetas no fim; milhões delas seguidas travariam aqui.
        for _ in range(_MAX_END_TAGS):
            size = 0
            if before(128, 3) == b"TAG":
                size = 355 if before(355, 4) == b"TAG+" else 128
            elif (footer := before(32, 32)).startswith(b"APETAGEX"):
                size = max(32, int.from_bytes(footer[12:16], "little"))
                if before(size + 32, 8) == b"APETAGEX":
                    size += 32
            elif before(9, 9) == b"LYRICS200" and before(15, 6).isdigit():
                size = int(before(15, 6)) + 15
            elif before(9, 9) == b"LYRICSEND":
                start = before(min(end, 5120), 5120).rfind(b"LYRICSBEGIN")
                size = min(end, 5120) - start if start >= 0 else 0
            if not 0 < size < end:
                return end
            end -= size
    raise CleanError(_BROKEN)


# -- faixas -------------------------------------------------------------------
def _is_picture(track: dict[str, Any]) -> bool:
    """Capa ou miniatura, que o ffmpeg apresenta como se fosse vídeo."""
    marks = track.get("disposition", {})
    return bool(marks.get("attached_pic") or marks.get("timed_thumbnails"))


def _kept(data: dict[str, Any], kind: str) -> tuple[list[dict[str, Any]], list[str]]:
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
    if kind in AUDIO and types != {"audio"}:
        raise CleanError(
            f"Este arquivo {kind.upper()} tem imagem ou legenda, e não só som. Nada foi salvo."
        )
    return kept, warnings


def _blank_vorbis(partial: Path) -> list[Finding]:
    """No MKV e no WebM, o ffmpeg mantém os textos do cabeçalho do som Vorbis: aqui são apagados."""
    found = []
    with partial.open("r+b") as stream:
        head = stream.read(HEADER_BYTES)
        for match in re.finditer(rb"\x03vorbis", head):
            for start, end in _vorbis_comments(head, match.end()):
                name, equal, value = head[start:end].partition(b"=")
                if equal and value.strip():
                    text = value.decode("utf-8", "replace")
                    found.append(_describe(name.decode("utf-8", "replace"), text))
                    stream.seek(end - len(value))
                    stream.write(b" " * len(value))
    return found


def _vorbis_comments(head: bytes, place: int) -> list[tuple[int, int]]:
    """Início e fim de cada texto; para no primeiro que não couber no que foi lido."""

    def number() -> int:
        nonlocal place
        place += 4
        return int.from_bytes(head[place - 4 : place], "little")

    vendor = number()  # tamanho do nome do codificador, que fica
    place += vendor
    spans: list[tuple[int, int]] = []
    for _ in range(number()):
        size = number()
        if place + size >= len(head):
            break
        spans.append((place, place + size))
        place += size
    return spans


# -- conferência --------------------------------------------------------------
_SAME = ("codec_type", "codec_name", "width", "height", "pix_fmt", "sample_rate", "channels")
_LOOK = ("color_range", "color_space", "color_transfer", "color_primaries", "sample_aspect_ratio")


def _compare(tracks: list[dict[str, Any]], copy: dict[str, Any]) -> list[str]:
    """Confere as características de cada faixa e avisa se alguma indicação de cor se perdeu."""
    copied = copy["streams"]
    if len(copied) != len(tracks) or copy.get("chapters"):
        raise CleanError(_NOT_VERIFIED)
    lost = False
    for old, new in zip(tracks, copied, strict=True):
        if any(old.get(key) != new.get(key) for key in _SAME) or _rotation(old) != _rotation(new):
            raise CleanError(_NOT_VERIFIED)
        if abs(_offset(old, tracks) - _offset(new, copied)) > TOLERANCE:
            raise CleanError(_NOT_VERIFIED)
        lost |= any(old.get(key) != new.get(key) for key in _LOOK)
        lost |= bool(_extras(old) - _extras(new))
    return [LOOK_LOST] if lost else []


def _offset(track: dict[str, Any], tracks: list[dict[str, Any]]) -> float:
    """Atraso em relação à primeira faixa: se mudasse, som e imagem sairiam de sincronia."""
    start, first = (
        re.fullmatch(r"-?[\d.]+", item.get("start_time", "")) for item in (track, tracks[0])
    )
    return float(start[0]) - float(first[0]) if start and first else 0.0


def _extras(track: dict[str, Any]) -> set[str]:
    return {item.get("side_data_type", "") for item in track.get("side_data_list", [])}


def _fingerprint(
    command: list[str], maps: list[str], cancel: Any, seconds: float
) -> tuple[list[tuple[str, str]], float]:
    """SHA-256 dos dados de cada faixa, na ordem, e a duração do que foi lido."""
    output = ["-c", "copy", "-f", "streamhash", "-hash", "sha256", "-progress", "pipe:2", "-"]
    result = _run([*command, *maps, *output], cancel, seconds)
    hashes = _HASH.findall(result.stdout.decode("ascii", "replace"))
    times = re.findall(r"^out_time_us=(\d+)", result.stderr, re.MULTILINE)
    if result.returncode or len(hashes) != len(result.stdout.split()) or not hashes or not times:
        raise CleanError(_NOT_VERIFIED)
    return hashes, int(times[-1]) / 1_000_000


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
