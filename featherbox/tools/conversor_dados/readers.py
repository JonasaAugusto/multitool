"""Leitura segura de JSON, YAML, TOML, CSV e XML, sem perda silenciosa.

O arquivo pode vir de terceiros. Tamanho, quantidade de valores e profundidade são conferidos antes
de montar o resultado, e nada do que está escrito nele é executado, aberto ou buscado na rede.
"""

from __future__ import annotations

import codecs
import json
import re
from collections.abc import Callable
from dataclasses import dataclass

from .model import (
    FORMATS,
    MAX_BYTES,
    MAX_DEPTH,
    MAX_DIGITS,
    MAX_NODES,
    MAX_PATHS,
    DataError,
    Document,
    Notice,
    Number,
    Value,
)


@dataclass(frozen=True)
class ReadOptions:
    duplicates: str = "recusar"  # "recusar" | "ultima"
    detect_types: bool = False  # só CSV e XML
    delimiter: str = "auto"  # "auto" | "," | ";" | "tab" | "|"

    def __post_init__(self) -> None:
        if self.duplicates not in ("recusar", "ultima"):
            raise ValueError("duplicates aceita 'recusar' ou 'ultima'")
        if self.delimiter not in ("auto", ",", ";", "tab", "|"):
            raise ValueError("delimiter aceita 'auto', ',', ';', 'tab' ou '|'")


def decode_text(data: bytes) -> str:
    """UTF-8 com ou sem BOM, ou UTF-16 com BOM. Qualquer outra codificação é recusada."""
    encoding = "utf-8-sig"
    if data.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        raise DataError("O arquivo está em UTF-32. Salve-o em UTF-8 e tente de novo.")
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        encoding = "utf-16"
    try:
        return data.decode(encoding)
    except UnicodeDecodeError as error:
        # utf-8-sig conta a posição sem o BOM; errors="replace" basta para achar a linha.
        body = data.removeprefix(codecs.BOM_UTF8) if encoding == "utf-8-sig" else data
        before = body[: error.start].decode(encoding, errors="replace")
        raise DataError(
            "O arquivo não está em UTF-8. Salve-o em UTF-8 e tente de novo.",
            *_position(before, len(before)),
        ) from None


def read(data: bytes | str, fmt: str, options: ReadOptions | None = None) -> Document:
    """Lê ``data`` no formato ``fmt``. Entrada inválida ou grande demais vira ``DataError``."""
    if fmt not in FORMATS:
        raise ValueError(f"formato desconhecido: {fmt}")
    options = options or ReadOptions()
    if len(data) > MAX_BYTES:
        raise _too_big()
    if isinstance(data, str):
        surrogate = _SURROGATE.search(data)
        if surrogate:
            raise DataError(_BROKEN_CHARACTER, *_position(data, surrogate.start()))
        if len(data.encode()) > MAX_BYTES:
            raise _too_big()
        data = data.removeprefix("\ufeff")
    elif fmt != "xml":  # o XML declara a própria codificação
        data = decode_text(data)
    notes = _Notes()
    try:
        value = _READERS[fmt](data, options, notes)
    except RecursionError:
        raise _too_deep() from None
    return Document(value, fmt, notes.result())


# Partes comuns

_SURROGATE = re.compile("[\ud800-\udfff]")
_BROKEN_CHARACTER = "O texto tem metade de um caractere Unicode e não pode ser gravado"
_PLAIN_KEY = re.compile(r"[\w@#:$-]+")


class _Notes:
    """Junta os avisos sem crescer com o arquivo: os 5 primeiros de cada código e o total."""

    def __init__(self) -> None:
        self._first: dict[str, list[Notice]] = {}
        self._rest: dict[str, int] = {}

    def add(
        self, code: str, message: str, path: list[str | int] | None = None, loss: bool = False
    ) -> None:
        first = self._first.setdefault(code, [])
        if len(first) < MAX_PATHS:
            first.append(Notice(loss, code, message, _path(path or [])))
        else:
            self._rest[code] = self._rest.get(code, 0) + 1

    def result(self) -> tuple[Notice, ...]:
        notices: list[Notice] = []
        for code, first in self._first.items():
            notices += first
            if code in self._rest:
                sample = first[0]
                notices.append(Notice(sample.loss, code, sample.message, "", self._rest[code]))
        return tuple(notices)


def _path(parts: list[str | int]) -> str:
    """``servidor.portas[2]``; chave com ponto, espaço ou controle vai entre aspas."""
    result = ""
    for part in parts:
        if isinstance(part, int):
            result += f"[{part}]"
            continue
        name = part if len(part) <= 40 else part[:40] + "…"
        if not _PLAIN_KEY.fullmatch(part):
            name = json.dumps(name, ensure_ascii=False)
        result += f".{name}" if result else name
    return result


def _position(text: str, offset: int) -> tuple[int, int]:
    """Linha e coluna, a partir de 1. Vale para ``\\n``, ``\\r\\n`` e ``\\r``."""
    before = text[:offset]
    line = before.count("\n") + before.count("\r") - before.count("\r\n") + 1
    return line, offset - max(before.rfind("\n"), before.rfind("\r"))


def _too_big() -> DataError:
    return DataError(f"O arquivo passa do limite de {MAX_BYTES // 1024 // 1024} MB.")


def _too_deep(line: int | None = None, column: int | None = None) -> DataError:
    return DataError(f"O arquivo tem mais de {MAX_DEPTH} níveis de aninhamento", line, column)


