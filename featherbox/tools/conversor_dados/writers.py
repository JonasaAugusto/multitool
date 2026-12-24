"""Escrita de JSON, YAML, TOML, CSV e XML, sem perda silenciosa.

São dois passos. ``prepare`` adapta o valor ao que o destino comporta e avisa cada mudança, com o
caminho. ``render`` só escreve o que recebeu. Assim o resultado relido tem de ser igual ao valor
preparado, e é isso que ``logic.convert`` confere.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .model import FORMATS, MAX_DEPTH, MAX_NODES, DataError, Moment, Notice, Number, Value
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
        self.notices.append(Notice(loss, code, message, self._place()))

    def _place(self) -> str:
        # Só o começo aparece; examinar uma chave de megabytes a cada aviso travaria a conversão.
        return _path([part if isinstance(part, int) else part[:41] for part in self._path])

    def refuse(self, message: str) -> DataError:
        place = _SURROGATE.sub("\ufffd", self._place())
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


# YAML

_YAML_TAG = "tag:yaml.org,2002:"
# Na dúvida, aspas: cobre o que o YAML 1.1 ou o 1.2 leria como outro tipo.
_YAML_QUOTED = re.compile(
    r"[-+.~<=0-9]|(?:y|n|yes|no|on|off|true|false|null)\Z|[^\n]*[\x85\u2028\u2029]", re.IGNORECASE
)
# Bloco "|" só para texto simples de várias linhas; com o resto, aspas e códigos de escape.
_YAML_BLOCK = re.compile(
    r"(?=[^\n]*\n)[^\s\x00-\x1f](?:[^\x00-\x09\x0b-\x1f\x7f-\x9f\u2028\u2029])*"
)
_YAML_FRACTION = 100  # casas nos segundos que o leitor de YAML aceita


class _YamlAdapter(_Adapter):
    def moment(self, moment: Moment) -> Value:
        fraction = moment.text.partition(".")[2]
        if moment.kind != "hora" and len(re.match("[0-9]*", fraction)[0]) <= _YAML_FRACTION:
            return moment
        self.note("data-texto", _DATE_LOSS)
        return moment.text


def _render_yaml(value: Value, options: WriteOptions, out: _Output) -> None:
    import yaml

    yaml.serialize(
        _yaml_node(value, is_root=True),
        out,
        Dumper=yaml.SafeDumper,  # o emissor em C trocaria emoji por código
        indent=max(options.indent, 2),
        width=float("inf"),
        allow_unicode=True,
    )


def _yaml_node(value: Value, is_root: bool = False) -> Any:
    """Um nó novo por valor: assim nunca sai âncora nem alias."""
    import yaml

    if isinstance(value, dict):
        pairs = [(_yaml_text(key, False), _yaml_node(item)) for key, item in value.items()]
        return yaml.MappingNode(_YAML_TAG + "map", pairs, flow_style=False)
    if isinstance(value, list):
        items = [_yaml_node(item) for item in value]
        return yaml.SequenceNode(_YAML_TAG + "seq", items, flow_style=False)
    if isinstance(value, str):
        return _yaml_text(value, not is_root)
    if value is None:
        return yaml.ScalarNode(_YAML_TAG + "null", "null")
    if isinstance(value, bool):
        return yaml.ScalarNode(_YAML_TAG + "bool", "true" if value else "false")
    if isinstance(value, Moment):
        return yaml.ScalarNode(_YAML_TAG + "timestamp", value.text)
    if value.integer:
        return yaml.ScalarNode(_YAML_TAG + "int", value.text)
    return yaml.ScalarNode(_YAML_TAG + "float", _yaml_float(value.text))


def _yaml_text(text: str, block: bool) -> Any:
    import yaml

    style = None
    if "\n" in text:
        is_plain = block and _YAML_BLOCK.fullmatch(text) and " \n" not in text and text[-1] != " "
        style = "|" if is_plain else '"'
    elif _YAML_QUOTED.match(text):
        style = '"'
    return yaml.ScalarNode(_YAML_TAG + "str", text, style=style)


def _yaml_float(text: str) -> str:
    """Com ponto e com sinal no expoente: sem eles, o YAML 1.1 lê texto."""
    if text in ("nan", "inf", "-inf"):
        return text.replace("inf", ".inf").replace("nan", ".nan")
    mantissa, _, exponent = text.lower().partition("e")
    if "." not in mantissa:
        mantissa += ".0"
    if not exponent:
        return mantissa
    return f"{mantissa}e{exponent if exponent[0] in '+-' else '+' + exponent}"


# TOML


class _TomlAdapter(_Adapter):
    def root(self, value: Value) -> Value:
        if isinstance(value, dict):
            return self.adapt(value)
        self.note("raiz-itens", 'O TOML precisa de um objeto: o conteúdo foi para a chave "itens"')
        if value is None and self._options.nulls == "omitir":
            self._note_omitted()
            return {}
        return {"itens": self.adapt(value)}

    def mapping(self, value: dict[str, Value]) -> Value:
        self._check_order(value)
        if self._options.nulls == "omitir":
            for key, item in value.items():
                if item is None:
                    self._path.append(key)
                    self.text(key)
                    self._note_omitted()
                    self._path.pop()
            value = {key: item for key, item in value.items() if item is not None}
        return super().mapping(value)

    def _note_omitted(self) -> None:
        self.note(
            "nulo-omitido", "Campo sem valor (nulo) ficou de fora: o TOML não tem nulo", loss=True
        )

    def sequence(self, value: list[Value]) -> Value:
        if len({_toml_type(item) for item in value}) > 1:
            message = "Lista com tipos misturados: programas com TOML anterior ao 1.0 a recusam"
            self.note("lista-mista", message)
        return super().sequence(value)

    def null(self) -> Value:
        if self._options.nulls == "omitir":
            raise self.refuse(
                "O TOML não tem nulo, e tirá-lo da lista mudaria a posição dos outros valores"
            )
        self.note("nulo-vazio", "Nulo virou texto vazio", loss=True)
        return ""

    def number(self, number: Number) -> Value:
        if number.integer:
            if not -(2**63) <= int(number.text) < 2**63:
                raise self.refuse("Inteiro fora dos 64 bits que o TOML aceita")
            return number
        try:
            _toml_value(number)
        except ArithmeticError:
            raise self.refuse("Expoente grande demais para o TOML") from None
        return super().number(number)

    def moment(self, moment: Moment) -> Value:
        fraction = _LONG_FRACTION.search(moment.text)
        if fraction is None:
            return moment
        if fraction[2].strip("0"):
            message = "Casas dos segundos depois da sexta foram cortadas"
            self.note("fracao-cortada", message, loss=True)
        return Moment(moment.kind, _LONG_FRACTION.sub(r"\1", moment.text))

    def _check_order(self, value: dict[str, Value]) -> None:
        """O ``tomli_w`` põe os valores simples antes das tabelas; lista curta é valor simples."""
        seen_table = False
        for item in value.values():
            is_tables = isinstance(item, list) and item and all(isinstance(x, dict) for x in item)
            if seen_table and item is not None and not isinstance(item, dict):
                message = (
                    "Chaves podem mudar de ordem: no TOML, valores simples vêm antes das tabelas"
                )
                self.note("ordem-chaves", message)
                return
            seen_table = seen_table or isinstance(item, dict) or bool(is_tables)


_LONG_FRACTION = re.compile(r"(\.[0-9]{6})([0-9]+)")


def _toml_type(value: Value) -> str:
    if isinstance(value, Number):
        return "inteiro" if value.integer else "decimal"
    return value.kind if isinstance(value, Moment) else type(value).__name__


def _toml_value(value: Value) -> Any:
    from datetime import date, datetime, time
    from decimal import Decimal

    if isinstance(value, dict):
        return {key: _toml_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_toml_value(item) for item in value]
    if isinstance(value, Number):
        return int(value.text) if value.integer else Decimal(value.text)
    if isinstance(value, Moment):
        kinds = {"data": date, "hora": time, "data-hora": datetime}
        return kinds[value.kind].fromisoformat(value.text)
    return value


def _render_toml(value: Value, options: WriteOptions, out: _Output) -> None:
    import tomli_w

    tomli_w.dump(_toml_value(value), out, indent=options.indent)


# CSV e XML: os dois só guardam texto


class _TextAdapter(_Adapter):
    """``scalar`` transforma qualquer valor simples em texto e avisa o tipo que se perde."""

    def scalar(self, value: Value) -> str:
        if value is None:
            return self.empty()
        if isinstance(value, bool):
            self._note_type()
            return "true" if value else "false"
        if isinstance(value, Moment):
            self.note("data-texto", _DATE_LOSS, loss=True)
            return value.text
        if isinstance(value, Number):
            if value.text in ("nan", "inf", "-inf"):
                message = "NaN ou infinito virou texto: o formato de destino não tem números"
                self.note("nao-numero", message, loss=True)
            else:
                self._note_type()
            return value.text
        return self.text(value)

    def empty(self) -> str:
        raise NotImplementedError

    def _note_type(self) -> None:
        message = "Número ou verdadeiro/falso virou texto: o formato de destino não guarda tipos"
        self.note("tipo-texto", message)


_CSV_SHAPE = (
    "O CSV precisa de uma lista de objetos, um por linha, como "
    '[{"nome": "Ana"}, {"nome": "Bia"}], ou de um objeto que só contenha essa lista'
)
_CSV_NUMBER = re.compile(r"[-+]?[0-9]+(?:[.,][0-9]+)?(?:[eE][-+]?[0-9]+)?")


class _CsvAdapter(_TextAdapter):
    def root(self, value: Value) -> Value:
        rows = self._find_rows(value)
        columns = list(dict.fromkeys(key for row in rows for key in row))
        if not columns:
            raise DataError("Não há nenhuma coluna para escrever no CSV")
        for name in columns:
            if not name.strip():
                raise self.refuse("O CSV não aceita coluna sem nome")
            self._note_formula(self.text(name))
        # Objetos com chaves todas diferentes dariam uma tabela enorme e quase vazia.
        if 1 + len(rows) * (1 + len(columns)) > MAX_NODES:
            raise DataError(f"A tabela teria {len(rows)} linhas e {len(columns)} colunas: é demais")
        return [self._row(index, row, columns) for index, row in enumerate(rows)]

    def _find_rows(self, value: Value) -> list[dict[str, Value]]:
        while isinstance(value, dict) and len(value) == 1:
            [(key, value)] = value.items()
            self._path.append(key)
        if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
            raise DataError(_CSV_SHAPE)
        if not value:
            raise DataError("A lista está vazia: não há colunas nem linhas para o CSV")
        if self._path:
            message = "Nome da lista descartado: o CSV só guarda as linhas"
            self.note("nome-da-lista", message, loss=True)
        return value

    def _row(self, index: int, row: dict[str, Value], columns: list[str]) -> dict[str, Value]:
        self._path.append(index)
        if list(row) != [name for name in columns if name in row]:
            self.note("ordem-chaves", _ORDER)
        result: dict[str, Value] = {}
        for name in columns:
            self._path.append(name)
            result[name] = self._cell(row.get(name))
            self._path.pop()
        self._path.pop()
        return result

    def _cell(self, value: Value) -> str:
        if isinstance(value, dict | list):
            self.note("celula-json", "Lista ou objeto escrito como JSON dentro da célula")
            nested = _JsonAdapter(self._options)
            nested.notices, nested._path = self.notices, self._path
            out = _Output()
            _json_value(nested.adapt(value), 0, 0, out)
            return "".join(out.pieces)
        text = self.scalar(value)
        self._note_formula(text)
        return text

    def _note_formula(self, text: str) -> None:
        if text.startswith(("=", "+", "-", "@", "\t", "\r")) and not _CSV_NUMBER.fullmatch(text):
            message = (
                "Célula que começa com =, +, - ou @: a planilha pode executá-la como fórmula. "
                "O dado não foi alterado"
            )
            self.note("formula", message)

    def empty(self) -> str:
        message = "Campo nulo ou ausente virou célula vazia, igual à de um texto vazio"
        self.note("celula-vazia", message, loss=True)
        return ""


def _render_csv(value: Value, options: WriteOptions, out: _Output) -> None:
    delimiter = "\t" if options.delimiter == "tab" else options.delimiter
    # Também entre aspas: BOM no começo do arquivo, e espaço nas pontas, que alguns programas tiram.
    special = re.compile(rf'[{re.escape(delimiter)}"\r\n\ufeff]|^\s|\s\Z')

    def field(text: str) -> str:
        return '"' + text.replace('"', '""') + '"' if special.search(text) else text

    for row in [list(value[0]), *(row.values() for row in value)]:
        line = delimiter.join(map(field, row))
        out.write((line or '""') + "\r\n")  # linha vazia seria ignorada na leitura


# XML

_XML_BLANK = " \t\r\n"
_XML_ILLEGAL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
_XML_START = (
    "A-Z_a-z\xc0-\xd6\xd8-\xf6\xf8-\u02ff\u0370-\u037d\u037f-\u1fff\u200c\u200d"
    "\u2070-\u218f\u2c00-\u2fef\u3001-\ud7ff\uf900-\ufdcf\ufdf0-\ufffd"
)
_XML_NAME = re.compile(rf"[{_XML_START}][{_XML_START}\-.0-9\xb7\u0300-\u036f\u203f\u2040]*")
_XML_RESERVED = ("http://www.w3.org/XML/1998/namespace", "http://www.w3.org/2000/xmlns/")


def _is_xml_name(name: str) -> bool:
    """A norma, com o expat por cima: ele ainda recusa algumas letras aceitas desde 2008."""
    from xml.parsers import expat

    if not _XML_NAME.fullmatch(name):
        return False
    if name.isascii():
        return True
    try:
        expat.ParserCreate("utf-8").Parse(f"<{name}/>".encode(), True)
    except expat.ExpatError:
        return False
    return True


def _declared(value: Value) -> frozenset[str]:
    """Prefixos de namespace que o próprio elemento declara em ``@xmlns:prefixo``."""
    if not isinstance(value, dict):
        return frozenset()
    names = ((key.removeprefix("@xmlns:"), item) for key, item in value.items())
    return frozenset(
        name
        for name, item in names
        if f"@xmlns:{name}" in value
        and isinstance(item, str)
        and item
        and item not in _XML_RESERVED
        and not name.lower().startswith("xml")
        and _is_xml_name(name)
    )


class _XmlAdapter(_TextAdapter):
    """Segue a convenção do leitor: ``@nome`` é atributo, ``#text`` é texto, lista se repete."""

    def __init__(self, options: WriteOptions) -> None:
        super().__init__(options)
        self._prefixes: Counter[str] = Counter()  # de namespace, declarados até este elemento

    def root(self, value: Value) -> Value:
        if isinstance(value, dict) and len(value) == 1:
            [(name, item)] = value.items()
            if not isinstance(item, list) and self._is_name(name, item):
                self._path.append(name)
                return {name: self._element(item, False)}
        message = 'O XML precisa de um único elemento raiz: o conteúdo foi para o elemento "raiz"'
        self.note("elemento-raiz", message)
        return {"raiz": self._element(value, False)}

    def text(self, text: str) -> str:
        if _XML_ILLEGAL.search(text):
            raise self.refuse("Caractere de controle, que o XML não aceita")
        return super().text(text)

    def empty(self) -> str:
        self.note("nulo-vazio", "Nulo virou vazio, igual a um texto vazio", loss=True)
        return ""

    def _is_name(self, name: str, item: Value = None) -> bool:
        """Prefixo só vale se este elemento (``item``) ou um dos que o contêm o declarou."""
        prefix, colon, local = name.rpartition(":")
        if not _is_xml_name(local):
            return False
        return not colon or prefix in self._prefixes or prefix in _declared(item)

    def _is_attribute(self, key: str, item: Value, own: frozenset[str]) -> bool:
        if not key.startswith("@") or isinstance(item, dict | list):
            return False
        name = key[1:]
        if name.startswith("xmlns:"):
            return name[6:] in own
        if name == "xmlns":
            return isinstance(item, str) and item not in _XML_RESERVED
        if name.startswith("xml:"):
            return _is_xml_name(name[4:])
        return self._is_name(name)

    def _element(self, value: Value, preserve: bool, label: str | None = None) -> Value:
        """O elemento como o leitor o devolve. ``label``: nome original, que não cabe no XML."""
        result: dict[str, Value] = {} if label is None else {"@nome": label}
        is_list = isinstance(value, list)
        if is_list:
            if value:
                value = {"item": value}
            else:
                self.note("lista-vazia", "Lista vazia virou elemento vazio", loss=True)
                return result or ""
        if not isinstance(value, dict):
            text = self.scalar(value)
            if not result:
                return text
            return {**result, "#text": text} if text else result
        self._check_depth()
        if not value:
            return self._empty_object(result)
        own = _declared(value)
        self._prefixes.update(own)
        if not isinstance(value.get("@xml:space", []), dict | list):
            preserve = value["@xml:space"] == "preserve"
        text = None
        order: list[str] = []  # chaves originais, na ordem em que saem
        children: dict[str, list[tuple[str, Value]]] = {}
        for key, item in value.items():
            if not is_list:  # o caminho dos avisos é o do dado original, sem o "item"
                self._path.append(key)
            if key not in result and self._is_attribute(key, item, own):
                result[key] = self.scalar(item)
                order.append(key)
            elif key == "#text" and not isinstance(item, dict | list):
                text = self.scalar(item)
            else:
                self._children(key, item, preserve, children)
            if not is_list:
                self._path.pop()
        for prefix in own:
            self._prefixes[prefix] -= 1
            if not self._prefixes[prefix]:
                del self._prefixes[prefix]
        for name, items in children.items():
            result[name] = items[0][1] if len(items) == 1 else [item for _, item in items]
            order += dict.fromkeys(key for key, _ in items)
        if text is not None:
            order.append("#text")
        if order != list(value):
            self.note("ordem-chaves", _ORDER)
        return self._with_text(result, text, bool(children) and not preserve, label is not None)

    def _children(
        self,
        key: str,
        item: Value,
        preserve: bool,
        children: dict[str, list[tuple[str, Value]]],
    ) -> None:
        items = item if isinstance(item, list) and item else [item]
        name, label = key, None
        if not all(self._is_name(key, each) for each in items):
            message = 'Nome que o XML não aceita foi para o atributo "nome" de um elemento "campo"'
            self.note("nome-invalido", message)
            name, label = "campo", self.text(key)
        if items is item and len(items) == 1:
            message = "Lista com um item só virou elemento único: na volta, não será lista"
            self.note("lista-unica", message, loss=True)
        found = children.setdefault(name, [])
        for index, each in enumerate(items):
            if items is item:
                self._path.append(index)
            if isinstance(each, list) and (each or items is item):
                self.note("lista-em-lista", 'Lista dentro de lista virou elementos "item"')
            found.append((key, self._element(each, preserve, label)))
            if items is item:
                self._path.pop()

    def _empty_object(self, result: dict[str, Value]) -> Value:
        self.note("objeto-vazio", "Objeto vazio virou elemento vazio", loss=True)
        return result or ""

    def _with_text(
        self, result: dict[str, Value], text: str | None, strip: bool, is_labeled: bool
    ) -> Value:
        if text is None:
            return result
        is_alone = len(result) == int(is_labeled)  # fora o "@nome", não há mais nada
        if not text or strip and not text.strip(_XML_BLANK):
            self._path.append("#text")
            self.note("texto-em-branco", "Texto vazio ou só com espaços descartado", loss=True)
            self._path.pop()
            return self._empty_object(result) if is_alone else result
        if is_alone:
            self.note("so-texto", 'Objeto só com "#text" virou texto simples')
        if not result:
            return text
        result["#text"] = text
        return result


