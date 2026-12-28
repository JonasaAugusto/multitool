"""Áudio e vídeo pelo ffmpeg, um programa externo instalado pelo usuário (sem Qt)."""

from __future__ import annotations

import re
import threading
from collections.abc import Callable, Sequence
from pathlib import Path

from featherbox_kit.h264 import hardware_arguments
from featherbox_kit.media import input_arguments
from featherbox_kit.programs import (
    ProgramCancelled,
    ProgramError,
    ProgramResult,
    find_program,
    is_script,
    run_program,
)

from .formats import AUDIO_OUT, ConversionError

INSTALL_FFMPEG = "winget install --id Gyan.FFmpeg -e"

_AUDIO_BITRATE = {
    "mp3": ("libmp3lame", ("256k", "160k", "96k")),
    "m4a": ("aac", ("256k", "160k", "96k")),
    "aac": ("aac", ("256k", "160k", "96k")),
    "opus": ("libopus", ("160k", "96k", "48k")),
}
_VORBIS_QUALITY = ("6", "4", "1")
_H264_CRF = ("20", "26", "31")
H264_TARGETS = ("mp4", "mkv", "mov")  # os que saem em H.264, e podem ser feitos na placa de vídeo
_VP9_CRF = ("30", "36", "43")
_MPEG4_Q = ("3", "6", "10")
_VIDEO_AUDIO = ("192k", "128k", "96k")
_GIF_FPS = (15, 12, 8)
_LEVELS = {"alta": 0, "media": 1, "baixa": 2}
# Linhas que -progress escreve no stderr, no meio das mensagens de erro.
_PROGRESS = re.compile(
    r"(frame|fps|stream_\d+_\d+_\w+|bitrate|total_size|out_time|out_time_us|out_time_ms"
    r"|dup_frames|drop_frames|speed|progress)=\s*(\S*)\s*"
)


class Cancelled(ConversionError):
    pass


def _execute(
    args: Sequence[str],
    cancel: threading.Event | None,
    *,
    on_line: Callable[[str], None] | None = None,
    timeout: float | None = None,
) -> ProgramResult:
    """run_program com os erros da ferramenta; um script no lugar do programa é recusado."""
    if is_script(args[0]):
        raise ConversionError(
            f"{Path(args[0]).name} é um script, não o programa. Áudio e vídeo precisam do ffmpeg "
            f"e do ffprobe executáveis (.exe). Instale com: {INSTALL_FFMPEG}"
        )
    try:
        return run_program(args, on_line=on_line, cancel=cancel, timeout=timeout)
    except ProgramCancelled:
        raise Cancelled("Conversão cancelada.") from None


def _scale(max_side: int) -> str:
    """Reduz o maior lado até max_side (nunca amplia) e garante dimensões pares."""
    if max_side:
        return (
            f"scale=w='if(gte(iw,ih),min(iw,{max_side}),-2)'"
            f":h='if(gte(iw,ih),-2,min(ih,{max_side}))',"
            "scale=trunc(iw/2)*2:trunc(ih/2)*2"
        )
    return "scale=trunc(iw/2)*2:trunc(ih/2)*2"


