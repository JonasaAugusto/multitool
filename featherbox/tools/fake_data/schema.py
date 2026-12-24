"""Esquema dos dados fictícios: validação, descrição e inferência (só biblioteca padrão).

O esquema vem da IA ou de um arquivo de terceiros: aqui ele é tratado como dado não confiável. Nada
dele é executado, e tamanho, quantidade e tipo de cada campo têm limite.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Any

from featherbox_kit.prompts import as_text

TYPES = (
    "sequencia", "inteiro", "decimal", "booleano", "opcao", "texto", "nome", "email", "telefone",
    "cpf", "cnpj", "cep", "cidade", "uf", "endereco", "empresa", "data", "data_hora", "uuid",
    "url", "modelo", "objeto", "lista",
)  # fmt: skip
CONTAINERS = ("objeto", "lista")

MAX_RECORDS = 10_000
MAX_FIELDS = 60  # com os aninhados
MAX_DEPTH = 3  # objetos e listas, um dentro do outro
MAX_CELLS = 500_000
MAX_CHOICES = 500
MAX_TEXT = 500  # caracteres de uma opção ou de um modelo
MAX_NAME = 64
MAX_WORDS = 100
MAX_ITEMS = 100
_MAX_SCALED = 2**53  # até aqui um número de ponto flutuante representa todo inteiro
_FIRST_DAY, _LAST_DAY = date(2020, 1, 1), date(2025, 12, 31)

_OPTIONS = {
    "sequencia": ("minimo",),
    "inteiro": ("minimo", "maximo", "unico"),
    "decimal": ("minimo", "maximo", "casas", "unico"),
    "opcao": ("opcoes", "unico"),
    "texto": ("minimo", "maximo", "unico"),
    "data": ("inicio", "fim", "unico"),
    "data_hora": ("inicio", "fim", "unico"),
    "modelo": ("modelo", "unico"),
    "objeto": ("campos",),
    "lista": ("minimo", "maximo", "campos"),
}
_COMMON = ("nome", "tipo", "nulos", "manter")


class FakeDataError(ValueError):
    """Mensagem em português, segura para mostrar ao usuário."""


@dataclass(frozen=True)
class Field:
    """Um campo. ``options`` usa os nomes do JSON e já vem com os padrões preenchidos."""

    name: str
    type: str
    options: Mapping[str, Any] = field(default_factory=dict)
    nulls: int = 0  # porcentagem de valores nulos
    keep: bool = False  # copia o valor do conjunto anterior


@dataclass(frozen=True)
class Schema:
    fields: tuple[Field, ...]
    count: int = 10
    notes: tuple[str, ...] = field(default=(), compare=False)  # o que foi ignorado ou trocado


def show_number(value: int) -> str:
    return f"{value:,}".replace(",", ".")


def field_error(name: str, reason: str) -> FakeDataError:
    return FakeDataError(f'Campo "{name}": {reason}')


def check_count(value: Any) -> int:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise FakeDataError("A quantidade precisa ser um número inteiro a partir de 1.")
    if value > MAX_RECORDS:
        raise FakeDataError(f"O limite é de {show_number(MAX_RECORDS)} registros por vez.")
    return value


# --- Contatos: nada do que é gerado pode apontar para uma pessoa ou um site de verdade ---

_ADDRESS = re.compile(r"(@|https?://|www\.)([\w.-]+)", re.IGNORECASE)
_RESERVED = ("example.com", "example.org", "example.net", "example", "test", "invalid", "localhost")
_LOOKS_REAL = re.compile(
    r"(?<!\d)(?:\(?[1-9]\d\)?[ -]?9?\d{4}[ -]?\d{4}|\d{3}\.?\d{3}\.?\d{3}-?\d{2})(?!\d)"
)


def _safe_domain(match: re.Match[str]) -> str:
    prefix, domain = match.groups()
    bare = domain.rstrip(".-")
    lowered = bare.lower()
    if prefix == "@" and "." not in bare:
        return match.group()  # "@apelido" não é endereço
    if any(lowered == name or lowered.endswith("." + name) for name in _RESERVED):
        return match.group()
    return prefix + "example.com" + domain[len(bare) :]


def safe_contacts(text: str) -> str:
    """Troca por example.com o domínio de e-mails e links que não seja reservado para exemplos."""
    return _ADDRESS.sub(_safe_domain, text)


# --- Leitura ---


class _Reader:
    def __init__(self) -> None:
        self.total = 0
        self.notes: list[str] = []

    def note(self, text: str) -> None:
        if text not in self.notes:
            self.notes.append(text)

    def fields(self, items: Any, owner: str, depth: int, *, simple: bool = False):
        if not isinstance(items, list | tuple) or not items:
            if owner:
                raise field_error(owner, 'precisa da lista "campos", com ao menos um campo.')
            raise FakeDataError('O esquema precisa da lista "campos", com ao menos um campo.')
        names: set[str] = set()
        result = []
        for item in items:
            only = simple and len(items) == 1
            parsed = self.field(item, owner, depth, allow_empty=only)
            if parsed.name in names:
                raise field_error(parsed.name, "nome repetido.")
            names.add(parsed.name)
            result.append(parsed)
        ordered_models(result)
        return tuple(result)

    def field(self, item: Any, owner: str, depth: int, *, allow_empty: bool) -> Field:
        self.total += 1
        where = f' em "{owner}"' if owner else ""
        if not isinstance(item, Mapping):
            raise FakeDataError(f"O campo número {self.total}{where} não é um objeto.")
        raw_name = item.get("nome")
        if allow_empty and raw_name in ("", None):
            name, label = "", f"{owner}[]"
        else:
            name = label = check_name(raw_name, f"número {self.total}{where}")
        if self.total > MAX_FIELDS:
            raise field_error(label, f"passa do limite de {MAX_FIELDS} campos.")
        kind = item.get("tipo")
        kind = as_text(kind).lower()
        if kind not in TYPES:
            shown = f'"{kind[:40]}"' if kind else "vazio"
            raise field_error(label, f"tipo {shown} não existe. Tipos: {', '.join(TYPES)}.")
        if kind in CONTAINERS and depth >= MAX_DEPTH:
            raise field_error(label, f"objetos e listas aninham até {MAX_DEPTH} níveis.")
        given = {k: v for k, v in item.items() if v is not None and v != "" and v != []}
        self._report_ignored(label, kind, given)
        options = _PARSERS.get(kind, _no_options)(self, label, given, depth)
        if "unico" in _OPTIONS.get(kind, ("unico",)) and kind != "booleano":
            if _flag(label, given, "unico"):
                options["unico"] = True
        nulls = _integer(label, given, "nulos", 0, 0, 100)
        return Field(name, kind, options, nulls, _flag(label, given, "manter"))

    def _report_ignored(self, label: str, kind: str, given: Mapping[str, Any]) -> None:
        valid = _OPTIONS.get(kind, () if kind == "booleano" else ("unico",))
        for key, value in given.items():
            if key in _COMMON or key in valid or value is False or value == 0:
                continue
            if (kind, key) == ("sequencia", "unico"):
                continue  # já é sempre único
            if kind == "lista" and key == "opcoes" and "campos" not in given:
                continue
            shown = as_text(str(key))[:40]
            self.note(f'Campo "{label}": a opção "{shown}" não vale para {kind} e foi ignorada.')


def check_name(value: Any, label: str = "") -> str:
    name = as_text(value)
    if not name:
        raise FakeDataError(f"O campo {label} está sem nome.")
    if len(name) > MAX_NAME:
        raise field_error(name[:40] + "…", f"o nome passa de {MAX_NAME} caracteres.")
    if not name.isprintable() or "{" in name or "}" in name:
        shown = "".join(c for c in name if c.isprintable())
        raise field_error(shown, "o nome não pode ter chaves nem caracteres de controle.")
    return name


def _flag(label: str, given: Mapping[str, Any], key: str) -> bool:
    value = given.get(key, False)
    if value not in (True, False):
        raise field_error(label, f'"{key}" precisa ser true ou false.')
    return bool(value)


def _number(label: str, given: Mapping[str, Any], key: str) -> Decimal | None:
    value = given.get(key)
    if value is None:
        return None
    # A comparação também recusa NaN, infinito e inteiros com milhares de dígitos.
    valid = isinstance(value, int | float) and not isinstance(value, bool)
    if not valid or not -_MAX_SCALED <= value <= _MAX_SCALED:
        raise field_error(label, f'"{key}" não é um número aceito.')
    return Decimal(str(value))


def _integer(label, given, key: str, default: int, low: int, high: int) -> int:
    value = _number(label, given, key)
    if value is None:
        return default
    if value != value.to_integral_value() or not low <= value <= high:
        limits = f"entre {show_number(low)} e {show_number(high)}"
        raise field_error(label, f'"{key}" precisa ser um número inteiro {limits}.')
    return int(value)


def _no_options(reader: _Reader, label: str, given, depth: int) -> dict[str, Any]:
    return {}


def _sequence(reader, label, given, depth) -> dict[str, Any]:
    limit = 10**12
    return {"minimo": _integer(label, given, "minimo", 1, -limit, limit)}


def _range(label: str, given: Mapping[str, Any], places: int) -> dict[str, Any]:
    low, high = _number(label, given, "minimo"), _number(label, given, "maximo")
    if low is None:
        low = Decimal(0) if high is None or high >= 0 else high - 1000
    if high is None:
        high = max(Decimal(1000), low + 1000)
    if low > high:
        raise field_error(label, '"minimo" é maior que "maximo".')
    unit = Decimal(1).scaleb(-places)
    first = (low / unit).to_integral_value(ROUND_CEILING)
    last = (high / unit).to_integral_value(ROUND_FLOOR)
    if first > last:
        raise field_error(label, f"nenhum valor com {places} casas cabe entre os limites.")
    if max(abs(first), abs(last), last - first) >= _MAX_SCALED:
        raise field_error(label, "os limites são grandes demais.")
    if places == 0:
        return {"minimo": int(first), "maximo": int(last)}
    return {"minimo": float(first * unit), "maximo": float(last * unit)}


def _int_options(reader, label, given, depth) -> dict[str, Any]:
    return _range(label, given, 0)


def _decimal_options(reader, label, given, depth) -> dict[str, Any]:
    places = _integer(label, given, "casas", 2, 0, 6)
    return {**_range(label, given, places), "casas": places}


def _choice_options(reader: _Reader, label, given, depth) -> dict[str, Any]:
    items = given.get("opcoes")
    if not isinstance(items, list | tuple):
        raise field_error(label, 'precisa de "opcoes", uma lista de valores.')
    if len(items) > MAX_CHOICES:
        raise field_error(label, f"passa de {MAX_CHOICES} opções.")
    weights: dict[tuple[str, Any], float] = {}
    for item in items:
        value, weight = item, 1
        if isinstance(item, Mapping):
            value, weight = item.get("valor"), item.get("peso", 1)
            valid = isinstance(weight, int | float) and not isinstance(weight, bool)
            if "valor" not in item or not valid or not 0 <= weight <= 1_000_000:
                raise field_error(label, 'cada opção com peso usa {"valor": …, "peso": número}.')
        value = _choice(reader, label, value)
        if weight > 0:
            key = (type(value).__name__, value)
            weights[key] = weights.get(key, 0) + weight
    if not weights:
        raise field_error(label, "nenhuma opção tem peso maior que zero.")
    return {"opcoes": tuple((value, weight) for (_, value), weight in weights.items())}


def _choice(reader: _Reader, label: str, value: Any) -> Any:
    if isinstance(value, str):
        value = value.encode("utf-8", "replace").decode("utf-8")
        if len(value) > MAX_TEXT:
            raise field_error(label, f"uma opção passa de {MAX_TEXT} caracteres.")
        return _checked_text(reader, label, value)
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int | float) and -_MAX_SCALED <= value <= _MAX_SCALED:
        _checked_text(reader, label, str(value))
        return value
    raise field_error(label, "as opções precisam ser textos, números ou true/false.")


def _checked_text(reader: _Reader, label: str, text: str) -> str:
    safe = safe_contacts(text)
    if safe != text:
        reader.note(f'Campo "{label}": e-mails e links passaram a usar example.com.')
    if _LOOKS_REAL.search(safe):
        reader.note(
            f'Campo "{label}": há um texto fixo que parece telefone ou documento e pode ser de '
            "alguém. Confira antes de usar."
        )
    return safe


def _text_options(reader, label, given, depth) -> dict[str, Any]:
    return _size(label, given, 3, 8, 1, MAX_WORDS)


def _size(label, given, low: int, high: int, least: int, most: int) -> dict[str, Any]:
    maximum = _integer(label, given, "maximo", max(high, 0), least, most)
    minimum = _integer(label, given, "minimo", min(low, maximum), least, most)
    if "maximo" not in given:
        maximum = max(maximum, minimum)
    if minimum > maximum:
        raise field_error(label, '"minimo" é maior que "maximo".')
    return {"minimo": minimum, "maximo": maximum}


def _moment(label: str, given: Mapping[str, Any], key: str, *, end: bool) -> datetime | None:
    value = given.get(key)
    if value is None:
        return None
    text = as_text(value)
    try:
        if not re.fullmatch(r"\d{4}-\d\d-\d\d(?:[T ][\d:.]{5,15}(?:Z|[+-]\d\d:\d\d)?)?", text):
            raise ValueError
        moment = datetime.fromisoformat(text).replace(tzinfo=None, microsecond=0)
    except ValueError:
        raise field_error(label, f'"{key}" precisa ser uma data no formato 2024-12-31.') from None
    if end and len(text) == 10:
        moment = moment.replace(hour=23, minute=59, second=59)
    return moment


def _dates(kind: Callable[[datetime], str]):
    def parse(reader, label, given, depth) -> dict[str, Any]:
        start = _moment(label, given, "inicio", end=False)
        end = _moment(label, given, "fim", end=True)
        year = timedelta(days=365)
        if start is None:
            start = datetime.combine(_FIRST_DAY, datetime.min.time())
            if end is not None and end < start:
                start = end.replace(hour=0, minute=0, second=0)
                start = start - year if start - datetime.min > year else datetime.min
        if end is None:
            end = datetime.combine(_LAST_DAY, datetime.max.time()).replace(microsecond=0)
            if end < start:
                end = start + year if datetime.max - start > year else start
        if start > end:
            raise field_error(label, '"inicio" vem depois de "fim".')
        return {"inicio": kind(start), "fim": kind(end)}

    return parse


def _model_options(reader: _Reader, label, given, depth) -> dict[str, Any]:
    text = given.get("modelo")
    if not isinstance(text, str):
        raise field_error(label, 'precisa de "modelo", um texto como "{nome}-{id}".')
    text = text.encode("utf-8", "replace").decode("utf-8")
    if len(text) > MAX_TEXT:
        raise field_error(label, f"o modelo passa de {MAX_TEXT} caracteres.")
    return {"modelo": _checked_text(reader, label, text)}


def _object_options(reader: _Reader, label, given, depth) -> dict[str, Any]:
    return {"campos": reader.fields(given.get("campos"), label, depth + 1)}


def _list_options(reader: _Reader, label, given, depth) -> dict[str, Any]:
    items = given.get("campos")
    if items is None and "opcoes" in given:  # jeito curto de pedir uma lista de valores simples
        items = [{"nome": "", "tipo": "opcao", "opcoes": given["opcoes"]}]
    size = _size(label, given, 1, 3, 0, MAX_ITEMS)
    return {**size, "campos": reader.fields(items, label, depth + 1, simple=True)}


_PARSERS: dict[str, Callable[..., dict[str, Any]]] = {
    "sequencia": _sequence,
    "inteiro": _int_options,
    "decimal": _decimal_options,
    "opcao": _choice_options,
    "texto": _text_options,
    "data": _dates(lambda moment: moment.date().isoformat()),
    "data_hora": _dates(lambda moment: moment.isoformat()),
    "modelo": _model_options,
    "objeto": _object_options,
    "lista": _list_options,
}

_REFERENCE = re.compile(r"\{([^{}]*)\}")


def split_model(text: str) -> list[str]:
    """Partes do modelo: as de posição ímpar são nomes de campos."""
    return _REFERENCE.split(text)


def ordered_models(fields: Sequence[Field]) -> list[Field]:
    """Os campos do tipo modelo, cada um depois dos que ele cita."""
    known = {item.name: item for item in fields}
    done: dict[str, Field] = {}

    def visit(item: Field, path: tuple[str, ...]) -> None:
        if item.name in path:
            raise field_error(item.name, "o modelo cita a si mesmo, direta ou indiretamente.")
        for name in split_model(item.options["modelo"])[1::2]:
            target = known.get(name)
            if target is None:
                shown = as_text(name)[:40]
                raise field_error(item.name, f'o modelo cita o campo "{shown}", que não existe.')
            if target.type in CONTAINERS:
                raise field_error(item.name, f'o modelo não pode citar "{name}", que é composto.')
            if target.type == "modelo" and name not in done:
                visit(target, (*path, item.name))
        done[item.name] = item

    for item in fields:
        if item.type == "modelo" and item.name not in done:
            visit(item, ())
    return list(done.values())


def _cells(fields: Sequence[Field]) -> int:
    total = 0
    for item in fields:
        inner = _cells(item.options["campos"]) if item.type in CONTAINERS else 1
        total += inner * (item.options["maximo"] if item.type == "lista" else 1)
    return total


def check_size(schema: Schema) -> None:
    check_count(schema.count)
    cells = _cells(schema.fields) * schema.count
    if cells > MAX_CELLS:
        raise FakeDataError(
            f"São valores demais: {show_number(cells)}, e o limite é {show_number(MAX_CELLS)}. "
            "Diminua a quantidade de registros, os campos ou o tamanho das listas."
        )


def parse_schema(data: Any) -> Schema:
    """Confere o esquema. Levanta ``FakeDataError`` com o campo e o motivo."""
    if not isinstance(data, Mapping):
        raise FakeDataError("O esquema não veio no formato esperado.")
    reader = _Reader()
    fields = reader.fields(data.get("campos"), "", 0)
    count = data.get("quantidade")
    schema = Schema(fields, 10 if count is None else check_count(count), tuple(reader.notes))
    check_size(schema)
    return schema


# --- Descrição ---


def _field_dict(item: Field) -> dict[str, Any]:
    result: dict[str, Any] = {"nome": item.name, "tipo": item.type}
    for key, value in item.options.items():
        if key == "campos":
            value = [_field_dict(inner) for inner in value]
        elif key == "opcoes":
            if any(weight != 1 for _, weight in value):
                value = [{"valor": choice, "peso": weight} for choice, weight in value]
            else:
                value = [choice for choice, _ in value]
        result[key] = value
    if item.nulls:
        result["nulos"] = item.nulls
    if item.keep:
        result["manter"] = True
    return result


def to_dict(schema: Schema) -> dict[str, Any]:
    """O esquema no formato que ``parse_schema`` lê."""
    return {"quantidade": schema.count, "campos": [_field_dict(item) for item in schema.fields]}


def without_keep(item: Field) -> Field:
    options = dict(item.options)
    if "campos" in options:
        options["campos"] = tuple(map(without_keep, options["campos"]))
    return replace(item, options=options, keep=False)


# --- Inferência ---

_FORMATS = {
    "email": re.compile(r"[^\s@]+@[^\s@]+\.[^\s@.]+"),
    "url": re.compile(r"https?://\S+"),
    "uuid": re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"),
    "data": re.compile(r"\d{4}-\d\d-\d\d"),
    "data_hora": re.compile(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d\S{0,16}"),
    "cpf": re.compile(r"\d{3}\.\d{3}\.\d{3}-\d\d"),
    "cnpj": re.compile(r"\d\d\.\d{3}\.\d{3}/\d{4}-\d\d"),
    "cep": re.compile(r"\d{5}-\d{3}"),
    "telefone": re.compile(r"(?:\+\d\d ?)?\(?\d\d\)? ?9?\d{4}-?\d{4}"),
}
_BY_NAME = {
    "nome": ("nome", "nome_completo", "cliente"),
    "cidade": ("cidade", "municipio"),
    "uf": ("uf", "estado"),
    "endereco": ("endereco", "logradouro", "rua"),
    "empresa": ("empresa", "razao_social", "nome_fantasia"),
}


def plain_name(name: str) -> str:
    """O nome do campo sem acentos nem maiúsculas."""
    text = unicodedata.normalize("NFD", name.lower())
    return "".join(c for c in text if not unicodedata.combining(c))


def infer(records: Sequence[Mapping[str, Any]]) -> Schema:
    """Descreve um conjunto pelos nomes e tipos dos campos, sem copiar nenhum valor dele."""
    fields = _infer_fields(records, 0, [0])
    return Schema(fields, check_count(len(records)))


def _infer_fields(records, depth: int, total: list[int]) -> tuple[Field, ...]:
    names = dict.fromkeys(name for record in records for name in record)
    result = []
    for name in names:
        total[0] += 1
        label = check_name(name, f"número {total[0]} do conjunto anterior")
        if label != name:
            raise field_error(label, "o nome começa ou termina com espaço.")
        if total[0] > MAX_FIELDS:
            raise field_error(name, f"passa do limite de {MAX_FIELDS} campos.")
        values = [record[name] for record in records if record.get(name) is not None]
        result.append(_infer_field(name, values, depth, total))
    return tuple(result)


def _infer_field(name: str, values: list[Any], depth: int, total: list[int]) -> Field:
    reader = _Reader()
    options: dict[str, Any] = {}
    kind = _infer_type(name, values)
    if kind in CONTAINERS and depth >= MAX_DEPTH:
        kind = "texto"
    if kind == "objeto":
        inner = _infer_fields(values, depth + 1, total)
        kind, options = ("objeto", {"campos": inner}) if inner else ("texto", {})
    elif kind == "lista":
        items = [item for value in values for item in value if item is not None]
        if items and all(isinstance(item, dict) and item for item in items):
            inner = _infer_fields(items, depth + 1, total)
        else:
            total[0] += 1
            inner = (_infer_field("", items, depth + 1, total),)
        return Field(name, kind, {"minimo": 1, "maximo": 3, "campos": inner})
    if kind in _PARSERS and kind != "objeto":
        options = _PARSERS[kind](reader, name, {}, depth)
    return Field(name, kind, options)


def _infer_type(name: str, values: list[Any]) -> str:
    if not values:
        return "texto"
    if all(isinstance(value, bool) for value in values):
        return "booleano"
    numbers = [v for v in values if isinstance(v, int | float) and not isinstance(v, bool)]
    if len(numbers) == len(values):
        if not all(isinstance(value, int) for value in values):
            return "decimal"
        steps = zip(values, values[1:], strict=False)
        return "sequencia" if len(values) > 1 and all(b - a == 1 for a, b in steps) else "inteiro"
    if all(isinstance(value, dict) for value in values):
        return "objeto"
    if all(isinstance(value, list) for value in values):
        return "lista"
    if not all(isinstance(value, str) for value in values):
        return "texto"
    for kind, pattern in _FORMATS.items():
        if all(len(value) <= 300 and pattern.fullmatch(value) for value in values):
            return kind
    plain = plain_name(name)
    return next((kind for kind, names in _BY_NAME.items() if plain in names), "texto")
