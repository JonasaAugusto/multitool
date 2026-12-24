"""Leitura segura de JSON, YAML, TOML, CSV e XML, sem perda silenciosa.

O arquivo pode vir de terceiros. Tamanho, quantidade de valores e profundidade são conferidos antes
de montar o resultado, e nada do que está escrito nele é executado, aberto ou buscado na rede.
"""

from __future__ import annotations

import codecs
import io
import json
import re
import threading
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from itertools import islice
from typing import Any

from .model import (
    FORMATS,
    MAX_BYTES,
    MAX_DEPTH,
    MAX_DIGITS,
    MAX_NODES,
    MAX_PATHS,
    DataError,
    Document,
    Moment,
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

    def __contains__(self, code: str) -> bool:
        return code in self._first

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


_COMMENT = "Comentário descartado: o resultado não guarda comentários"
_LONG_FRACTION = re.compile(r"\.[0-9]{7}")


def _moment(kind: str, text: str, path: list[str | int], notes: _Notes) -> Moment:
    if _LONG_FRACTION.search(text):
        notes.add(
            "fracao-de-segundo",
            "Mais de 6 casas nos segundos: muitos programas cortam as casas a mais",
            path,
        )
    return Moment(kind, text.upper())  # só "t" e "z" têm caixa


def _other_base(
    text: str,
    path: list[str | int],
    notes: _Notes,
    line: int | None = None,
    column: int | None = None,
) -> Number:
    """``0x``, ``0o`` ou ``0b`` em decimal. O texto já foi limitado por quem chama."""
    number = int(text, 0)
    if number.bit_length() > MAX_DIGITS * 3.3:  # str() do Python recusa inteiros enormes
        raise _long_number(line, column)
    notes.add("base", "Número hexadecimal, octal ou binário escrito em decimal", path)
    return Number(str(number), True)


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


# TOML

_TOML_TOKEN = re.compile(
    r"""
    (?P<text>
        \"{3}(?:[^"\\]++|\\.|"(?!""))*+"{0,5} | '{3}(?:[^']++|'(?!''))*+'{0,5}
      | "(?:[^"\\\n]++|\\.)*+"? | '[^'\n]*+'?
    )
    | (?P<comment>\#[^\n]*+) | (?P<newline>\n) | (?P<equals>=) | (?P<comma>,)
    | (?P<open>[\[{]) | (?P<close>[\]}])
    | (?P<bare>[0-9]{4}-[0-9]{2}-[0-9]{2}\ [0-9]{2}:[^\s"'\#\[\]{},=]*+ | [^\s"'\#\[\]{},=]++)
    """,
    re.VERBOSE | re.DOTALL,
)
_TOML_POSITION = re.compile(r" \(at (?:line (\d+), column (\d+)|end of document)\)$")
_TOML_REPEATED = ("Cannot overwrite", "Cannot declare", "Cannot redefine", "Cannot mutate")
_TOML_ERRORS = (
    ((*_TOML_REPEATED, "Duplicate inline"), "Chave ou tabela repetida, o que o TOML não aceita"),
    (("Unterminated string",), "Texto sem as aspas de fechamento"),
    (("Expected \"'''\"", 'Expected \'"""\''), "Texto sem as aspas de fechamento"),
    (("Unclosed array",), "Lista sem o colchete de fechamento, ou falta uma vírgula"),
    (("Unclosed inline table",), "Tabela sem a chave de fechamento, ou falta uma vírgula"),
    (("Expected '=' after",), "Falta o sinal de igual depois da chave"),
    (("Expected newline",), "Há conteúdo sobrando depois do valor"),
    (("Expected ']", 'Expected "]'), "Falta o colchete que fecha o nome da tabela"),
    (("Invalid date",), "Data ou hora inválida"),
    (("Invalid value",), "Valor inválido; texto precisa de aspas"),
    (("Invalid statement", "Invalid initial"), "Era esperada uma chave ou o nome de uma tabela"),
    (
        ("Unescaped", "Invalid hex", "Escaped character"),
        "Barra invertida seguida de código inválido",
    ),
    (("Illegal character", "Found invalid"), "Caractere que o TOML não aceita neste lugar"),
)


class _Lexeme(str):
    """Número ou data do TOML, exatamente como está no arquivo."""


def _read_toml(text: str, options: ReadOptions, notes: _Notes) -> Value:
    import tomllib

    text = text.replace("\r\n", "\n")  # o tomllib faz o mesmo; assim as posições coincidem
    lone = text.find("\r")
    if lone >= 0:  # o tomllib apagaria parte de "\r\r\n" sem avisar
        line, column = text.count("\n", 0, lone) + 1, lone - text.rfind("\n", 0, lone)
        raise DataError("Retorno de carro solto, que o TOML não aceita", line, column)
    spans = _scan_toml(text, notes)
    try:
        raw = tomllib.loads(text, parse_float=_Lexeme)
        if spans:
            # O tomllib arredonda frações de segundo e esquece a base dos inteiros. Depois de ele
            # aprovar o arquivo, cada número ou data vira um índice, que traz a grafia de volta.
            raw = tomllib.loads(
                _with_indexes(text, spans),
                parse_float=lambda index: _Lexeme(text[slice(*spans[int(index[2:])])]),
            )
    except ValueError as error:  # TOMLDecodeError também é ValueError
        raise _toml_error(text, str(error)) from None
    return _TomlValues(notes).convert(raw, 0)


def _with_indexes(text: str, spans: list[tuple[int, int]]) -> str:
    pieces = []
    end = 0
    for index, (start, stop) in enumerate(spans):
        pieces += [text[end:start], f"0.{index}"]
        end = stop
    return "".join([*pieces, text[end:]])


def _scan_toml(text: str, notes: _Notes) -> list[tuple[int, int]]:
    """Confere os limites, conta os comentários e devolve onde está cada número ou data."""
    spans = []
    brackets: list[str] = []
    in_value = False
    dots = 0  # pontos na chave atual: "a.b.c" cria três níveis
    nodes = 0
    for match in _TOML_TOKEN.finditer(text):
        kind = match.lastgroup
        token = match[0]
        if kind == "comment":
            notes.add("comentario", _COMMENT, loss=True)
        elif kind == "newline":
            if not brackets:
                in_value, dots = False, 0
        elif kind == "equals":
            in_value, dots = True, 0
            nodes += 1
        elif kind == "comma":
            in_value = brackets[-1:] == ["["]
            nodes += in_value
        elif kind == "open":
            nodes += 1
            if in_value:
                brackets.append(token)
                in_value = token == "["
                if len(brackets) > MAX_DEPTH:
                    raise _too_deep(*_position(text, match.start()))
        elif kind == "close":
            if brackets:
                brackets.pop()
                in_value = True
        elif kind == "bare" and not in_value:
            dots += token.count(".")
            nodes += token.count(".")
            if dots >= MAX_DEPTH:
                raise _too_deep(*_position(text, match.start()))
        elif kind == "bare" and token not in ("true", "false"):
            if len(token) > MAX_DIGITS:
                raise _long_number(*_position(text, match.start()))
            spans.append(match.span())
        # Folga: "[a.b]" e "[a.c]" contam "a" duas vezes. A conta exata vem na conversão.
        if nodes > 2 * MAX_NODES:
            raise _too_many(*_position(text, match.start()))
    return spans


def _toml_error(text: str, message: str) -> DataError:
    found = _TOML_POSITION.search(message)
    line, column = _position(text, len(text))
    if found and found[1]:
        line, column = int(found[1]), int(found[2])
    for prefixes, translated in _TOML_ERRORS:
        if message.startswith(prefixes):
            return DataError(translated, line, column)
    return DataError("TOML inválido", line, column)


class _TomlValues:
    def __init__(self, notes: _Notes) -> None:
        self._notes = notes
        self._path: list[str | int] = []
        self._nodes = 0

    def convert(self, raw: object, depth: int) -> Value:
        self._nodes += 1
        if self._nodes > MAX_NODES:
            raise _too_many()
        if isinstance(raw, dict | list):
            if depth >= MAX_DEPTH:
                raise _too_deep()
            if isinstance(raw, dict):
                return {key: self._child(key, item, depth) for key, item in raw.items()}
            return [self._child(index, item, depth) for index, item in enumerate(raw)]
        if isinstance(raw, _Lexeme):
            return self._lexeme(raw)
        if isinstance(raw, bool | str):
            return raw
        raise DataError(f"Valor do TOML não reconhecido: {_path(self._path)}")

    def _child(self, key: str | int, item: object, depth: int) -> Value:
        self._path.append(key)
        value = self.convert(item, depth + 1)
        self._path.pop()
        return value

    def _lexeme(self, text: str) -> Number | Moment:
        if text[2:3] == ":":
            return _moment("hora", text, self._path, self._notes)
        if text[4:5] == "-" and text[7:8] == "-":
            kind = "data" if len(text) == 10 else "data-hora"
            return _moment(kind, text, self._path, self._notes)
        text = text.replace("_", "")
        if text[:2] in ("0x", "0o", "0b"):
            return _other_base(text, self._path, self._notes)
        text = text.removeprefix("+")
        if text.endswith(("inf", "nan")):
            return Number(text.replace("-nan", "nan"), False)
        return Number(text, not re.search(r"[.eE]", text))


# YAML

_YAML_TAG = "tag:yaml.org,2002:"
_YAML_TAGS = {
    "scalar": {"str", "int", "float", "bool", "null", "timestamp"},
    "seq": {"seq"},
    "map": {"map"},
}
_YAML_NULL = ("", "~", "null", "Null", "NULL")
_YAML_BOOL = {"true": True, "True": True, "TRUE": True}
_YAML_BOOL |= {"false": False, "False": False, "FALSE": False}
_YAML_INTEGER = re.compile(r"[-+]?(?:0|[1-9][0-9]*+)")
_YAML_BASE = re.compile(r"0o[0-7]++|0x[0-9a-fA-F]++")
_YAML_FLOAT = re.compile(r"([-+]?)([0-9]*+)(?:\.([0-9]*+))?([eE][-+]?[0-9]++)?")
_YAML_LONG = re.compile(r"[-+]?(?:0x[0-9a-fA-F]++|0o[0-7]++|[0-9.][0-9._eE+-]*+)")
_YAML_SPECIAL = re.compile(r"[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN)")
_YAML_LEADING_ZERO = re.compile(r"[-+]?0[0-9_]+(?:\.[0-9_]*)?(?:[eE][-+]?[0-9]+)?")
_YAML_MOMENT = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
    r"(?P<time>[Tt ][0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,100})?(?:[Zz]|[-+][0-9]{2}:[0-9]{2})?)?"
)
_YAML_11_TAGS = tuple(_YAML_TAG + name for name in ("bool", "int", "float", "timestamp"))
_YAML_ERRORS = (
    (
        "mapping values are not allowed",
        "Dois-pontos fora do lugar; texto com ': ' precisa de aspas",
    ),
    ("found character", "Caractere que não pode começar um valor (tabulação, @ ou crase)"),
    ("found unexpected end of stream", "Texto sem as aspas de fechamento"),
    ("found unknown escape", "Barra invertida seguida de código inválido"),
    ("found invalid Unicode", "Código de caractere inválido"),
    ("found undefined tag handle", "Tag com um prefixo que não foi declarado"),
    ("found incompatible YAML", "Versão do YAML não reconhecida"),
    ("could not find expected ':'", "Faltam os dois-pontos depois da chave"),
    ("did not find expected ','", "Falta uma vírgula ou o fechamento da lista ou do objeto"),
    ("expected ','", "Falta uma vírgula ou o fechamento da lista ou do objeto"),
    ("did not find expected", "Recuo ou estrutura inválida"),
    ("expected", "Recuo ou estrutura inválida"),
)