def _render_xml(value: Value, options: WriteOptions, out: _Output) -> None:
    out.write('<?xml version="1.0" encoding="UTF-8"?>\n')
    [(name, item)] = value.items()
    _xml_element(name, item, "\n" + " " * options.indent if options.indent else "", 0, out)
    out.write("\n")


def _xml_element(name: str, value: Value, indent: str, level: int, out: _Output) -> None:
    if isinstance(value, str):
        value = {"#text": value}
    attributes = [key for key in value if key.startswith("@")]
    text = value.get("#text", "")
    children = [key for key in value if not key.startswith("@") and key != "#text"]
    if text or value.get("@xml:space") == "preserve":
        indent = ""  # aqui dentro, o recuo faria parte do texto
    out.write(f"<{name}")
    for key in attributes:
        out.write(f' {key[1:]}="{_xml_escape(value[key], _XML_IN_ATTRIBUTE)}"')
    if not text and not children:
        out.write("/>")
        return
    out.write(">" + _xml_escape(text, _XML_IN_TEXT))
    for key in children:
        items = value[key] if isinstance(value[key], list) else [value[key]]
        for item in items:
            out.write(indent and indent + indent[1:] * level)
            _xml_element(key, item, indent, level + 1, out)
    if children and indent:
        out.write("\n" + indent[1:] * level)
    out.write(f"</{name}>")


_XML_IN_TEXT = {"&": "&amp;", "<": "&lt;", ">": "&gt;", "\r": "&#13;"}
_XML_IN_ATTRIBUTE = {**_XML_IN_TEXT, '"': "&quot;", "\t": "&#9;", "\n": "&#10;"}


def _xml_escape(text: str, codes: dict[str, str]) -> str:
    return text.translate(str.maketrans(codes))


_ADAPTERS: dict[str, Callable[[WriteOptions], Any]] = {
    "json": _JsonAdapter,
    "yaml": _YamlAdapter,
    "toml": _TomlAdapter,
    "csv": _CsvAdapter,
    "xml": _XmlAdapter,
}

_RENDERERS: dict[str, Callable[[Value, WriteOptions, _Output], None]] = {
    "json": _render_json,
    "yaml": _render_yaml,
    "toml": _render_toml,
    "csv": _render_csv,
    "xml": _render_xml,
}