def output_arguments(target: str, quality: str, max_side: int = 0, encoder: str = "") -> list[str]:
    """``encoder`` é o codificador da placa de vídeo (de ``h264.choose``); vazio, o libx264."""
    level = _LEVELS[quality]
    if target in AUDIO_OUT:
        args = ["-map", "0:a:0", "-vn", "-sn"]
        if target == "wav":
            return [*args, "-c:a", "pcm_s16le"]
        if target == "flac":
            return [*args, "-c:a", "flac", "-compression_level", "8"]
        if target == "ogg":
            return [*args, "-c:a", "libvorbis", "-q:a", _VORBIS_QUALITY[level]]
        codec, rates = _AUDIO_BITRATE[target]
        return [*args, "-c:a", codec, "-b:a", rates[level]]
    if target == "gif":
        side = max_side or 640
        graph = (
            f"[0:v:0]fps={_GIF_FPS[level]},"
            f"scale=w='if(gte(iw,ih),min(iw,{side}),-2)':h='if(gte(iw,ih),-2,min(ih,{side}))'"
            ":flags=lanczos,split[a][b];[a]palettegen[p];[b][p]paletteuse[v]"
        )
        return ["-filter_complex", graph, "-map", "[v]", "-an", "-loop", "0"]
    base = ["-map", "0:v:0", "-map", "0:a?", "-sn", "-dn", "-vf", _scale(max_side)]
    rate = _VIDEO_AUDIO[level]
    if target == "webm":
        return [
            *base,
            "-c:v",
            "libvpx-vp9",
            "-crf",
            _VP9_CRF[level],
            "-b:v",
            "0",
            "-row-mt",
            "1",
            "-cpu-used",
            "2",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "libopus",
            "-b:a",
            rate,
        ]
    if target == "avi":
        return [*base, "-c:v", "mpeg4", "-q:v", _MPEG4_Q[level], "-c:a", "libmp3lame", "-b:a", rate]
    if target in H264_TARGETS:
        extra = ["-movflags", "+faststart"] if target != "mkv" else []
        video = ["-c:v", "libx264", "-preset", "medium", "-crf", _H264_CRF[level]]
        if encoder:
            video = hardware_arguments(encoder, int(_H264_CRF[level]))
        return [
            *base,
            *video,
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            rate,
            *extra,
        ]
    raise ConversionError(f"Formato de saída não suportado: {target}")


def command(
    ffmpeg: str,
    source: Path,
    destination: Path,
    target: str,
    quality: str,
    max_side: int = 0,
    encoder: str = "",
) -> list[str]:
    return [
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostats",
        "-y",
        *input_arguments(source),
        *output_arguments(target, quality, max_side, encoder),
        "-progress",
        "pipe:2",
        str(destination),
    ]


def duration(ffmpeg: str, source: Path, cancel: threading.Event | None = None) -> float:
    """Duração em segundos, pelo ffprobe ao lado do ffmpeg; 0 se desconhecida."""
    probe = Path(ffmpeg).with_name(Path(ffmpeg).name.replace("ffmpeg", "ffprobe"))
    program = str(probe) if probe.is_file() else find_program("ffprobe")
    if not program:
        return 0.0
    args = [
        program,
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "csv=p=0",
        *input_arguments(source),
    ]
    try:
        result = _execute(args, cancel, timeout=60)
        return max(0.0, float(result.stdout.decode("ascii", "replace").strip()))
    except (ProgramError, ValueError):
        return 0.0


def run(
    ffmpeg: str,
    source: Path,
    destination: Path,
    target: str,
    quality: str,
    max_side: int,
    cancel: threading.Event,
    on_progress: Callable[[float], None],
    encoder: str = "",
) -> None:
    """Converte num processo do ffmpeg, acompanhando o andamento. Bloqueia.

    Um destino que já existe é substituído. Em erro, o que foi gravado pode não prestar.
    """
    args = command(ffmpeg, source, destination, target, quality, max_side, encoder)
    total = duration(ffmpeg, source, cancel)

    def follow(line: str) -> None:
        match = _PROGRESS.fullmatch(line)
        if match and match[1] == "out_time_us" and total and match[2].isdigit():
            on_progress(min(0.99, int(match[2]) / 1_000_000 / total))

    try:
        result = _execute(args, cancel, on_line=follow)
    except ProgramError as error:
        raise ConversionError(f"{error} Reinstale o ffmpeg com: {INSTALL_FFMPEG}") from error
    if result.returncode != 0 or not destination.is_file() or not destination.stat().st_size:
        lines = (line for line in result.stderr.splitlines() if not _PROGRESS.fullmatch(line))
        raise ConversionError(_explain("\n".join(lines)))
    on_progress(1.0)


def _explain(log: str) -> str:
    if "matches no streams" in log:
        return "O arquivo não tem a faixa de áudio ou vídeo necessária para este formato."
    if "Unknown encoder" in log:
        return "O ffmpeg instalado não tem o codificador necessário (use a versão completa)."
    if any(
        text in log for text in ("Invalid data found", "moov atom not found", "not on whitelist")
    ):
        return "O arquivo está corrompido ou não é do tipo indicado pela extensão."
    if "No space left" in log:
        return "Não há espaço em disco suficiente."
    lines = [line for line in log.splitlines() if line.strip()]
    return "O ffmpeg falhou: " + (lines[-1][:200] if lines else "sem detalhes.")