def _yaml_loader() -> type:
    """O leitor seguro em C; sem a libyaml, o equivalente em Python."""
    import yaml

    return getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def _read_yaml(text: str, options: ReadOptions, notes: _Notes) -> Value:
    import yaml

    # A libyaml compara cada %TAG com todos os anteriores: aos milhares, ela trava.
    directives = list(islice(re.finditer(r"^%TAG\b", text, re.MULTILINE), MAX_DEPTH + 1))
    if len(directives) > MAX_DEPTH:
        place = _position(text, directives[-1].start())
        raise DataError(f"O YAML tem mais de {MAX_DEPTH} diretivas %TAG", *place)
    loader = _yaml_loader()
    try:
        documents = _YamlTree(notes).build(yaml.parse(text, Loader=loader))
        _note_yaml_comments(text, loader, notes)
    except DataError:
        raise
    except yaml.MarkedYAMLError as error:
        raise _yaml_error(text, error) from None
    except yaml.reader.ReaderError as error:
        offset = error.position
        if loader is not yaml.SafeLoader:  # a libyaml conta em bytes
            offset = len(text.encode()[:offset].decode(errors="ignore"))
        message = "Caractere de controle, que o YAML não aceita"
        raise DataError(message, *_position(text, offset)) from None
    except (ValueError, OverflowError):  # o leitor em Python não trata todo código de caractere
        raise DataError("O YAML tem um código ou uma versão inválida") from None
    values = _YamlValues(options, notes)
    if not documents:
        return None
    if len(documents) == 1:
        return values.convert(documents[0])
    notes.add("varios-documentos", "Vários documentos no mesmo arquivo viraram uma lista")
    return values.items(documents)


