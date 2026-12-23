"""Mapa de blocos: divide um retângulo em áreas proporcionais aos tamanhos, sem Qt."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class Block:
    x: float
    y: float
    width: float
    height: float


def squarify(sizes: Sequence[int], width: float, height: float) -> list[Block]:
    """Um bloco por tamanho, na mesma ordem, o mais perto possível de quadrados.

    Método de Bruls, Huizing e van Wijk: do maior ao menor, os blocos enchem uma fileira ao longo
    do lado mais curto do que sobrou; quando mais um pioraria as proporções, começa outra fileira.
    Tamanho zero ou negativo, ou retângulo sem área, dá bloco vazio.
    """
    blocks = [Block(0.0, 0.0, 0.0, 0.0)] * len(sizes)
    order = sorted((i for i, size in enumerate(sizes) if size > 0), key=lambda i: -sizes[i])
    if not order or width <= 0 or height <= 0:
        return blocks
    # O que sobra é medido em bytes, sem arredondar: o último bloco sai tão exato quanto o primeiro.
    remaining = sum(sizes[i] for i in order)
    scale = width / remaining * height
    x = y = 0.0
    start = 0
    while start < len(order):
        side = min(width, height)
        end, total = _row(order, sizes, start, side, scale)
        thickness = total * scale / side
        offset = 0.0
        for i in order[start:end]:
            length = side * (sizes[i] / total)
            if width >= height:  # fileira em pé, encostada à esquerda
                blocks[i] = Block(x, y + offset, thickness, length)
            else:
                blocks[i] = Block(x + offset, y, length, thickness)
            offset += length
        remaining -= total
        if width >= height:
            x += thickness
            width = remaining * scale / height
        else:
            y += thickness
            height = remaining * scale / width
        start = end
    return blocks


def _row(
    order: list[int], sizes: Sequence[int], start: int, side: float, scale: float
) -> tuple[int, int]:
    """Onde termina a fileira que começa em ``start`` e a soma dela."""
    largest = sizes[order[start]]
    total = 0
    best = float("inf")
    for position in range(start, len(order)):
        size = sizes[order[position]]
        thickness = (total + size) * scale / side
        # O pior bloco da fileira é o maior ou o menor deles.
        worst = max(largest * scale / thickness / thickness, thickness / (size * scale) * thickness)
        if worst > best:
            return position, total
        best = worst
        total += size
    return len(order), total
