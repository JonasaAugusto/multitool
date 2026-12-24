"""Decodificação de áudio ou vídeo pelo ffmpeg (programa externo), direto para a memória."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from featherbox.core.media import INPUT_LIMITS
from featherbox.tools.transcricao.system import NO_WINDOW

SAMPLE_RATE = 16000
_PART = 32 * 1024 * 1024  # blocos deste tamanho voltam ao sistema assim que são soltos
EXTENSIONS = (
    "mp3",
    "wav",
    "flac",
    "ogg",
    "opus",
    "m4a",
    "aac",
    "wma",
    "aiff",
    "amr",
    "mp4",
    "mkv",
    "avi",
    "mov",
    "webm",
    "wmv",
    "flv",
    "m4v",
    "mpg",
    "mpeg",
    "ts",
    "3gp",
)


class AudioError(Exception):
    pass


def command(ffmpeg: str, source: Path) -> list[str]:
    return [
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        *INPUT_LIMITS,
        "-i",
        str(source.resolve()),
        "-map",
        "0:a:0",
        "-ac",
        "1",
        "-ar",
        str(SAMPLE_RATE),
        "-f",
        "f32le",
        "pipe:1",
    ]


def decode(ffmpeg: str, source: Path):
    """Devolve o áudio como numpy float32 mono em 16 kHz."""
    import numpy as np

    if not source.is_file():
        raise AudioError("O arquivo não existe mais.")
    # Duas horas de áudio são 460 MB: a saída é lida em partes grandes, soltas uma a uma enquanto
    # são copiadas, para que nunca existam duas cópias inteiras na memória.
    parts: list[bytes | None] = []
    with (
        tempfile.TemporaryFile() as errors,
        subprocess.Popen(
            command(ffmpeg, source),
            stdout=subprocess.PIPE,
            stderr=errors,
            creationflags=NO_WINDOW,
        ) as process,
    ):
        while part := process.stdout.read(_PART):
            parts.append(part)
        process.wait()
        errors.seek(0)
        detail = errors.read(100_000).decode("utf-8", "replace")
    if process.returncode != 0:
        if "matches no streams" in detail:
            raise AudioError("O arquivo não tem faixa de áudio.")
        raise AudioError("O ffmpeg não conseguiu ler o arquivo. Ele pode estar corrompido.")
    samples = np.empty(sum(map(len, parts)) // 4, dtype=np.float32)
    if samples.size == 0:
        raise AudioError("O arquivo não tem áudio.")
    target = memoryview(samples).cast("B")
    for index, part in enumerate(parts):
        parts[index] = None
        start = index * _PART
        count = min(_PART, len(target) - start)
        target[start : start + count] = memoryview(part)[:count]
        # Por trecho: no vetor inteiro, a limpeza criaria temporários do tamanho dele.
        np.nan_to_num(samples[start // 4 : (start + count) // 4], copy=False)
    return samples