def _note_yaml_comments(text: str, loader: type, notes: _Notes) -> None:
    """Procura ``#`` só entre os tokens: dentro de texto com aspas ou de bloco ele é conteúdo."""
    import yaml

    if "#" not in text:
        return
    end = 0
    for token in yaml.scan(text, Loader=loader):
        between = text[end : token.start_mark.index]
        end = max(end, token.end_mark.index)
        if isinstance(token, yaml.ScalarToken) and token.style in ("|", ">"):
            # O comentário na linha do "|" vem dentro do token.
            between += "\n" + text[token.start_mark.index : end].partition("\n")[0]
        for line in between.splitlines():
            if "#" in line:
                notes.add("comentario", _COMMENT, loss=True)


def _yaml_error(text: str, error: Any) -> DataError:
    problem = error.problem or ""
    mark = error.problem_mark or error.context_mark
    line, column = _position(text, len(text))
    if mark is not None and mark.line < line:  # a libyaml aponta uma linha depois do fim
        line, column = mark.line + 1, mark.column + 1
    for prefix, message in _YAML_ERRORS:
        if problem.startswith(prefix):
            return DataError(message, line, column)
    return DataError("YAML inválido", line, column)


@dataclass(eq=False, slots=True)
class _YamlNode:
    kind: str  # "scalar" | "seq" | "map"
    line: int
    column: int
    tag: str = ""  # só a escrita no arquivo, sem o prefixo do YAML
    plain: bool = False  # escalar sem aspas
    text: str = ""
    children: list[_YamlNode] = field(default_factory=list)  # em "map": chave, valor, chave...
    nodes: int = 1  # já com os aliases expandidos, como "characters" e "height"
    characters: int = 0
    height: int = 0
    is_open: bool = False

    @property
    def is_merge(self) -> bool:
        return self.plain and not self.tag and self.text == "<<"

    @property
    def place(self) -> tuple[int, int]:
        return self.line, self.column


