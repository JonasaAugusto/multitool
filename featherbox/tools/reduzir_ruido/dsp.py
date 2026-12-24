"""Aplica um modelo de voz quadro a quadro, por blocos, sem mudar a duração nem atrasar o som.

Janela de 960 amostras, passo de 480. O quadro é centrado: o primeiro cobre 480 amostras de silêncio
e as 480 primeiras do som, para que toda amostra receba duas janelas e a soma reconstrua o sinal.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from numpy import ndarray

    Step = Callable[[ndarray, ndarray], tuple[ndarray, ndarray]]

RATE = 48_000
DELAY = 1_920  # atraso do modelo, em amostras (40 ms)
WINDOW = 960
HOP = WINDOW // 2
BINS = HOP + 1
_BLOCK = 100 * HOP  # 1 s por leitura


def window() -> ndarray:
    """Janela Vorbis. Aplicada duas vezes, soma 1 com a vizinha, sem correção de escala."""
    import numpy as np

    phase = np.pi * (np.arange(WINDOW) + 0.5) / WINDOW
    return np.sin(np.pi / 2 * np.sin(phase) ** 2).astype(np.float32)


def enhance(
    read: Callable[[int], ndarray],
    write: Callable[[ndarray], None],
    total: int,
    step: Step,
    state: ndarray,
    on_progress: Callable[[float], None],
) -> None:
    """Trata ``total`` amostras de um canal e escreve exatamente ``total``, na mesma posição.

    ``read(n)`` devolve as próximas ``n`` amostras, no máximo 1 s por vez. ``step`` recebe um quadro
    [1, 1, 481, 2] (parte real e imaginária) e o estado, e devolve os dois no mesmo formato.
    ValueError se a leitura vier incompleta ou se o modelo devolver um valor que não é número.
    """
    import numpy as np

    shape = window()
    frame = np.zeros(WINDOW, np.float32)
    spec = np.empty((1, 1, BINS, 2), np.float32)
    tail = np.zeros(HOP, np.float32)
    # A saída só é escrita depois do meio quadro inicial e do atraso do modelo.
    skip = HOP + DELAY
    consumed = written = 0
    while written < total:
        block = np.zeros(_BLOCK, np.float32)  # zeros depois do fim empurram o resto para fora
        wanted = min(_BLOCK, total - consumed)
        if wanted:
            samples = np.asarray(read(wanted), np.float32)
            if samples.shape != (wanted,):
                raise ValueError("a leitura do áudio veio incompleta")
            samples = np.nan_to_num(samples, nan=0.0, posinf=0.0, neginf=0.0)
            block[:wanted] = np.clip(samples, -1.0, 1.0)  # um valor absurdo estragaria o estado
            consumed += wanted
        output = np.empty(_BLOCK, np.float32)
        for start in range(0, _BLOCK, HOP):
            frame[:HOP] = frame[HOP:]
            frame[HOP:] = block[start : start + HOP]
            bins = np.fft.rfft(frame * shape)
            spec[0, 0, :, 0], spec[0, 0, :, 1] = bins.real, bins.imag
            treated, state = step(spec, state)
            piece = np.fft.irfft(treated[0, 0, :, 0] + 1j * treated[0, 0, :, 1], WINDOW) * shape
            output[start : start + HOP] = tail + piece[:HOP]
            tail = piece[HOP:]
        if not np.isfinite(output).all():
            raise ValueError("o modelo devolveu valores inválidos")
        ready = output[skip:][: total - written]
        skip = max(0, skip - _BLOCK)
        if ready.size:
            write(np.clip(ready, -1.0, 1.0))
            written += ready.size
        on_progress(written / total)
