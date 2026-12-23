"""Áudio e vídeo pelo ffmpeg, um programa externo instalado pelo usuário (sem Qt).

O arquivo recebido pode ser hostil: toda entrada passa por ``input_arguments``, que só deixa o
ffmpeg abrir aquele arquivo. As funções bloqueiam: chame fora da thread da interface.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from .programs import (
    ProgramCancelled,
    ProgramError,
    ProgramResult,
    find_program,
    is_script,
    run_program,
)

INSTALL_FFMPEG = "winget install --id Gyan.FFmpeg -e"
_QUERY_SECONDS = 60


class MediaError(Exception):
    """Falha ao ler ou processar mídia. A mensagem pode ser mostrada ao usuário."""


class MediaCancelled(MediaError):
    """Encerrado a pedido do usuário."""


@dataclass(frozen=True)
class Tools:
    ffmpeg: str
    ffprobe: str


# -- programas ----------------------------------------------------------------
def find_tools() -> Tools:
    """Acha o ffmpeg e o ffprobe, de preferência na mesma pasta, para serem da mesma versão."""
    ffmpeg = find_program("ffmpeg")
    ffprobe = None
    if ffmpeg:
        beside = Path(ffmpeg).with_name("ffprobe" + Path(ffmpeg).suffix)
        ffprobe = str(beside) if beside.is_file() else find_program("ffprobe")
    if not ffmpeg or not ffprobe or is_script(ffmpeg) or is_script(ffprobe):
        raise MediaError(
            "Para trabalhar com áudio e vídeo é preciso ter o ffmpeg e o ffprobe neste "
            f"computador. Instale com: {INSTALL_FFMPEG}"
        )
    return Tools(ffmpeg, ffprobe)


def has_filter(tools: Tools, name: str) -> bool:
    """Se o ffmpeg instalado traz o filtro ``name``; nem toda versão traz todos."""
    result = _execute([tools.ffmpeg, "-hide_banner", "-filters"], None, timeout=_QUERY_SECONDS)
    # Cada linha: marcas, nome e o que entra e sai, como " T.. scale  V->V  Resize...".
    found = re.findall(
        r"^\s*\S+\s+(\S+)\s+\S+->\S+", result.stdout.decode("utf-8", "replace"), re.M
    )
    return name in found


def _execute(
    args: Sequence[str],
    cancel: threading.Event | None,
    *,
    on_line: Callable[[str], None] | None = None,
    timeout: float | None = None,
    cwd: Path | None = None,
) -> ProgramResult:
    try:
        return run_program(args, on_line=on_line, cancel=cancel, timeout=timeout, cwd=cwd)
    except ProgramCancelled:
        raise MediaCancelled("Operação cancelada.") from None
    except ProgramError as error:
        raise MediaError(str(error)) from error