class _YamlTree:
    """Monta a árvore a partir dos eventos, sem construtores e sem expandir aliases.

    O tamanho que a expansão teria é somado aqui; passou do limite, o arquivo é recusado antes.
    """

    def __init__(self, notes: _Notes) -> None:
        self._notes = notes
        self._open: list[_YamlNode] = []
        self._anchors: dict[str, _YamlNode] = {}
        self._documents: list[_YamlNode] = []
        self._nodes = 0
        self._characters = 0

    def build(self, events: Iterable[Any]) -> list[_YamlNode]:
        import yaml

        for event in events:
            if isinstance(event, yaml.ScalarEvent):
                node = self._new("scalar", event)
                node.text = event.value
                node.plain = not event.style and node.tag != "!"
                node.characters = len(event.value)
                self._attach(node, node.place)
            elif isinstance(event, yaml.SequenceStartEvent):
                self._start(self._new("seq", event))
            elif isinstance(event, yaml.MappingStartEvent):
                self._start(self._new("map", event))
            elif isinstance(event, yaml.CollectionEndEvent):
                node = self._open.pop()
                node.is_open = False
                self._attach(node, node.place, counted=True)
            elif isinstance(event, yaml.AliasEvent):
                self._alias(event)
            elif isinstance(event, yaml.DocumentStartEvent):
                self._anchors = {}
        return self._documents

    def _new(self, kind: str, event: Any) -> _YamlNode:
        mark = event.start_mark
        node = _YamlNode(kind, mark.line + 1, mark.column + 1)
        if event.tag:
            node.tag = event.tag.removeprefix(_YAML_TAG)
            core = event.tag.startswith(_YAML_TAG) and node.tag in _YAML_TAGS[kind]
            if not core and event.tag != "!":
                tag = event.tag.replace(_YAML_TAG, "!!", 1)
                tag = tag if len(tag) <= 60 else tag[:60] + "…"
                raise DataError(f"Tag não aceita neste valor: {tag}", *node.place)
        if event.anchor:
            self._anchors[event.anchor] = node
        return node

    def _start(self, node: _YamlNode) -> None:
        node.is_open = True
        self._open.append(node)
        if len(self._open) > MAX_DEPTH:
            raise _too_deep(*node.place)
        self._count(1, 0, node.place)

    def _alias(self, event: Any) -> None:
        place = event.start_mark.line + 1, event.start_mark.column + 1
        target = self._anchors.get(event.anchor)
        name = event.anchor if len(event.anchor) <= 40 else event.anchor[:40] + "…"
        if target is None:
            raise DataError(f"A referência *{name} não tem âncora antes dela", *place)
        if target.is_open:
            raise DataError(f"A referência *{name} aponta para o valor que a contém", *place)
        if len(self._open) + target.height > MAX_DEPTH:
            raise _too_deep(*place)
        self._notes.add("alias", "Referência a uma âncora trocada por uma cópia do valor")
        self._attach(target, place)

    def _attach(self, node: _YamlNode, place: tuple[int, int], counted: bool = False) -> None:
        parent = self._open[-1] if self._open else None
        is_key = parent is not None and parent.kind == "map" and len(parent.children) % 2 == 0
        nodes = 0 if is_key else node.nodes  # como nos outros formatos, a chave não conta
        if not counted:
            self._count(nodes, node.characters, place)
        if parent is None:
            self._documents.append(node)
            return
        parent.children.append(node)
        parent.nodes += nodes
        parent.characters += node.characters
        parent.height = max(parent.height, node.height + (node.kind != "scalar"))

    def _count(self, nodes: int, characters: int, place: tuple[int, int]) -> None:
        self._nodes += nodes
        self._characters += characters
        if self._nodes > MAX_NODES:
            raise _too_many(*place)
        if self._characters > 2 * MAX_BYTES:
            raise DataError("As referências do YAML repetem texto demais", *place)


