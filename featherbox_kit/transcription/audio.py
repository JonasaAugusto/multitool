"""Decodificação de áudio ou vídeo pelo ffmpeg (programa externo), direto para a memória."""

from __future__ import annotations

from pathlib import Path

from featherbox_kit.media import input_arguments
from featherbox_kit.programs import run_program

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
        *input_arguments(source),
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
    # Duas horas de áudio são 460 MB: a saída é guardada em partes grandes, soltas uma a uma
    # enquanto são copiadas, para que nunca existam duas cópias inteiras na memória.
    parts: list[bytearray | None] = []
    used = _PART

    def keep(block: bytes) -> None:
        nonlocal used
        while block:
            if used == _PART:
                parts.append(bytearray(_PART))
                used = 0
            piece = block[: _PART - used]
            parts[-1][used : used + len(piece)] = piece
            used += len(piece)
            block = block[len(piece) :]

    result = run_program(command(ffmpeg, source), on_output=keep)
    if result.returncode != 0:
        if "matches no streams" in result.stderr:
            raise AudioError("O arquivo não tem faixa de áudio.")
        raise AudioError("O ffmpeg não conseguiu ler o arquivo. Ele pode estar corrompido.")
    size = (len(parts) - 1) * _PART + used if parts else 0
    samples = np.empty(size // 4, dtype=np.float32)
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
