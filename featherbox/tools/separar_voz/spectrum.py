"""Espectro direto e inverso, só com numpy, na convenção de ``torch.stft`` centrado.

Espelha ``size // 2`` amostras em cada ponta, sem repetir a da borda; a janela de Hann é periódica e
há ``n // hop + 1`` quadros. A volta soma os quadros, já multiplicados pela janela, e divide pela
soma dos quadrados dela.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from .engine import EngineError

if TYPE_CHECKING:
    from numpy import ndarray

_GROUP = 64  # quadros por vez: a memória de trabalho não cresce com a duração


@dataclass(frozen=True)
class Transform:
    size: int  # pontos da transformada
    hop: int  # distância entre quadros
    hann: bool  # False: sem janela
    scale: float  # multiplica o espectro na ida e é desfeita na volta

    def __post_init__(self) -> None:
        if self.size < 4 or self.size % 2:
            raise ValueError("o tamanho da transformada precisa ser par")
        # Com quadros mais afastados, a janela quase zera na última amostra: a volta perde precisão.
        if not 0 < self.hop <= self.size // 4:
            raise ValueError("o salto precisa caber em um quarto da transformada")
        if not 0 < self.scale < float("inf"):
            raise ValueError("a escala precisa ser maior que zero")

    @property
    def bins(self) -> int:
        return self.size // 2 + 1

    def frames(self, samples: int) -> int:
        return samples // self.hop + 1


def forward(audio: ndarray, transform: Transform) -> ndarray:
    """``(2, amostras)`` -> ``complex64`` ``(2, faixas, quadros)``."""
    import numpy as np

    size, hop = transform.size, transform.hop
    audio = np.asarray(audio, np.float32)
    if audio.ndim != 2 or audio.shape[0] != 2:
        raise ValueError(f"o áudio precisa ter dois canais: {audio.shape}")
    _check_length(audio.shape[1], transform)
    frames = transform.frames(audio.shape[1])
    padded = np.pad(audio, ((0, 0), (size // 2, size // 2)), mode="reflect")
    windows = np.lib.stride_tricks.sliding_window_view(padded, size, axis=1)[:, ::hop]
    shape = _window(transform) * np.float32(transform.scale)
    spec = np.empty((2, transform.bins, frames), np.complex64)
    for start in range(0, frames, _GROUP):
        group = np.fft.rfft(windows[:, start : start + _GROUP] * shape, axis=2)
        spec[:, :, start : start + _GROUP] = group.transpose(0, 2, 1)
    return spec


def inverse(spec: ndarray, transform: Transform, samples: int) -> ndarray:
    """Desfaz ``forward`` e devolve ``float32`` ``(2, samples)``, com o mesmo número de amostras."""
    import numpy as np

    size, hop = transform.size, transform.hop
    _check_length(samples, transform)
    frames = transform.frames(samples)
    if spec.shape != (2, transform.bins, frames):
        raise ValueError(f"o espectro não corresponde a {samples} amostras: {spec.shape}")
    shape = _window(transform)
    squared = shape * shape
    shape = shape / np.float32(transform.scale)
    total = np.zeros((2, samples + size), np.float32)
    weight = np.zeros(samples + size, np.float32)
    for start in range(0, frames, _GROUP):
        group = spec[:, :, start : start + _GROUP].transpose(0, 2, 1)
        pieces = np.fft.irfft(group, size, axis=2) * shape
        for index in range(pieces.shape[1]):
            begin = (start + index) * hop
            total[:, begin : begin + size] += pieces[:, index]
            weight[begin : begin + size] += squared
    inside = slice(size // 2, size // 2 + samples)
    return (total[:, inside] / weight[inside]).astype(np.float32, copy=False)


def _window(transform: Transform) -> ndarray:
    import numpy as np

    if not transform.hann:
        return np.ones(transform.size, np.float32)
    phase = 2 * np.pi * np.arange(transform.size) / transform.size
    return (0.5 - 0.5 * np.cos(phase)).astype(np.float32)


def _check_length(samples: int, transform: Transform) -> None:
    if samples <= transform.size // 2:  # não há o que espelhar
        raise EngineError("O áudio é curto demais para separar a voz.")