class _YamlValues:
    """Converte a árvore em valores, com os tipos do YAML 1.2."""

    def __init__(self, options: ReadOptions, notes: _Notes) -> None:
        self._options = options
        self._notes = notes
        self._path: list[str | int] = []

    def convert(self, node: _YamlNode) -> Value:
        if node.kind == "seq":
            return self.items(node.children)
        if node.kind == "map":
            return self._mapping(node)
        if _SURROGATE.search(node.text):
            raise DataError(_BROKEN_CHARACTER, *node.place)
        if node.tag not in ("", "!"):
            return self._tagged(node)
        return self._plain(node) if node.plain else node.text

    def items(self, nodes: list[_YamlNode]) -> list[Value]:
        result = []
        for index, node in enumerate(nodes):
            self._path.append(index)
            result.append(self.convert(node))
            self._path.pop()
        return result

    def _mapping(self, node: _YamlNode) -> dict[str, Value]:
        result: dict[str, Value] = {}
        merged: dict[str, Value] | None = None
        for key_node, item in zip(node.children[::2], node.children[1::2], strict=True):
            if key_node.is_merge:
                if merged is not None:
                    raise DataError("Chave repetida: <<", *key_node.place)
                merged = self._merge(item)
                continue
            key = self._key(key_node)
            self._path.append(key)
            if key in result:
                _repeated(self._path, self._options, self._notes, *key_node.place)
            result[key] = self.convert(item)
            self._path.pop()
        return {**merged, **result} if merged else result

    def _merge(self, node: _YamlNode) -> dict[str, Value]:
        """O que ``<<`` traz: o primeiro da lista vence, e as chaves escritas vencem todos."""
        sources = node.children if node.kind == "seq" else [node]
        if any(source.kind != "map" for source in sources):
            raise DataError("A mesclagem << só aceita objetos", *node.place)
        message = "Mesclagem << aplicada: as chaves foram copiadas para o objeto"
        self._notes.add("mesclagem", message, self._path)
        merged: dict[str, Value] = {}
        for source in sources:
            for key, value in self._mapping(source).items():
                merged.setdefault(key, value)
        return merged

    def _key(self, node: _YamlNode) -> str:
        if node.kind != "scalar":
            raise DataError("Lista ou objeto como chave não tem equivalente", *node.place)
        self._path.append(node.text)
        # O valor só interessa para saber o tipo: os avisos sobre ele não valem para a chave.
        value = _YamlValues(self._options, _Notes()).convert(node)
        if not isinstance(value, str):
            message = "Chave que era número, data, nulo ou verdadeiro/falso virou texto"
            self._notes.add("chave-nao-texto", message, self._path)
        elif node.plain and not node.tag and node.text not in "yYnN":  # "y" é coordenada
            self._warn_text(node.text)
        self._path.pop()
        return node.text

    def _plain(self, node: _YamlNode) -> Value:
        text = node.text
        if text in _YAML_NULL:
            return None
        if text in _YAML_BOOL:
            return _YAML_BOOL[text]
        number = self._number(node)
        if number is not None:
            return number
        moment = self._moment(text)
        if moment is not None:
            return moment
        self._warn_text(text)
        return text

    def _warn_text(self, text: str) -> None:
        if _looks_typed(text):
            self._notes.add(
                "texto-sem-aspas",
                "Valor sem aspas mantido como texto, igual ao escrito; programas em YAML 1.1 "
                "podem ler outra coisa (número, data ou verdadeiro/falso)",
                self._path,
            )

    def _number(self, node: _YamlNode) -> Number | None:
        text = node.text
        if len(text) > MAX_DIGITS and _YAML_LONG.fullmatch(text):
            raise _long_number(*node.place)
        if _YAML_INTEGER.fullmatch(text):
            return self._signed(text, Number(text.removeprefix("+"), True))
        if _YAML_BASE.fullmatch(text):
            return _other_base(text, self._path, self._notes, *node.place)
        if _YAML_SPECIAL.fullmatch(text):
            return Number(text.lower().replace(".", "").removeprefix("+"), False)
        match = _YAML_FLOAT.fullmatch(text)
        if match is None or not (match[2] or match[3]) or _YAML_LEADING_ZERO.fullmatch(text):
            return None
        sign, whole, fraction, exponent = match.groups()
        if fraction is not None:
            fraction = "." + (fraction or "0")
        elif exponent:
            message = "Número com expoente e sem ponto: programas em YAML 1.1 o leem como texto"
            self._notes.add("expoente-sem-ponto", message, self._path)
        text = f"{sign.replace('+', '')}{whole or '0'}{fraction or ''}{exponent or ''}"
        return self._signed(node.text, Number(text, False))

    def _signed(self, text: str, number: Number) -> Number:
        if text.startswith("+"):
            message = "Número com sinal de mais, que não é mantido; telefone precisa de aspas"
            self._notes.add("sinal-de-mais", message, self._path)
        return number

    def _moment(self, text: str) -> Moment | None:
        match = _YAML_MOMENT.fullmatch(text)
        if match is None:
            return None
        try:
            datetime.fromisoformat(text.upper())
        except ValueError:
            return None
        return _moment("data-hora" if match["time"] else "data", text, self._path, self._notes)

    def _tagged(self, node: _YamlNode) -> Value:
        text = node.text
        value: Value = None
        if node.tag == "str":
            return text
        if node.tag == "null" and text in _YAML_NULL:
            return None
        if node.tag == "bool" and text in _YAML_BOOL:
            return _YAML_BOOL[text]
        if node.tag in ("int", "float"):
            value = self._number(node)
            if node.tag == "int" and value is not None and not value.integer:
                value = None
            elif node.tag == "float" and value is not None and value.integer:
                value = Number(value.text + ".0", False)
        elif node.tag == "timestamp":
            value = self._moment(text)
        if value is None:
            raise DataError(f"O valor não combina com a tag !!{node.tag}", *node.place)
        return value


