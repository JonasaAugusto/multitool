"""Separa a música em blocos sobrepostos e emenda os resultados, sem guardar a música na memória.

Mesma conta da função ``demix`` de ZFTurbo/Music-Source-Separation-Training, aqui em fluxo: só o
trecho que o próximo bloco ainda pode mudar fica na memória.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from .engine import Engine, EngineError, Layout

if TYPE_CHECKING:
    from numpy import ndarray

Read = Callable[[int, int], "ndarray"]  # (início, quantidade) -> (2, quantidade)
Write = Callable[["ndarray"], None]  # pedaços em ordem
Report = Callable[[int, int], None]  # (blocos prontos, total)


def count(samples: int, layout: Layout) -> int:
    """Quantos blocos o motor vai receber."""
    if samples < 0:
        raise ValueError("a quantidade de amostras não pode ser negativa")
    return -(-(samples + 2 * _border(samples, layout)) // layout.step)


def separate(read: Read, write: Write, samples: int, engine: Engine, report: Report) -> None:
    """Passa a música pelo motor e entrega a voz com o mesmo número de amostras.

    ``report`` é chamado com zero antes do primeiro bloco e depois de cada bloco já gravado.
    """
    import numpy as np

    layout = engine.layout
    segment, step = layout.segment, layout.step
    total = count(samples, layout)
    if total == 0:
        return
    border = _border(samples, layout)
    length = samples + 2 * border
    # A rampa começa em zero: sem sobreposição, sobrariam amostras sem peso nenhum.
    fade = layout.fade if segment - step >= 2 else 0
    ramp = np.linspace(0, 1, fade, dtype=np.float32)
    mixed = np.zeros((2, segment), np.float32)
    weight = np.zeros(segment, np.float32)
    report(0, total)
    for index in range(total):
        start = index * step
        size = min(segment, length - start)
        part = _read_mirrored(read, start - border, size, samples)
        voice = _checked(engine.vocals(_complete(part, segment)), segment)

        window = np.ones(segment, np.float32)
        if index > 0:
            window[:fade] = ramp
        if index < total - 1:
            window[segment - fade :] = ramp[::-1]
        mixed[:, :size] += voice[:, :size] * window[:size]
        weight[:size] += window[:size]

        # O próximo bloco começa um passo adiante: o que vem antes está pronto.
        first = max(border - start, 0)
        last = min(step, border + samples - start)
        if first < last:
            write(mixed[:, first:last] / weight[first:last])
        for buffer in (mixed, weight):
            buffer[..., : segment - step] = buffer[..., step:]
            buffer[..., segment - step :] = 0
        report(index + 1, total)


def _border(samples: int, layout: Layout) -> int:
    """Quanto a música é prolongada em cada ponta, para o começo e o fim terem contexto."""
    border = layout.segment - layout.step
    return border if samples > 2 * border else 0


def _read_mirrored(read: Read, start: int, size: int, samples: int) -> ndarray:
    """Lê um trecho que pode passar das pontas da música; o que passa é o espelho dela."""
    import numpy as np

    end = start + size
    pieces = []
    if start < 0:
        stop = min(end, 0)
        pieces.append(read(1 - stop, stop - start)[:, ::-1])
    if max(start, 0) < min(end, samples):
        pieces.append(read(max(start, 0), min(end, samples) - max(start, 0)))
    if end > samples:
        pieces.append(read(2 * samples - 1 - end, end - max(start, samples))[:, ::-1])
    return np.concatenate(pieces, axis=1, dtype=np.float32)


def _complete(part: ndarray, segment: int) -> ndarray:
    """Completa o último bloco: por espelho se passar da metade, senão por zeros."""
    import numpy as np

    size = part.shape[1]
    mode = "reflect" if size > segment // 2 else "constant"
    return np.pad(part, ((0, 0), (0, segment - size)), mode)


def _checked(voice: ndarray, segment: int) -> ndarray:
    import numpy as np

    voice = np.asarray(voice, np.float32)
    if voice.shape != (2, segment) or not np.isfinite(voice).all():
        raise EngineError("O modelo de separação de voz devolveu um resultado inválido.")
    return voice
