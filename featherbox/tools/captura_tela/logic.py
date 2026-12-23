"""Anotações do print, histórico e conta de escala, sem Qt.

As coordenadas são pixels da imagem, inteiros, com origem no canto superior esquerdo. Só
``physical_rect`` e ``compose`` conhecem a escala da tela.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PIL.Image import Image

DEFAULT_COLOR = "#e5484d"
SHAPES = ("retangulo", "elipse")
MAX_ITEMS = 500
MAX_TEXT = 500
MAX_COORDINATE = 1_000_000
MIN_SELECTION = 3  # pixels; menos que isso é clique, não seleção
MAX_COMPOSED_PIXELS = 200_000_000
MAX_SCALE = 10
WIDTHS = (1, 64)
TEXT_SIZES = (8, 400)
_ROUNDING = 1e-6  # 100 * 1.1 dá 110,00000000000001: não pode virar 111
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


@dataclass(frozen=True)
class Screen:
    """Monitor: ``x`` e ``y`` em pixels físicos; ``width`` e ``height`` no tamanho lógico."""

    name: str
    x: int
    y: int
    width: int
    height: int
    scale: float

    def __post_init__(self) -> None:
        _check_position(self.x, self.y, self.width, self.height)
        if self.width < 1 or self.height < 1:
            raise CaptureError(f"O monitor {self.name} veio sem tamanho.")
        _check_scale(self.scale)


def _check_scale(scale: float) -> None:
    if not 0 < scale <= MAX_SCALE:  # recusa também NaN
        raise CaptureError("A escala da tela é inválida.")


def physical_rect(
    scale: float, x1: float, y1: float, x2: float, y2: float, width: int, height: int
) -> Rect:
    """Converte uma seleção lógica, feita em qualquer direção, nos pixels da imagem do monitor.

    ``width`` e ``height`` são o tamanho da imagem. Um pixel tocado em parte entra inteiro.
    """
    _check_scale(scale)
    if not all(math.isfinite(value) for value in (x1, y1, x2, y2)):
        raise CaptureError("A seleção é inválida.")

    def span(first: float, second: float, limit: int) -> tuple[int, int]:
        start = math.floor(min(first, second) * scale + _ROUNDING)
        end = math.ceil(max(first, second) * scale - _ROUNDING)
        return min(max(start, 0), limit), min(max(end, 0), limit)

    left, right = span(x1, x2, width)
    top, bottom = span(y1, y2, height)
    if right - left < MIN_SELECTION or bottom - top < MIN_SELECTION:
        raise CaptureError(f"Selecione uma área de pelo menos {MIN_SELECTION} pixels de lado.")
    return Rect(left, top, right - left, bottom - top)


def compose(parts: list[tuple[Screen, Image]]) -> Image:
    """Junta as telas numa imagem RGB, pela posição física; onde não há monitor, fica preto.

    Recusa medidas que não combinam entre si: uma imagem desalinhada mostraria a área errada.
    """
    from PIL import Image

    if not parts:
        raise CaptureError("Nenhum monitor foi capturado.")
    areas: list[Rect] = []
    for screen, image in parts:
        tolerance = math.ceil(screen.scale) + 1  # o tamanho lógico vem arredondado
        for logical, physical in zip((screen.width, screen.height), image.size, strict=True):
            if abs(logical * screen.scale - physical) > tolerance:
                raise CaptureError(
                    f"A imagem do monitor {screen.name} não combina com a escala dele. "
                    "Capture um monitor por vez."
                )
        area = Rect(screen.x, screen.y, *image.size)
        for other in areas:
            if (
                area.x < other.right
                and other.x < area.right
                and area.y < other.bottom
                and other.y < area.bottom
            ):
                raise CaptureError("As posições dos monitores não batem. Capture um por vez.")
        areas.append(area)
    left, top = min(area.x for area in areas), min(area.y for area in areas)
    width = max(area.right for area in areas) - left
    height = max(area.bottom for area in areas) - top
    if width * height > MAX_COMPOSED_PIXELS:
        raise CaptureError("As telas juntas passam do limite de 200 milhões de pixels.")
    result = Image.new("RGB", (width, height))
    for area, (_, image) in zip(areas, parts, strict=True):
        result.paste(image.convert("RGB"), (area.x - left, area.y - top))
    return result