def _looks_typed(text: str) -> bool:
    """Diz se um leitor de YAML 1.1 daria outro tipo a este texto sem aspas."""
    import yaml

    if text in ("y", "Y", "n", "N") or _YAML_LEADING_ZERO.fullmatch(text):
        return True
    resolvers = yaml.SafeLoader.yaml_implicit_resolvers.get(text[0], ())
    return any(tag in _YAML_11_TAGS and pattern.match(text) for tag, pattern in resolvers)


# CSV

_DELIMITERS = {",": ",", ";": ";", "tab": "\t", "|": "|"}
_CSV_QUOTED = re.compile(r'"(?:[^"]++|"")*+')
_CSV_LOCK = threading.Lock()  # csv.field_size_limit vale para o processo todo
_TYPED_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*+)(?:\.[0-9]++)?")
_TYPES_NOTICE = (
    "Texto lido como número, a pedido, com o ponto como separador decimal; "
    "códigos longos e com zero à esquerda continuam texto"
)


def _read_csv(text: str, options: ReadOptions, notes: _Notes) -> Value:
    import csv

    if not text.strip():
        raise DataError("O arquivo está vazio; a primeira linha precisa ter os nomes das colunas")
    with _CSV_LOCK:
        previous = csv.field_size_limit(MAX_BYTES)
        try:
            delimiter = _DELIMITERS.get(options.delimiter) or _guess_delimiter(text)
            rows = _csv_records(text, delimiter, notes)
        finally:
            csv.field_size_limit(previous)
    if options.detect_types:
        _detect_columns(rows, notes)
    return rows


def _csv_rows(text: str, delimiter: str) -> Iterator[tuple[int, list[str]]]:
    """Cada registro com a linha em que começa. ``newline=""`` mantém as quebras como estão."""
    import csv

    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
    line = 1
    try:
        for row in reader:
            yield line, row
            line = reader.line_num + 1
    except csv.Error:
        raise _csv_error(text, delimiter, line) from None


def _csv_records(text: str, delimiter: str, notes: _Notes) -> list[Value]:
    header: list[str] = []
    records: list[Value] = []
    nodes = 1
    for line, row in _csv_rows(text, delimiter):
        if not row:
            notes.add("linha-em-branco", "Linha em branco ignorada", loss=True)
            continue
        if not header:
            _check_header(text, delimiter, line, row)
            header = row
            continue
        if len(row) != len(header):
            starts, _ = _csv_fields(text, _line_start(text, line), delimiter)
            offset = starts[min(len(row), len(header) + 1) - 1]
            raise DataError(
                f"O cabeçalho tem {len(header)} colunas, mas esta linha tem {len(row)}",
                *_position(text, offset),
            )
        nodes += 1 + len(row)
        if nodes > MAX_NODES:
            raise _too_many(line, 1)
        records.append(dict(zip(header, row, strict=True)))
    if not records:
        message = "O arquivo só tem o cabeçalho: os nomes das colunas não aparecem no resultado"
        notes.add("so-cabecalho", message, loss=True)
    return records


def _check_header(text: str, delimiter: str, line: int, header: list[str]) -> None:
    seen: set[str] = set()
    for index, name in enumerate(header):
        if name.strip() and name not in seen:
            seen.add(name)
            continue
        starts, _ = _csv_fields(text, _line_start(text, line), delimiter)
        problem = f"Coluna repetida: {_path([name])}" if name.strip() else "Coluna sem nome"
        raise DataError(problem, *_position(text, starts[index]))


def _guess_delimiter(text: str) -> str:
    """O separador que dá o mesmo número de colunas em todas as linhas; na dúvida, pergunta."""
    several: list[tuple[str, bool]] = []
    single: list[bool] = []
    for delimiter in _DELIMITERS.values():
        width = 0
        regular = True
        try:
            for _, row in _csv_rows(text, delimiter):
                width = width or len(row)
                if row and len(row) != width:
                    regular = False
                    break
        except DataError:
            regular = False
        if width > 1:
            several.append((delimiter, regular))
        elif width == 1:
            single.append(regular)
    chosen = [delimiter for delimiter, regular in several if regular]
    chosen = chosen or [delimiter for delimiter, _ in several]
    if len(chosen) == 1:
        return chosen[0]
    if not chosen and (all(single) or not any(single)):
        return ","  # uma coluna só, ou erro que a leitura vai apontar
    raise DataError("Não deu para ter certeza do separador das colunas. Escolha-o e tente de novo.")


