"""Ampliação por blocos com sobreposição: a memória da rede não cresce com a imagem (sem Qt).

Cada bloco é lido com uma margem dos vizinhos, e só o miolo vai para a saída. Com margem maior que
o alcance da rede, o resultado é igual ao da imagem inteira. A borda da imagem não ganha
preenchimento: ali a rede vê a borda de verdade.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .model import SCALE

if TYPE_CHECKING:
    from numpy import ndarray

# Recebe float32 [1, 3, altura, largura], de 0 a 1, e devolve o mesmo formato 4x maior.
Network = Callable[["ndarray"], "ndarray"]
Box = tuple[int, int, int, int]  # esquerda, topo, direita, base


class Stopped(Exception):
    """Interrompido entre dois blocos, a pedido de quem chamou."""


class NetworkError(Exception):
    """A rede devolveu algo inutilizável. A mensagem pode ser mostrada ao usuário."""


@dataclass(frozen=True)
class Tile:
    read: Box  # o que a rede recebe
    used: Box  # a parte dele que vai para a saída


def grid(width: int, height: int, tile: int, overlap: int) -> list[Tile]:
    """Blocos de até ``tile`` de lado. As regiões ``used`` cobrem a imagem, uma única vez."""
    if min(width, height) < 1 or overlap < 0 or tile <= 2 * overlap:
        raise ValueError("Tamanho de imagem, bloco ou sobreposição inválido.")
    columns, rows = _axis(width, tile, overlap), _axis(height, tile, overlap)
    return [
        Tile(
            (column[0], row[0], column[3], row[3]),
            (column[1], row[1], column[2], row[2]),
        )
        for row in rows
        for column in columns
    ]


def _axis(length: int, tile: int, overlap: int) -> list[tuple[int, int, int, int]]:
    """Num eixo: começo lido, começo usado, fim usado e fim lido de cada bloco."""
    parts = []
    start = 0
    while start < length:
        first = max(0, start - overlap)
        last = min(length, first + tile)
        end = length if last == length else last - overlap
        parts.append((first, start, end, last))
        start = end
    return parts


def upscale(
    image: ndarray,
    network: Network,
    factor: int,
    *,
    tile: int,
    overlap: int,
    report: Callable[[float, float | None], None] | None = None,
    stopped: Callable[[], bool] | None = None,
) -> ndarray:
    """Amplia uma imagem uint8 [altura, largura, 3] em 2x ou 4x.

    ``report(fração, segundos restantes)`` é chamado antes do primeiro bloco, com None no tempo,
    e depois de cada um. ``stopped`` é consultado entre os blocos: se for verdade, levanta Stopped.
    """
    import numpy as np

    if factor not in (2, SCALE):
        raise ValueError("A ampliação é de 2x ou 4x.")
    height, width = image.shape[:2]
    result = np.empty((height * factor, width * factor, 3), np.uint8)
    tiles = grid(width, height, tile, overlap)
    total = sum(_area(part.read) for part in tiles)
    done = 0
    started = time.monotonic()
    if report:
        report(0.0, None)
    for part in tiles:
        if stopped and stopped():
            raise Stopped
        left, top, right, bottom = part.used
        target = result[top * factor : bottom * factor, left * factor : right * factor]
        target[:] = _enlarge_tile(image, part, network, factor)
        done += _area(part.read)
        if report:
            elapsed = time.monotonic() - started
            report(done / total, elapsed * (total - done) / done)
    return result


def _enlarge_tile(image: ndarray, part: Tile, network: Network, factor: int) -> ndarray:
    import numpy as np

    left, top, right, bottom = part.read
    piece = image[top:bottom, left:right].transpose(2, 0, 1)[None]
    output = network(np.ascontiguousarray(piece, np.float32) / np.float32(255))
    if output.shape != (1, 3, (bottom - top) * SCALE, (right - left) * SCALE):
        raise NetworkError("O modelo de ampliação não é compatível.")
    used = part.used
    output = output[
        0,
        :,
        (used[1] - top) * SCALE : (used[3] - top) * SCALE,
        (used[0] - left) * SCALE : (used[2] - left) * SCALE,
    ]
    if not np.isfinite(output).all():
        raise NetworkError("O modelo de ampliação devolveu valores inválidos nesta imagem.")
    output = np.clip(output, 0, 1)  # a rede passa um pouco de 0 e 1
    if factor != SCALE:
        # Média de 2x2: cada pixel depende só do próprio bloco, e não surge emenda.
        channels, height, width = output.shape
        output = output.reshape(channels, height // 2, 2, width // 2, 2).mean((2, 4))
    return np.rint(output * 255).astype(np.uint8).transpose(1, 2, 0)


def _area(box: Box) -> int:
    return (box[2] - box[0]) * (box[3] - box[1])
