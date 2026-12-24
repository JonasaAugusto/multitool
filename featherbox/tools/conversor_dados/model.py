"""Valores, avisos, erros e limites comuns aos cinco formatos. Só biblioteca padrão.

Números e datas guardam a grafia do arquivo: virar ``float`` ou ``datetime`` já perderia dígitos.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

FORMATS = ("json", "yaml", "toml", "csv", "xml")

MAX_BYTES = 5 * 1024 * 1024
MAX_NODES = 200_000
MAX_DEPTH = 100
MAX_DIGITS = 4000
MAX_PATHS = 5


class DataError(ValueError):
    """Entrada recusada. A mensagem já traz a posição, quando ela é conhecida."""

    def __init__(self, message: str, line: int | None = None, column: int | None = None) -> None:
        self.line = line
        self.column = column
        if line is not None and column is not None:
            message = f"{message} (linha {line}, coluna {column})"
        elif line is not None:
            message = f"{message} (linha {line})"
        super().__init__(message)


@dataclass(frozen=True)
class Number:
    """Número decimal como texto; ``nan``, ``inf`` e ``-inf`` também são possíveis."""

    text: str
    integer: bool


@dataclass(frozen=True)
class Moment:
    """Data, hora ou data e hora. ``kind``: ``data``, ``hora`` ou ``data-hora``."""

    kind: str
    text: str


type Value = None | bool | str | Number | Moment | list[Value] | dict[str, Value]


@dataclass(frozen=True)
class Notice:
    """``loss``: a informação deixa de existir. Sem ele, só a representação mudou."""

    loss: bool
    code: str
    message: str
    path: str = ""
    count: int = 1


@dataclass(frozen=True)
class Document:
    value: Value
    fmt: str
    notices: tuple[Notice, ...] = ()


def group(notices: Iterable[Notice]) -> tuple[Notice, ...]:
    """Junta os avisos de mesmo código: soma as contagens e guarda até 5 caminhos."""
    groups: dict[str, list[Notice]] = {}
    for notice in notices:
        groups.setdefault(notice.code, []).append(notice)
    result = []
    for code, items in groups.items():
        paths = list(dict.fromkeys(item.path for item in items if item.path))
        path = ", ".join(paths[:MAX_PATHS]) + (", …" if len(paths) > MAX_PATHS else "")
        loss = any(item.loss for item in items)
        count = sum(item.count for item in items)
        result.append(Notice(loss, code, items[0].message, path, count))
    return tuple(result)