def _csv_fields(text: str, position: int, delimiter: str) -> tuple[list[int], int | None]:
    """Onde começa cada campo do registro e, se houver, onde as aspas estão erradas."""
    starts = []
    separator = re.compile(rf"[{re.escape(delimiter)}\r\n]")
    while True:
        starts.append(position)
        quoted = _CSV_QUOTED.match(text, position)
        if quoted:
            if quoted.end() == len(text):
                return starts, position
            position = quoted.end() + 1
            if position < len(text) and not separator.match(text, position):
                return starts, position
        else:
            found = separator.search(text, position)
            position = found.start() if found else len(text)
        if text[position : position + 1] != delimiter:
            return starts, None
        position += 1


def _csv_error(text: str, delimiter: str, line: int) -> DataError:
    start = _line_start(text, line)
    _, fault = _csv_fields(text, start, delimiter)
    if fault is None:
        return DataError("CSV inválido", line, 1)
    message = "Aspas abertas e não fechadas"
    if text[fault - 1 : fault] == '"' and fault > start:
        message = "Texto depois das aspas de fechamento; aspas dentro do valor vão em dobro"
    return DataError(message, *_position(text, fault))


def _line_start(text: str, line: int) -> int:
    lines = io.StringIO(text, newline="")
    return sum(len(next(lines)) for _ in range(line - 1))


def _typed_number(text: str) -> Number | None:
    """Só o que é número sem dúvida. De 11 dígitos em diante pode ser CPF, telefone ou cartão."""
    match = _TYPED_NUMBER.fullmatch(text)
    if match is None or text.startswith("-") and not text.strip("-0."):
        return None
    integer = "." not in text
    if sum(map(str.isdigit, text)) > (10 if integer else 15):
        return None
    return Number(text, integer)


def _detect_columns(rows: list[Value], notes: _Notes) -> None:
    """Decide pela coluna inteira: um CEP não vira número só na linha em que não começa com zero."""
    for name in list(rows[0]) if rows else []:
        numbers = [_typed_number(row[name]) for row in rows]
        filled = [number for number, row in zip(numbers, rows, strict=True) if row[name]]
        if not filled or None in filled:
            continue
        for index, number in enumerate(numbers):
            if number is not None:
                rows[index][name] = number
                notes.add("tipo-detectado", _TYPES_NOTICE, [index, name])


# XML

_XML_SPACES = " \t\r\n"
_XML_ERRORS = {
    "XML_ERROR_NO_ELEMENTS": "O arquivo não tem nenhum elemento",
    "XML_ERROR_INVALID_TOKEN": "Caractere que o XML não aceita aqui; & e < vão como &amp; e &lt;",
    "XML_ERROR_UNCLOSED_TOKEN": "Marcação sem o fechamento",
    "XML_ERROR_TAG_MISMATCH": "O fechamento não corresponde ao último elemento aberto",
    "XML_ERROR_DUPLICATE_ATTRIBUTE": "Atributo repetido no mesmo elemento",
    "XML_ERROR_JUNK_AFTER_DOC_ELEMENT": "Há conteúdo depois do elemento raiz",
    "XML_ERROR_UNDEFINED_ENTITY": "Entidade não definida; só valem &amp; &lt; &gt; &quot; e &apos;",
    "XML_ERROR_UNCLOSED_CDATA_SECTION": "Trecho CDATA sem o fechamento",
    "XML_ERROR_MISPLACED_XML_PI": "A declaração <?xml precisa ser a primeira coisa do arquivo",
    "XML_ERROR_XML_DECL": "Declaração <?xml inválida",
    "XML_ERROR_BAD_CHAR_REF": "Código de caractere que o XML não aceita",
    "XML_ERROR_UNKNOWN_ENCODING": "Codificação desconhecida. Salve o arquivo em UTF-8.",
    "XML_ERROR_INCORRECT_ENCODING": "A codificação declarada não é a do arquivo",
}


def _read_xml(data: bytes | str, options: ReadOptions, notes: _Notes) -> Value:
    from xml.parsers import expat

    if isinstance(data, str):  # o texto já foi decodificado: vale UTF-8, e não a declaração
        parser = expat.ParserCreate("utf-8")
        data = data.encode()
    else:
        parser = expat.ParserCreate()
    reader = _XmlReader(parser, options, notes)
    try:
        parser.Parse(data, True)
    except expat.ExpatError as error:
        name = next((name for name in _XML_ERRORS if _expat_code(name) == error.code), "")
        message = _XML_ERRORS.get(name, "XML inválido")
        raise DataError(message, error.lineno, error.offset + 1) from None
    except DataError:
        raise
    except (ValueError, LookupError):  # codificação que o Python não tem ou de vários bytes
        raise DataError(
            "A codificação declarada não é aceita. Salve o arquivo em UTF-8.", 1, 1
        ) from None
    return reader.result


