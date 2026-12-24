"""Contrato do motor de separação. O resto da ferramenta só conhece o que está aqui.

Áudio em memória é sempre ``float32``, ``(2, amostras)``, a 44,1 kHz.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from numpy import ndarray

RATE = 44_100


class EngineError(Exception):
    """Mensagem em português, pronta para mostrar ao usuário."""


@dataclass(frozen=True)
class Layout:
    """Como o motor quer receber a música. Medidas em amostras."""

    segment: int  # quanto o modelo recebe por vez
    step: int  # distância entre o começo de um bloco e o do seguinte
    fade: int  # rampa de cada ponta do bloco, usada na emenda
    normalize: bool = False  # pela média e pelo desvio da música inteira

    def __post_init__(self) -> None:
        if not 0 < self.step <= self.segment:
            raise ValueError("o passo precisa ser maior que zero e caber no bloco")
        if not 0 <= self.fade <= self.segment // 2:
            raise ValueError("a rampa precisa caber em metade do bloco")


class Engine(Protocol):
    layout: Layout

    def vocals(self, block: ndarray) -> ndarray:
        """Recebe ``(2, segment)`` e devolve só a voz, no mesmo formato."""
        ...
