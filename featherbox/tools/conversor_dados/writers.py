"""Escrita de JSON, YAML, TOML, CSV e XML, sem perda silenciosa.

São dois passos. ``prepare`` adapta o valor ao que o destino comporta e avisa cada mudança, com o
caminho. ``render`` só escreve o que recebeu. Assim o resultado relido tem de ser igual ao valor
preparado, e é isso que ``logic.convert`` confere.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .model import FORMATS, MAX_DEPTH, DataError, Moment, Notice, Number, Value
from .readers import _path

MAX_OUTPUT = 20 * 1024 * 1024


@dataclass(frozen=True)
class WriteOptions:
    indent: int = 2  # 0 escreve JSON e XML em uma linha só
    delimiter: str = ","  # "," | ";" | "tab" | "|"
    nulls: str = "omitir"  # "omitir" | "vazio" (só TOML)

    def __post_init__(self) -> None:
        if self.indent not in range(9):
            raise ValueError("indent aceita de 0 a 8")
        if self.delimiter not in (",", ";", "tab", "|"):
            raise ValueError("delimiter aceita ',', ';', 'tab' ou '|'")
        if self.nulls not in ("omitir", "vazio"):
            raise ValueError("nulls aceita 'omitir' ou 'vazio'")


_DEFAULTS = WriteOptions()


def write(
    value: Value, fmt: str, options: WriteOptions = _DEFAULTS
) -> tuple[str, tuple[Notice, ...]]:
    """Texto no formato ``fmt`` e um aviso por mudança. O que não cabe vira ``DataError``."""
    prepared, notices = prepare(value, fmt, options)
    return render(prepared, fmt, options), notices


def prepare(
    value: Value, fmt: str, options: WriteOptions = _DEFAULTS
) -> tuple[Value, tuple[Notice, ...]]:
    """O valor como o destino o guarda, isto é, como ele será relido, e os avisos."""
    if fmt not in FORMATS:
        raise ValueError(f"formato desconhecido: {fmt}")
    adapter = _ADAPTERS[fmt](options)
    return adapter.root(value), tuple(adapter.notices)


def render(prepared: Value, fmt: str, options: WriteOptions = _DEFAULTS) -> str:
    """Escreve, sem mudar nada, o que ``prepare`` devolveu."""
    out = _Output()
    _RENDERERS[fmt](prepared, options, out)
    text = "".join(out.pieces)
    if len(text.encode()) > MAX_OUTPUT:
        raise _too_big()
    return text


# Partes comuns

_SURROGATE = re.compile("[\ud800-\udfff]")
_DATE_LOSS = "Data ou hora virou texto: o formato de destino não tem esse tipo"
_PRECISION = "Número com mais dígitos do que muitos programas guardam: eles podem arredondar"
_ORDER = "A ordem das chaves mudou"


def _too_big() -> DataError:
    return DataError(f"O resultado passa do limite de {MAX_OUTPUT // 1024 // 1024} MB")


class _Output:
    """Junta os pedaços e para no limite, antes de o resultado encher a memória."""

    def __init__(self) -> None:
        self.pieces: list[str] = []
        self._size = 0

    def write(self, piece: str | bytes) -> None:
        text = piece.decode() if isinstance(piece, bytes) else piece  # o tomli_w grava bytes
        self._size += len(text)
        if self._size > MAX_OUTPUT:
            raise _too_big()
        self.pieces.append(text)


def number_key(text: str) -> tuple[str, str, int]:
    """Valor exato do número: 1.10, 1.1 e 11e-1 dão a mesma chave. Não usa ``float``."""
    if text in ("nan", "inf", "-inf"):
        return text, "", 0
    sign = "-" if text.startswith("-") else ""
    mantissa, _, exponent = text.lstrip("+-").lower().partition("e")
    whole, _, fraction = mantissa.partition(".")
    digits = (whole + fraction).lstrip("0")
    significant = digits.rstrip("0")
    if not significant:
        return sign, "", 0
    power = int(exponent or 0) - len(fraction) + len(digits) - len(significant)
    return sign, significant, power


def _is_rounded(number: Number) -> bool:
    """Diz se o número muda ao passar por um ``double``, o tipo usado pelo JavaScript."""
    if number.integer:
        return abs(int(number.text)) > 2**53
    value = float(number.text)
    return math.isinf(value) or number_key(repr(value)) != number_key(number.text)


class _Adapter:
    """Percorre o valor. Cada formato troca só o que ele não comporta."""

    def __init__(self, options: WriteOptions) -> None:
        self.notices: list[Notice] = []
        self._options = options
        self._path: list[str | int] = []

    def root(self, value: Value) -> Value:
        return self.adapt(value)

    def adapt(self, value: Value) -> Value:
        if isinstance(value, dict):
            self._check_depth()
            return self.mapping(value)
        if isinstance(value, list):
            self._check_depth()
            return self.sequence(value)
        if value is None:
            return self.null()
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, Number):
            return self.number(value)
        if isinstance(value, Moment):
            return self.moment(value)
        raise TypeError(f"valor de tipo inesperado: {type(value).__name__}")

    def mapping(self, value: dict[str, Value]) -> Value:
        result = {}
        for key, item in value.items():
            self._path.append(key)
            self.text(key)
            result[key] = self.adapt(item)
            self._path.pop()
        return result

    def sequence(self, value: list[Value]) -> Value:
        result = []
        for index, item in enumerate(value):
            self._path.append(index)
            result.append(self.adapt(item))
            self._path.pop()
        return result

    def null(self) -> Value:
        return None

    def text(self, text: str) -> str:
        if _SURROGATE.search(text):
            raise self.refuse("O texto tem metade de um caractere Unicode e não pode ser gravado")
        return text

    def number(self, number: Number) -> Value:
        if number.text not in ("nan", "inf", "-inf") and _is_rounded(number):
            self.note("numero-preciso", _PRECISION)
        return number

    def moment(self, moment: Moment) -> Value:
        return moment

    def note(self, code: str, message: str, loss: bool = False) -> None:
        self.notices.append(Notice(loss, code, message, _path(self._path)))

    def refuse(self, message: str) -> DataError:
        place = _SURROGATE.sub("\ufffd", _path(self._path))
        return DataError(f"{message}: {place}" if place else message)

    def _check_depth(self) -> None:
        if len(self._path) >= MAX_DEPTH:
            raise DataError(f"O resultado teria mais de {MAX_DEPTH} níveis de aninhamento")


# JSON


class _JsonAdapter(_Adapter):
    def number(self, number: Number) -> Value:
        if number.text in ("nan", "inf", "-inf"):
            message = "NaN ou infinito virou nulo: o JSON não tem esses números"
            self.note("nao-numero", message, loss=True)
            return None
        return super().number(number)

    def moment(self, moment: Moment) -> Value:
        self.note("data-texto", _DATE_LOSS)
        return moment.text


def _render_json(value: Value, options: WriteOptions, out: _Output) -> None:
    _json_value(value, options.indent, 0, out)
    out.write("\n")


def _json_value(value: Value, indent: int, level: int, out: _Output) -> None:
    if not isinstance(value, dict | list):
        out.write(_json_scalar(value))
        return
    opening, closing = "{}" if isinstance(value, dict) else "[]"
    if not value:
        out.write(opening + closing)
        return
    line = "\n" + " " * (indent * (level + 1)) if indent else ""
    separator = f",{line}" if indent else ", "
    out.write(opening + line)
    items = value.items() if isinstance(value, dict) else ((None, item) for item in value)
    for index, (key, item) in enumerate(items):
        if index:
            out.write(separator)
        if key is not None:
            out.write(json.dumps(key, ensure_ascii=False) + ": ")
        _json_value(item, indent, level + 1, out)
    out.write(line[: len(line) - indent] + closing)


def _json_scalar(value: Value) -> str:
    if isinstance(value, Number):
        return value.text
    return json.dumps(value, ensure_ascii=False)


_ADAPTERS: dict[str, Callable[[WriteOptions], Any]] = {
    "json": _JsonAdapter,
}

_RENDERERS: dict[str, Callable[[Value, WriteOptions, _Output], None]] = {
    "json": _render_json,
}