def _too_many(line: int | None = None, column: int | None = None) -> DataError:
    limit = f"{MAX_NODES:,}".replace(",", ".")
    return DataError(f"O arquivo tem mais de {limit} valores", line, column)


def _long_number(line: int | None = None, column: int | None = None) -> DataError:
    return DataError(f"Número com mais de {MAX_DIGITS} dígitos", line, column)


def _repeated(
    path: list[str | int],
    options: ReadOptions,
    notes: _Notes,
    line: int | None = None,
    column: int | None = None,
) -> None:
    """Recusa a chave repetida ou, se o usuário escolheu a última, avisa a perda."""
    if options.duplicates == "recusar":
        raise DataError(f"Chave repetida: {_path(path)}", line, column)
    notes.add("chave-repetida", "Chave repetida: só o último valor foi mantido", path, loss=True)


# JSON

# Tudo casa sempre, mesmo texto sem fechamento: assim a varredura nunca volta atrás.
_JSON_TOKEN = re.compile(
    r'"(?:[^"\\]++|\\.)*+"?'
    r"|(?P<open>[\[{])(?P<empty>\s*[\]}])?|(?P<close>[\]}])|(?P<comma>,)"
    r"|(?P<number>-?[0-9][0-9.eE+-]*+)|(?P<constant>NaN|-?Infinity)",
    re.DOTALL,
)

_JSON_ERRORS = {
    "Expecting value": "Era esperado um valor",
    "Expecting property name enclosed in double quotes": "Falta uma chave entre aspas duplas",
    "Expecting ':' delimiter": "Faltam os dois-pontos depois da chave",
    "Expecting ',' delimiter": "Falta uma vírgula, ou sobra algo depois do valor",
    "Extra data": "Há conteúdo depois do fim do JSON",
    "Unterminated string starting at": "Texto sem as aspas de fechamento",
    "Invalid control character at": "Quebra de linha ou caractere de controle dentro do texto",
    "Invalid \\escape": "Barra invertida seguida de um caractere que o JSON não aceita",
    "Invalid \\uXXXX escape": "Código \\u incompleto",
    "Illegal trailing comma before end of object": "Sobra uma vírgula antes do fechamento",
    "Illegal trailing comma before end of array": "Sobra uma vírgula antes do fechamento",
}


class _Pairs(list):
    """Os pares de um objeto JSON, com as chaves repetidas ainda presentes."""


def _read_json(text: str, options: ReadOptions, notes: _Notes) -> Value:
    _check_json(text)
    try:
        raw = json.loads(
            text,
            object_pairs_hook=_Pairs,
            parse_int=lambda number: Number(number, True),
            parse_float=lambda number: Number(number, False),
        )
    except json.JSONDecodeError as error:
        raise _json_error(text, error) from None
    return _json_value(raw, [], options, notes)


def _check_json(text: str) -> None:
    """Limites conferidos antes de montar qualquer lista ou objeto."""
    depth = 0
    nodes = 1
    for match in _JSON_TOKEN.finditer(text):
        kind = match.lastgroup
        if kind == "open" or kind == "empty":
            if depth + 1 > MAX_DEPTH:
                raise _too_deep(*_position(text, match.start()))
            if kind == "open":
                depth += 1
                nodes += 1
        elif kind == "close":
            depth -= 1
        elif kind == "comma":
            nodes += 1
        elif kind == "number":
            if len(match[0]) > MAX_DIGITS and sum(map(str.isdigit, match[0])) > MAX_DIGITS:
                raise _long_number(*_position(text, match.start()))
        elif kind == "constant":
            raise DataError(
                f"{match[0]} não existe no JSON; use null ou um texto",
                *_position(text, match.start()),
            )
        if nodes > MAX_NODES:
            raise _too_many(*_position(text, match.start()))


def _json_error(text: str, error: json.JSONDecodeError) -> DataError:
    message = _JSON_ERRORS.get(error.msg, "JSON inválido")
    if not text.strip():
        message = "O arquivo está vazio"
    elif text.startswith(("//", "/*", "#"), error.pos):
        message = "O JSON não aceita comentários"
    elif text[error.pos : error.pos + 1] in ("]", "}") and text[: error.pos].rstrip()[-1:] == ",":
        message = "Sobra uma vírgula antes do fechamento"
    return DataError(message, *_position(text, error.pos))


def _json_value(raw: object, path: list[str | int], options: ReadOptions, notes: _Notes) -> Value:
    if isinstance(raw, _Pairs):
        result: dict[str, Value] = {}
        for key, item in raw:
            path.append(key)
            _check_json_text(key, path)
            if key in result:
                _repeated(path, options, notes)
            result[key] = _json_value(item, path, options, notes)
            path.pop()
        return result
    if isinstance(raw, list):
        items = []
        for index, item in enumerate(raw):
            path.append(index)
            items.append(_json_value(item, path, options, notes))
            path.pop()
        return items
    if isinstance(raw, str):
        _check_json_text(raw, path)
    return raw


def _check_json_text(text: str, path: list[str | int]) -> None:
    if _SURROGATE.search(text):
        place = _SURROGATE.sub("\ufffd", _path(path))
        raise DataError(f"{_BROKEN_CHARACTER}: {place}" if place else _BROKEN_CHARACTER)


_READERS: dict[str, Callable[..., Value]] = {
    "json": _read_json,
}