def _expat_code(name: str) -> int:
    from xml.parsers.expat import errors

    return errors.codes[getattr(errors, name)]


@dataclass(slots=True)
class _XmlElement:
    name: str
    preserve: bool  # xml:space="preserve"
    values: dict[str, Value]  # atributos e, depois, filhos
    texts: list[str] = field(default_factory=list)
    repeated: set[str] = field(default_factory=set)
    last: str = ""
    has_children: bool = False


class _XmlReader:
    """Converte por eventos. Atributo em ``@nome``, texto em ``#text``, irmãos iguais em lista."""

    def __init__(self, parser: Any, options: ReadOptions, notes: _Notes) -> None:
        self.result: Value = None
        self._parser = parser
        self._detect = options.detect_types
        self._notes = notes
        self._open: list[_XmlElement] = []
        self._path: list[str | int] = []
        self._nodes = 0
        parser.buffer_text = True
        parser.StartDoctypeDeclHandler = self._doctype
        parser.StartElementHandler = self._start
        parser.EndElementHandler = self._end
        parser.CharacterDataHandler = self._text
        parser.CommentHandler = self._comment
        parser.ProcessingInstructionHandler = self._instruction

    def _place(self) -> tuple[int, int]:
        return self._parser.CurrentLineNumber, self._parser.CurrentColumnNumber + 1

    def _doctype(self, *_: object) -> None:
        # Chamado antes de qualquer entidade ser declarada: nada chega a ser lido nem expandido.
        raise DataError("XML com DOCTYPE não é aceito, por segurança", *self._place())

    def _comment(self, _: str) -> None:
        self._notes.add("comentario", _COMMENT, loss=True)

    def _instruction(self, *_: str) -> None:
        message = "Instrução de processamento do XML descartada"
        self._notes.add("instrucao-xml", message, self._path, loss=True)

    def _text(self, text: str) -> None:
        self._open[-1].texts.append(text)

    def _start(self, name: str, attributes: dict[str, str]) -> None:
        self._nodes += 1 + len(attributes)
        if self._nodes > MAX_NODES:
            raise _too_many(*self._place())
        if len(self._open) >= MAX_DEPTH:
            raise _too_deep(*self._place())
        self._path.append(name)
        preserve = bool(self._open) and self._open[-1].preserve
        if "xml:space" in attributes:
            preserve = attributes["xml:space"] == "preserve"
        if ":" in name or any(key == "xmlns" or ":" in key for key in attributes):
            message = "Namespace do XML: o prefixo ficou como parte do nome"
            self._notes.add("namespace", message, self._path)
        values: dict[str, Value] = {}
        for key, text in attributes.items():
            self._path.append(f"@{key}")
            values[f"@{key}"] = self._scalar(text)
            self._path.pop()
        self._open.append(_XmlElement(name, preserve, values))

    def _end(self, _: str) -> None:
        element = self._open.pop()
        value = self._value(element)
        self._path.pop()
        if self._open:
            self._add_child(self._open[-1], element.name, value)
        else:
            self.result = {element.name: value}

    def _value(self, element: _XmlElement) -> Value:
        text = "".join(element.texts)
        if element.has_children:
            self._note_single(element)
            if not element.preserve and not text.strip(_XML_SPACES):
                text = ""  # só a indentação entre os elementos
            elif text:
                message = (
                    "Texto misturado com elementos: a posição dele entre os elementos se perde"
                )
                self._notes.add("texto-misturado", message, self._path, loss=True)
        elif not element.values:
            return self._scalar(text)
        if text:
            element.values["#text"] = self._scalar(text)
        return element.values

    def _note_single(self, element: _XmlElement) -> None:
        names = (name for name in element.values if not name.startswith("@"))
        if "elemento-unico" not in self._notes and any(n not in element.repeated for n in names):
            message = "Elemento que aparece uma vez só não vira lista, mesmo que pudesse se repetir"
            self._notes.add("elemento-unico", message)

    def _add_child(self, parent: _XmlElement, name: str, value: Value) -> None:
        parent.has_children = True
        if name not in parent.values:
            parent.values[name] = value
        else:
            if parent.last != name:
                message = (
                    "Elementos repetidos e intercalados com outros: a ordem entre eles se perde"
                )
                self._notes.add("ordem-xml", message, [*self._path, name], loss=True)
            if name in parent.repeated:
                parent.values[name].append(value)
            else:
                parent.repeated.add(name)
                parent.values[name] = [parent.values[name], value]
        parent.last = name

    def _scalar(self, text: str) -> Value:
        number = _typed_number(text) if self._detect else None
        if number is None:
            return text
        self._notes.add("tipo-detectado", _TYPES_NOTICE, self._path)
        return number


_READERS: dict[str, Callable[..., Value]] = {
    "json": _read_json,
    "yaml": _read_yaml,
    "toml": _read_toml,
    "csv": _read_csv,
    "xml": _read_xml,
}
