"""Conversão entre JSON, YAML, TOML, CSV e XML."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import PurePath

from . import readers, writers
from .model import FORMATS, DataError, Notice, group
from .readers import ReadOptions
from .writers import WriteOptions

__all__ = [
    "FORMATS",
    "Conversion",
    "DataError",
    "Notice",
    "ReadOptions",
    "WriteOptions",
    "convert",
    "guess_format",
]

_EXTENSIONS = {f".{fmt}": fmt for fmt in FORMATS} | {".yml": "yaml", ".tsv": "csv"}


@dataclass(frozen=True)
class Conversion:
    text: str
    source: str
    target: str
    notices: tuple[Notice, ...]  # um por tipo de mudança, com as perdas primeiro

    @property
    def has_loss(self) -> bool:
        return any(notice.loss for notice in self.notices)


def guess_format(name: str, text: str = "") -> str | None:
    """Pela extensão; sem ela, só JSON e XML óbvios. ``None`` quando não dá para ter certeza."""
    fmt = _EXTENSIONS.get(PurePath(name).suffix.lower())
    if fmt:
        return fmt
    start = text.lstrip("\ufeff \t\r\n")
    if re.match(r"<[?!\w]", start):
        return "xml"
    if start.startswith(("{", "[")):  # "[nome]" também abre uma tabela do TOML
        try:
            json.loads(start)
        except (ValueError, RecursionError):
            return None
        return "json"
    return None


def convert(
    data: bytes | str,
    source: str,
    target: str,
    read: ReadOptions = ReadOptions(),  # noqa: B008 (imutável)
    write: WriteOptions = WriteOptions(),  # noqa: B008 (imutável)
) -> Conversion:
    """Converte ``data``. O que não pode ser convertido por inteiro vira aviso ou ``DataError``."""
    document = readers.read(data, source, read)
    prepared, changes = writers.prepare(document.value, target, write)
    text = writers.render(prepared, target, write)
    notices = sorted(group([*document.notices, *changes]), key=lambda notice: not notice.loss)
    return Conversion(text, source, target, tuple(notices))
