"""Monta o texto a partir dos trechos reconhecidos e das suas posições (sem dependências)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from statistics import median

LAYOUTS = ("linhas", "paragrafos")
_PARAGRAPH_GAP = 0.8  # espaço vertical, em alturas de linha, que separa parágrafos
_COLUMN_GAP = 2.0  # espaço horizontal, em alturas de linha, mostrado como separação maior


@dataclass(frozen=True)
class Item:
    text: str
    score: float
    left: float
    top: float
    right: float
    bottom: float

    @property
    def height(self) -> float:
        return max(1.0, self.bottom - self.top)

    @property
    def middle(self) -> float:
        return (self.top + self.bottom) / 2


def rows(items: Sequence[Item]) -> list[list[Item]]:
    """Agrupa os trechos que estão na mesma linha visual, da esquerda para a direita."""
    found: list[list[Item]] = []
    for item in sorted(items, key=lambda i: (i.middle, i.left)):
        if found:
            last = found[-1]
            neighbour = min(last, key=lambda other: abs(other.left - item.left))
            close = abs(item.middle - neighbour.middle) < 0.5 * min(item.height, neighbour.height)
            if close:
                last.append(item)
                continue
        found.append([item])
    return [sorted(row, key=lambda i: i.left) for row in found]


def _row_text(row: list[Item]) -> str:
    text = row[0].text
    for previous, item in zip(row, row[1:], strict=False):
        wide = item.left - previous.right > _COLUMN_GAP * min(previous.height, item.height)
        text += ("    " if wide else " ") + item.text
    return text


def paragraphs(items: Sequence[Item]) -> list[list[str]]:
    """Linhas de texto agrupadas por parágrafo, conforme o espaço vertical entre elas."""
    lines = rows(items)
    if not lines:
        return []
    usual = median(i.height for i in items)
    result = [[_row_text(lines[0])]]
    for previous, row in zip(lines, lines[1:], strict=False):
        gap = min(i.top for i in row) - max(i.bottom for i in previous)
        if gap > _PARAGRAPH_GAP * usual:
            result.append([])
        result[-1].append(_row_text(row))
    return result


def _join_lines(lines: list[str]) -> str:
    text = lines[0]
    for line in lines[1:]:
        # Linha terminada em hífen continua a palavra; o hífen é mantido ("quinta-feira").
        glue = "" if text.endswith("-") and not text.endswith(" -") else " "
        text += glue + line
    return text


def to_text(items: Sequence[Item], layout: str = "linhas") -> str:
    blocks = paragraphs(items)
    join = _join_lines if layout == "paragrafos" else "\n".join
    return "\n\n".join(join(block) for block in blocks)
