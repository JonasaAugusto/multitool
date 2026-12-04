"""Áudio e vídeo pelo ffmpeg, um programa externo instalado pelo usuário (sem Qt)."""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path

from featherbox.tools.conversor.formats import AUDIO_OUT, ConversionError

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
INSTALL_FFMPEG = "winget install --id Gyan.FFmpeg -e"

_AUDIO_BITRATE = {
    "mp3": ("libmp3lame", ("256k", "160k", "96k")),
    "m4a": ("aac", ("256k", "160k", "96k")),
    "aac": ("aac", ("256k", "160k", "96k")),
    "opus": ("libopus", ("160k", "96k", "48k")),
}
_VORBIS_QUALITY = ("6", "4", "1")
_H264_CRF = ("20", "26", "31")
_VP9_CRF = ("30", "36", "43")
_MPEG4_Q = ("3", "6", "10")
_VIDEO_AUDIO = ("192k", "128k", "96k")
_GIF_FPS = (15, 12, 8)
_LEVELS = {"alta": 0, "media": 1, "baixa": 2}


class Cancelled(ConversionError):
    pass


def find_program(name: str, env: Mapping[str, str] | None = None) -> str | None:
    """Procura no PATH e no atalho do winget (o PATH do app pode ser anterior à instalação)."""
    env = os.environ if env is None else env
    # No Windows, which(nome) também olha a pasta atual: aqui só valem entradas absolutas do PATH.
    for folder in env.get("PATH", "").split(os.pathsep):
        if Path(folder).is_absolute() and (found := shutil.which(os.path.join(folder, name))):
            return found
    local = env.get("LOCALAPPDATA")
    if local:
        link = Path(local) / "Microsoft" / "WinGet" / "Links" / f"{name}.exe"
        if link.is_file():
            return str(link)
    return None


def _scale(max_side: int) -> str:
    """Reduz o maior lado até max_side (nunca amplia) e garante dimensões pares."""
    if max_side:
        return (
            f"scale=w='if(gte(iw,ih),min(iw,{max_side}),-2)'"
            f":h='if(gte(iw,ih),-2,min(ih,{max_side}))',"
            "scale=trunc(iw/2)*2:trunc(ih/2)*2"
        )
    return "scale=trunc(iw/2)*2:trunc(ih/2)*2"


def output_arguments(target: str, quality: str, max_side: int = 0) -> list[str]:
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
    if target in ("mp4", "mkv", "mov"):
        extra = ["-movflags", "+faststart"] if target != "mkv" else []
        return [
            *base,
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            _H264_CRF[level],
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
    ffmpeg: str, source: Path, destination: Path, target: str, quality: str, max_side: int = 0
) -> list[str]:
    return [
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostats",
        "-y",
        # Só arquivos locais: uma lista de reprodução disfarçada não acessa a rede.
        "-protocol_whitelist",
        "file,pipe",
        "-i",
        str(source.resolve()),
        *output_arguments(target, quality, max_side),
        "-progress",
        "pipe:1",
        str(destination),
    ]


def duration(ffmpeg: str, source: Path) -> float:
    """Duração em segundos, pelo ffprobe ao lado do ffmpeg; 0 se desconhecida."""
    probe = Path(ffmpeg).with_name(Path(ffmpeg).name.replace("ffmpeg", "ffprobe"))
    program = str(probe) if probe.is_file() else find_program("ffprobe")
    if not program:
        return 0.0
    try:
        result = subprocess.run(
            [
                program,
                "-v",
                "error",
                "-protocol_whitelist",
                "file,pipe",
                "-show_entries",
                "format=duration",
                "-of",
                "csv=p=0",
                str(source.resolve()),
            ],
            capture_output=True,
            text=True,
            timeout=60,
            creationflags=NO_WINDOW,
        )
        return max(0.0, float(result.stdout.strip()))
    except (OSError, ValueError, subprocess.SubprocessError):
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
) -> None:
    """Converte num processo do ffmpeg, acompanhando o andamento. Bloqueia."""
    total = duration(ffmpeg, source)
    log = destination.with_name("ffmpeg.log")
    with log.open("wb") as errors:
        process = subprocess.Popen(
            command(ffmpeg, source, destination, target, quality, max_side),
            stdout=subprocess.PIPE,
            stderr=errors,
            creationflags=NO_WINDOW,
        )

        def follow() -> None:
            for line in process.stdout:
                key, _, value = line.decode("ascii", "replace").strip().partition("=")
                if key == "out_time_us" and total and value.isdigit():
                    on_progress(min(0.99, int(value) / 1_000_000 / total))

        reader = threading.Thread(target=follow, daemon=True)
        reader.start()
        try:
            while process.poll() is None:
                if cancel.is_set():
                    raise Cancelled("Conversão cancelada.")
                time.sleep(0.1)
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()
            reader.join(timeout=5)
            process.stdout.close()
    if process.returncode != 0 or not destination.is_file() or not destination.stat().st_size:
        raise ConversionError(_explain(log.read_text("utf-8", "replace")))
    log.unlink(missing_ok=True)
    on_progress(1.0)


def _explain(log: str) -> str:
    if "matches no streams" in log:
        return "O arquivo não tem a faixa de áudio ou vídeo necessária para este formato."
    if "Unknown encoder" in log:
        return "O ffmpeg instalado não tem o codificador necessário (use a versão completa)."
    if "Invalid data found" in log or "moov atom not found" in log:
        return "O arquivo está corrompido ou não é do tipo indicado pela extensão."
    if "No space left" in log:
        return "Não há espaço em disco suficiente."
    lines = [line for line in log.splitlines() if line.strip()]
    return "O ffmpeg falhou: " + (lines[-1][:200] if lines else "sem detalhes.")
