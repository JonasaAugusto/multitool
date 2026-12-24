"""Corte de um trecho de vídeo (sem Qt).

Os instantes são em segundos, desde o começo do arquivo. As funções bloqueiam: chame fora da thread
da interface.
"""

from __future__ import annotations

import contextlib
import math
import threading
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

from featherbox_kit import media

_USE_EXACT = "Use o corte exato."

# Extensão: parte do nome do contêiner na leitura e formato de gravação.
_COPY = {
    ".mp4": ("mp4", "mp4"),
    ".m4v": ("mp4", "mp4"),
    ".mov": ("mov", "mov"),
    ".mkv": ("matroska", "matroska"),
    ".webm": ("webm", "webm"),
    ".ts": ("mpegts", "mpegts"),
    ".mts": ("mpegts", "mpegts"),
    ".m2ts": ("mpegts", "mpegts"),
}


class CutError(Exception):
    """Falha no corte. A mensagem pode ser mostrada ao usuário."""


class Cancelled(CutError):
    """Encerrado a pedido do usuário."""


@dataclass(frozen=True)
class Source:
    info: media.Info
    keyframes: tuple[float, ...]
    copy_problem: str  # vazio quando dá para cortar sem recodificar
    times: tuple[float, ...] = ()  # instante de cada pacote de vídeo, na ordem do arquivo


@contextlib.contextmanager
def _readable_errors() -> Iterator[None]:
    try:
        yield
    except media.MediaCancelled as error:
        raise Cancelled(str(error)) from None
    except media.MediaError as error:
        raise CutError(str(error)) from error


# -- leitura ------------------------------------------------------------------
def open_source(
    path: Path, *, tools: media.Tools | None = None, cancel: threading.Event | None = None
) -> Source:
    """Lê as faixas e os quadros-chave. Percorre o arquivo inteiro, sem decodificar."""
    with _readable_errors():
        tools = tools or media.find_tools()
        info = media.probe(tools, path, cancel)
        if info.video is None:
            raise CutError("O arquivo não tem vídeo para cortar.")
        return _source(info, media.packets(tools, info.path, info.video, cancel))


def _source(info: media.Info, packets: Sequence[tuple[float | None, str]]) -> Source:
    reader, _ = _COPY.get(info.path.suffix.lower(), ("", ""))
    if not reader or reader not in info.container.split(","):
        return Source(info, (), f"Este formato não permite cortar sem recodificar. {_USE_EXACT}")
    if not packets or any(time is None for time, _ in packets):
        return Source(info, (), f"O arquivo não informa o instante dos quadros. {_USE_EXACT}")
    # "D" marca o que uma lista de edição esconde: não é ponto de corte nem parte do trecho.
    shown = [time - info.start for time, flags in packets if "D" not in flags]
    keyframes = sorted(t - info.start for t, flags in packets if "K" in flags and "D" not in flags)
    if not keyframes:
        return Source(info, (), f"O vídeo não tem quadros-chave utilizáveis. {_USE_EXACT}")
    first = min(shown)
    times = []
    for time, flags in packets:
        time -= info.start
        times.append(math.inf if "D" in flags and time >= first else time)
    return Source(info, tuple(keyframes), "", tuple(times))
