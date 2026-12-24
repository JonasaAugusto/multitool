"""Motor falso, sem modelo: cada ``load_*`` tem a assinatura de ``Model.load``.

São funções de módulo para que possam ser passadas a outro processo.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from ..engine import EngineError, Layout

if TYPE_CHECKING:
    from numpy import ndarray

LAYOUT = Layout(segment=4_096, step=2_048, fade=512)
GAINS = (1.0, 0.25, 0.75, 0.5)  # ganho de cada bloco em load_varying, em ciclo


class FakeEngine:
    def __init__(self, gains: tuple[float, ...], fails: bool = False) -> None:
        self.layout = LAYOUT
        self.calls = 0
        self._gains = gains
        self._fails = fails

    def vocals(self, block: ndarray) -> ndarray:
        if block.shape != (2, self.layout.segment) or block.dtype != "float32":
            raise AssertionError(f"bloco fora do contrato: {block.shape}, {block.dtype}")
        if self._fails:
            raise EngineError("O motor falso falhou de propósito.")
        gain = self._gains[self.calls % len(self._gains)]
        self.calls += 1
        return block * gain


def load_same(_path: Path) -> FakeEngine:
    """Devolve o bloco igual."""
    return FakeEngine((1.0,))


def load_half(_path: Path) -> FakeEngine:
    """Devolve metade do volume."""
    return FakeEngine((0.5,))


def load_varying(_path: Path) -> FakeEngine:
    """Um ganho diferente por bloco: uma emenda malfeita aparece como degrau."""
    return FakeEngine(GAINS)


def load_failing(_path: Path) -> FakeEngine:
    """Falha ao separar."""
    return FakeEngine((1.0,), fails=True)
