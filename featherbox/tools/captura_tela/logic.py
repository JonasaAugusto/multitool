"""Anotações do print, histórico e conta de escala, sem Qt.

As coordenadas são pixels da imagem, inteiros, com origem no canto superior esquerdo. Só
``physical_rect`` e ``compose`` conhecem a escala da tela.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

DEFAULT_COLOR = "#e5484d"
SHAPES = ("retangulo", "elipse")
MAX_ITEMS = 500
MAX_TEXT = 500
MAX_COORDINATE = 1_000_000
WIDTHS = (1, 64)
TEXT_SIZES = (8, 400)
_COLOR = re.compile(r"#[0-9a-fA-F]{6}")


class CaptureError(ValueError):
    """Erro com mensagem pronta para o usuário."""


def _check_position(*values: int) -> None:
    for value in values:
        if not isinstance(value, int):
            raise CaptureError("As coordenadas são números inteiros de pixels.")
        if abs(value) > MAX_COORDINATE:
            raise CaptureError(f"As coordenadas vão até {MAX_COORDINATE} pixels.")


def _check_color(color: str) -> None:
    if not _COLOR.fullmatch(color):
        raise CaptureError("Use a cor no formato #rrggbb.")


def _check_range(name: str, value: int, limits: tuple[int, int]) -> None:
    if not isinstance(value, int) or not limits[0] <= value <= limits[1]:
        raise CaptureError(f"{name} vai de {limits[0]} a {limits[1]}.")


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    width: int
    height: int

    def __post_init__(self) -> None:
        _check_position(self.x, self.y, self.width, self.height)
        if self.width < 1 or self.height < 1:
            raise CaptureError("A área está vazia: largura e altura começam em 1 pixel.")

    @classmethod
    def between(cls, x1: int, y1: int, x2: int, y2: int) -> Rect:
        """Área entre dois cantos opostos, em qualquer ordem."""
        return cls(min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1))

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    def clipped(self, width: int, height: int) -> Rect | None:
        """A parte dentro de uma imagem desse tamanho, ou None se não houver."""
        left, top = max(0, self.x), max(0, self.y)
        right, bottom = min(width, self.right), min(height, self.bottom)
        if left >= right or top >= bottom:
            return None
        return Rect(left, top, right - left, bottom - top)


@dataclass(frozen=True)
class Arrow:
    """Seta com a ponta em (x2, y2)."""

    x1: int
    y1: int
    x2: int
    y2: int
    color: str = DEFAULT_COLOR
    width: int = 4

    def __post_init__(self) -> None:
        _check_position(self.x1, self.y1, self.x2, self.y2)
        _check_color(self.color)
        _check_range("A espessura", self.width, WIDTHS)
        if (self.x1, self.y1) == (self.x2, self.y2):
            raise CaptureError("A seta precisa começar e terminar em pontos diferentes.")


@dataclass(frozen=True)
class Shape:
    """Contorno desenhado por dentro da área."""

    kind: str
    rect: Rect
    color: str = DEFAULT_COLOR
    width: int = 4

    def __post_init__(self) -> None:
        if self.kind not in SHAPES:
            raise CaptureError("A forma é retangulo ou elipse.")
        _check_color(self.color)
        _check_range("A espessura", self.width, WIDTHS)


@dataclass(frozen=True)
class Text:
    x: int
    y: int
    text: str
    color: str = DEFAULT_COLOR
    size: int = 28

    def __post_init__(self) -> None:
        _check_position(self.x, self.y)
        _check_color(self.color)
        _check_range("O tamanho do texto", self.size, TEXT_SIZES)
        if not self.text.strip():
            raise CaptureError("Escreva o texto da anotação.")
        if len(self.text) > MAX_TEXT:
            raise CaptureError(f"O texto vai até {MAX_TEXT} caracteres.")


@dataclass(frozen=True)
class Redaction:
    """Tarja: cobre a área com uma cor cheia. A cor não tem transparência por construção."""

    rect: Rect
    color: str = "#000000"

    def __post_init__(self) -> None:
        _check_color(self.color)


class History:
    """Anotações na ordem do desenho, com desfazer e refazer.

    ``clear`` também pode ser desfeito.
    """

    def __init__(self) -> None:
        self._states: list[tuple] = [()]
        self._current = 0

    @property
    def items(self) -> tuple:
        return self._states[self._current]

    def _push(self, items: tuple) -> None:
        del self._states[self._current + 1 :]
        self._states.append(items)
        self._current += 1

    def add(self, item: object) -> None:
        if len(self.items) >= MAX_ITEMS:
            raise CaptureError(f"O print aceita até {MAX_ITEMS} anotações.")
        self._push((*self.items, item))

    def undo(self) -> bool:
        if not self._current:
            return False
        self._current -= 1
        return True

    def redo(self) -> bool:
        if self._current + 1 >= len(self._states):
            return False
        self._current += 1
        return True

    def clear(self) -> None:
        if self.items:
            self._push(())
