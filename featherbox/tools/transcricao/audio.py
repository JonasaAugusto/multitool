"""Decodificação de áudio ou vídeo pelo ffmpeg (programa externo), direto para a memória."""

from __future__ import annotations

import subprocess
from pathlib import Path

from featherbox.tools.transcricao.system import NO_WINDOW

SAMPLE_RATE = 16000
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
        # Só arquivos locais: uma lista de reprodução disfarçada não acessa a rede.
        "-protocol_whitelist",
        "file,pipe",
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
    result = subprocess.run(command(ffmpeg, source), capture_output=True, creationflags=NO_WINDOW)
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace")
        if "matches no streams" in detail:
            raise AudioError("O arquivo não tem faixa de áudio.")
        raise AudioError("O ffmpeg não conseguiu ler o arquivo. Ele pode estar corrompido.")
    samples = np.frombuffer(result.stdout, dtype=np.float32)
    if samples.size == 0:
        raise AudioError("O arquivo não tem áudio.")
    return np.nan_to_num(samples)
