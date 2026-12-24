"""Redução de ruído em arquivos de áudio e vídeo (sem Qt).

O caminho tem três passos: ``extract`` tira o som para um arquivo cru, ``clean`` o trata e
``export`` mistura os dois na intensidade escolhida e grava o resultado. Os dois arquivos crus ficam
na pasta recebida: mudar a intensidade só repete o último passo. Quem chama apaga a pasta.

As funções bloqueiam: chame fora da thread da interface.
"""

from __future__ import annotations

import contextlib
import math
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from featherbox_kit import media

from . import dsp

MAX_SECONDS = 3 * 3600
MAX_CHANNELS = 8
SAMPLE_SECONDS = 15  # trecho sugerido para ouvir antes
MAX_SAMPLE_SECONDS = 30
_SAMPLE = 4  # bytes de um float32
_RAW = ("-f", "f32le")


class NoiseError(Exception):
    """Falha na redução de ruído. A mensagem pode ser mostrada ao usuário."""


class Cancelled(NoiseError):
    """Encerrado a pedido do usuário."""


@dataclass
class Status:
    stage: str = ""
    fraction: float = 0.0


@dataclass(frozen=True)
class Audio:
    """Som extraído: float32 intercalado a 48 kHz. A amostra 0 é o início da faixa de som."""

    path: Path
    channels: int
    samples: int  # por canal
    stream: media.Stream
    info: media.Info
    excerpt: bool = False  # só um trecho, para ouvir: não pode voltar ao vídeo


@contextlib.contextmanager
def _readable_errors() -> Iterator[None]:
    try:
        yield
    except media.MediaCancelled as error:
        raise Cancelled(str(error)) from None
    except media.MediaError as error:
        raise NoiseError(str(error)) from error


def _progress(status: Status, stage: str) -> Callable[[float], None]:
    status.stage, status.fraction = stage, 0.0

    def update(fraction: float) -> None:
        status.fraction = fraction

    return update


# -- extração -----------------------------------------------------------------
def read_info(
    source: Path, *, tools: media.Tools | None = None, cancel: threading.Event | None = None
) -> media.Info:
    """Faixas e duração, sem decodificar. ``NoiseError`` se não houver som."""
    with _readable_errors():
        info = media.probe(tools or media.find_tools(), source, cancel)
    if not info.audios:
        raise NoiseError("O arquivo não tem som para tratar.")
    return info


def extract(
    source: Path,
    folder: Path,
    *,
    track: int = 0,
    start: float = 0.0,
    seconds: float | None = None,
    tools: media.Tools | None = None,
    status: Status | None = None,
    cancel: threading.Event | None = None,
) -> Audio:
    """Tira a faixa de som ``track`` (a partir de 0) para um arquivo cru em ``folder``.

    Com ``seconds``, tira só o trecho que começa em ``start``, para ouvir antes de tratar tudo.
    """
    status = status or Status()
    update = _progress(status, "Extraindo o som")
    with _readable_errors():
        tools = tools or media.find_tools()
        info = read_info(source, tools=tools, cancel=cancel)
        stream = _choose(info, track)
        length = _length(info, start, seconds)
        needed = int(length * dsp.RATE) * stream.channels * _SAMPLE
        media.check_space(folder, 3 * needed)  # original, tratado e mistura
        path = Path(folder).resolve() / "original.f32"
        # Buracos na faixa viram silêncio, para o som não se adiantar depois deles.
        filters = f"asetpts=PTS-STARTPTS,aresample={dsp.RATE}:async=1:first_pts=0"
        if seconds is not None:
            filters += f",atrim=start={start:.6f}:duration={length:.6f}"
        arguments = [
            *media.input_arguments(info.path),
            *("-map", f"0:a:{track}", "-af", filters, "-ar", str(dsp.RATE)),
            # O arquivo pode mentir a duração: sem isto, um buraco falso encheria o disco.
            *("-t", str(MAX_SECONDS + 1), "-c:a", "pcm_f32le", *_RAW, str(path)),
        ]
        try:
            media.run(tools, arguments, total=length, on_progress=update, cancel=cancel)
            samples = path.stat().st_size // (_SAMPLE * stream.channels)
            if not samples:
                raise NoiseError("Não há som nesta faixa ou neste trecho.")
            _check_length(samples / dsp.RATE)
            media.check_space(folder, 2 * path.stat().st_size)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
    return Audio(path, stream.channels, samples, stream, info, seconds is not None)


def _choose(info: media.Info, track: int) -> media.Stream:
    if not 0 <= track < len(info.audios):
        raise NoiseError(f"Não há faixa de som {track + 1}: o arquivo tem {len(info.audios)}.")
    stream = info.audios[track]
    if stream.channels > MAX_CHANNELS:
        raise NoiseError(
            f"O som tem {stream.channels} canais, e o limite é {MAX_CHANNELS}. Converta-o para "
            "estéreo antes."
        )
    if stream.channels < 1 or stream.sample_rate < 1:
        raise NoiseError("A faixa de som está corrompida ou é de um tipo não aceito.")
    return stream


def _length(info: media.Info, start: float, seconds: float | None) -> float:
    if seconds is None:
        if start:
            raise ValueError("o início só vale com a duração do trecho")
        _check_length(info.duration)
        return info.duration
    if not (math.isfinite(start) and math.isfinite(seconds)) or start < 0 or seconds <= 0:
        raise NoiseError("O trecho escolhido não é válido.")
    if start >= info.duration:
        raise NoiseError(
            f"O trecho começa depois do final do arquivo ({media.format_time(info.duration)})."
        )
    return min(seconds, MAX_SAMPLE_SECONDS, info.duration - start)


def _check_length(seconds: float) -> None:
    if seconds > MAX_SECONDS:
        raise NoiseError(
            f"O som tem mais de {MAX_SECONDS // 3600} horas, e esse é o limite. Divida o arquivo "
            "em partes menores."
        )
