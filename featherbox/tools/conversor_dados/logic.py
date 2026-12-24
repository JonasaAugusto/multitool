"""Conversão entre JSON, YAML, TOML, CSV e XML, com conferência.

O resultado é relido pelo leitor, que não divide código com o escritor, e comparado valor por valor
com o que deveria estar nele. Diferença que não foi avisada impede a entrega.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path, PurePath

from . import readers, writers
from .model import FORMATS, MAX_BYTES, DataError, Moment, Notice, Number, Value, group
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
    "describe",
    "detect_format",
    "guess_format",
    "read_file",
]

_EXTENSIONS = {f".{fmt}": fmt for fmt in FORMATS} | {".yml": "yaml", ".tsv": "csv"}
_MAX_SHOWN = 300  # uma chave pode ter megabytes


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


def detect_format(name: str, data: bytes | str) -> str:
    """Como ``guess_format``, mas aceita bytes e recusa a dúvida."""
    text = data if isinstance(data, str) else data[:MAX_BYTES].decode("utf-8", errors="replace")
    fmt = guess_format(name, text)
    if fmt is None:
        raise DataError("Não deu para reconhecer o formato da entrada. Informe qual é")
    return fmt


def read_file(path: Path) -> bytes:
    """Bytes do arquivo. Para logo depois do limite, sem trazer um arquivo enorme à memória."""
    with path.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise readers._too_big()
    return data


def describe(notice: Notice) -> str:
    """O aviso em uma linha: se é perda, o que mudou, quantas vezes e onde."""
    text = f"{'Perda' if notice.loss else 'Aviso'}: {_short(notice.message)}"
    if notice.count > 1:
        text += f" ({notice.count} vezes)"
    return f"{text}. Onde: {_short(notice.path)}" if notice.path else f"{text}."


def _short(text: str) -> str:
    return text if len(text) <= _MAX_SHOWN else text[:_MAX_SHOWN] + "…"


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
    ordered = all(notice.code != "ordem-chaves" for notice in changes)
    result = _reread(text, target, write)
    # Só no TOML a ordem final depende do tomli_w; nos outros, "prepared" já está na ordem nova.
    _check(prepared, result, ordered or target != "toml")
    if not changes:  # sem aviso, tem de ser igual ao original, e não só ao que se quis escrever
        _check(document.value, result, True)
    notices = sorted(group([*document.notices, *changes]), key=lambda notice: not notice.loss)
    return Conversion(text, source, target, tuple(notices))


def _reread(text: str, target: str, write: WriteOptions) -> Value:
    """Lê o resultado como um arquivo, mas sem o limite de 5 MB: ele pode ser maior que a origem."""
    options = ReadOptions(delimiter=write.delimiter)
    data = text.encode()
    if target != "xml":  # o XML declara a própria codificação
        data = readers.decode_text(data)
    try:
        return readers._READERS[target](data, options, readers._Notes())
    except DataError as error:
        raise DataError(
            f"O resultado não pôde ser relido na conferência; nada foi gerado. {error}"
        ) from None


def _check(expected: Value, actual: Value, ordered: bool) -> None:
    path = _difference(expected, actual, ordered, [])
    if path is not None:
        place = readers._path(path) or "todo o conteúdo"
        raise DataError(f"A conferência encontrou diferença em {place}; nada foi gerado")


def _difference(
    expected: Value, actual: Value, ordered: bool, path: list[str | int]
) -> list[str | int] | None:
    """Caminho da primeira diferença de valor, de tipo ou, se ``ordered``, de ordem das chaves."""
    if type(expected) is not type(actual):
        return path
    if isinstance(expected, dict):
        if expected.keys() != actual.keys():
            keys = [key for key in [*expected, *actual] if (key in expected) != (key in actual)]
            return [*path, keys[0]]
        if ordered and list(expected) != list(actual):
            return path
        pairs = ((key, item, actual[key]) for key, item in expected.items())
    elif isinstance(expected, list):
        if len(expected) != len(actual):
            return path
        pairs = ((index, *pair) for index, pair in enumerate(zip(expected, actual, strict=True)))
    else:
        return None if _scalar_key(expected) == _scalar_key(actual) else path
    for key, left, right in pairs:
        found = _difference(left, right, ordered, [*path, key])
        if found is not None:
            return found
    return None


def _scalar_key(value: Value) -> object:
    """O que tem de se manter: o valor exato, e não a grafia (1e3 e 1.0e+3, "T" e espaço)."""
    if isinstance(value, Number):
        sign, digits, power = writers.number_key(value.text)
        zero = value.integer and not digits  # não existe inteiro -0
        return value.integer, "" if zero else sign, digits, power
    if isinstance(value, Moment):
        text = re.sub(r"(\.[0-9]*?)0+(?![0-9])", r"\1", value.text.replace(" ", "T"))
        text = re.sub(r"\.(?![0-9])", "", text)
        return value.kind, re.sub(r"(?:Z|-00:00)\Z", "+00:00", text)
    return value
