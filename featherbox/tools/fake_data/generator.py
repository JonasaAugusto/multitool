"""Gera as linhas a partir do esquema, neste computador (só biblioteca padrão).

A mesma semente dá sempre o mesmo resultado: cada campo tem o próprio ``random.Random``, com a
semente e o caminho do campo, e tudo deriva de ``random()``, cuja sequência o Python promete manter
entre versões. Nada depende da data de hoje nem dos outros campos, com duas exceções: ``modelo``,
que cita outros, e ``uf``, que acompanha a cidade.
"""

from __future__ import annotations

import bisect
import itertools
import random
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from .schema import (
    MAX_CELLS,
    FakeDataError,
    Field,
    Schema,
    check_size,
    field_error,
    ordered_models,
    plain_name,
    safe_contacts,
    show_number,
    split_model,
)

MAX_MODEL_RESULT = 2_000  # caracteres de cada valor do tipo modelo
MAX_CHARS = 30_000_000  # soma dos textos gerados
_REDRAWS = 50

# Sobrenomes, ruas e empresas são inventados. Mudar uma lista muda o resultado das sementes.
FIRST_NAMES = (
    "Ana Bia Caio Davi Elisa Fábio Gael Helena Iara Joel Kátia Lara Mauro Nina Otávio Paula Quésia "
    "Raul Sara Tomás Úrsula Vera Wagner Yara Zeca Alice Breno Clara Dora Enzo Flora Gil Heitor "
    "Inês Ivo Lívia Miguel Noemi Olga Pedro"
).split()
SURNAMES = (
    "Exemplar Fictício Montelume Serravila Campobrisa Valdrigo Pedraluz Riovento Florizal "
    "Marelume Brumalva Ventorim Solarinho Cascavento Lumeiral Orvalhal Trigalume Verdejal Nubiral "
    "Areialva Cordelume Faroleste Garoalva Hortenval Ilhavento Jardinor Lagoalva Morrinhal "
    "Neblinor Ondelume Palmeiral Quintalume Rochedal Sertanor Tamarilva Umbralume Varzeal Xistoval "
    "Zefiral Aurorim"
).split()
STREETS = (
    "Aurora Imaginária,das Amostras,do Modelo,dos Testes,da Hipótese,do Rascunho,da Simulação,"
    "do Exemplo,das Maquetes,do Protótipo,da Fábula,do Ensaio,das Miragens,do Faz de Conta,"
    "da Invenção,do Esboço,das Suposições,da Prova Real,do Cenário,das Variáveis"
).split(",")
STREET_KINDS = ("Rua", "Avenida", "Travessa", "Alameda", "Praça")
BUSINESS = (
    "Padaria,Oficina,Livraria,Mercearia,Floricultura,Papelaria,Farmácia,Marcenaria,Cafeteria,"
    "Transportadora,Editora,Confecção,Ótica,Gráfica,Distribuidora,Consultoria,Sorveteria,Pousada,"
    "Escola,Clínica"
).split(",")
COMPANY_ENDINGS = ("Exemplo", "Fictícia", "Modelo", "de Teste", "Amostra")
DOMAINS = ("example.com", "example.org", "example.net")
WORDS = (
    "amostra texto exemplo campo linha valor teste cenário modelo rascunho ideia etapa pedido item "
    "lista página janela botão caminho ponto nuvem folha pedra vento barco praia ponte lume manhã "
    "tarde noite azul verde claro leve simples novo breve calmo curto longo para com sobre entre "
    "sem quando depois sempre ainda"
).split()
CITIES = (
    ("Rio Branco", "AC"), ("Maceió", "AL"), ("Arapiraca", "AL"), ("Macapá", "AP"),
    ("Manaus", "AM"), ("Salvador", "BA"), ("Feira de Santana", "BA"), ("Fortaleza", "CE"),
    ("Sobral", "CE"), ("Brasília", "DF"), ("Vitória", "ES"), ("Vila Velha", "ES"),
    ("Goiânia", "GO"), ("Anápolis", "GO"), ("São Luís", "MA"), ("Imperatriz", "MA"),
    ("Cuiabá", "MT"), ("Campo Grande", "MS"), ("Dourados", "MS"), ("Belo Horizonte", "MG"),
    ("Uberlândia", "MG"), ("Juiz de Fora", "MG"), ("Belém", "PA"), ("Santarém", "PA"),
    ("João Pessoa", "PB"), ("Campina Grande", "PB"), ("Curitiba", "PR"), ("Londrina", "PR"),
    ("Recife", "PE"), ("Caruaru", "PE"), ("Teresina", "PI"), ("Rio de Janeiro", "RJ"),
    ("Niterói", "RJ"), ("Natal", "RN"), ("Mossoró", "RN"), ("Porto Alegre", "RS"),
    ("Caxias do Sul", "RS"), ("Porto Velho", "RO"), ("Boa Vista", "RR"), ("Florianópolis", "SC"),
    ("Joinville", "SC"), ("São Paulo", "SP"), ("Campinas", "SP"), ("Santos", "SP"),
    ("Aracaju", "SE"), ("Palmas", "TO"),
)  # fmt: skip
_STATE_OF = dict(CITIES)
_STATES = tuple(dict.fromkeys(_STATE_OF.values()))


@dataclass
class _Budget:
    """Limita o que listas aninhadas e modelos podem produzir."""

    cells: int = 0
    chars: int = 0

    def spend(self, name: str, values: Sequence[Any]) -> None:
        self.cells += len(values)
        self.chars += sum(len(value) for value in values if isinstance(value, str))
        if self.cells > MAX_CELLS or self.chars > MAX_CHARS:
            raise FakeDataError(
                f'O resultado ficou grande demais no campo "{name}". Diminua a quantidade de '
                "registros, os campos ou o tamanho dos textos e das listas."
            )


def build_records(
    schema: Schema, seed: int, previous: Sequence[dict[str, Any]] = ()
) -> list[dict[str, Any]]:
    """Gera exatamente ``schema.count`` linhas ou levanta ``FakeDataError``.

    ``previous`` é o conjunto anterior: os campos com ``keep`` copiam o valor da mesma posição.
    """
    check_size(schema)
    old = [previous[i] if i < len(previous) else None for i in range(schema.count)]
    return _rows(schema.fields, str(seed), old, _Budget())


Old = Sequence[Mapping[str, Any] | None]


def _rows(fields: Sequence[Field], path: str, previous: Old, budget: _Budget) -> list[dict]:
    done: dict[str, list[Any]] = {}
    models = ordered_models(fields)
    # A cidade vem antes da UF, a não ser que a UF já esteja decidida pelo conjunto anterior.
    order = {"cidade": 1, "uf": 2}
    simple = [item for item in fields if item.type != "modelo"]
    simple.sort(key=lambda item: 0 if item.keep else order.get(item.type, 1))
    for item in (*simple, *models):
        done[item.name] = _column(item, fields, path, previous, done, budget)
    names = [item.name for item in fields]
    if not names:
        return [{} for _ in previous]
    columns = [done[name] for name in names]
    return [dict(zip(names, row, strict=True)) for row in zip(*columns, strict=True)]


def _column(
    item: Field,
    fields: Sequence[Field],
    parent: str,
    previous: Old,
    done: dict[str, list[Any]],
    budget: _Budget,
) -> list[Any]:
    values: list[Any] = [None] * len(previous)
    kept: list[Any] = []
    open_rows = []
    keep = item.keep and any(row is not None and item.name in row for row in previous)
    if keep:  # sem isto, as linhas novas repetiriam os valores das primeiras
        parent += f":+{sum(row is not None for row in previous)}"
    path = f"{parent}:{item.name}"
    nulls = random.Random(f"{path}:nulos") if item.nulls else None
    for index, row in enumerate(previous):
        if keep and row is not None:
            values[index] = row.get(item.name)
            kept.append(values[index])
        elif nulls is None or nulls.random() * 100 >= item.nulls:
            open_rows.append(index)

    if item.type == "modelo":
        fresh = _models(item, done, open_rows)
        if item.options.get("unico"):
            _check_unique(item, [*kept, *fresh])
    elif item.type in ("objeto", "lista"):
        old = [None if previous[i] is None else previous[i].get(item.name) for i in open_rows]
        make = _objects if item.type == "objeto" else _lists
        fresh = make(item, path, old, budget)
    elif item.type == "sequencia":
        start = item.options["minimo"]
        numbers = [v for v in kept if isinstance(v, int) and not isinstance(v, bool)]
        if numbers:  # as linhas novas continuam de onde o conjunto anterior parou
            fresh = list(range(max(numbers) + 1, max(numbers) + 1 + len(open_rows)))
        else:
            fresh = [start + index for index in open_rows]
    elif item.type in ("cidade", "uf") and not item.options.get("unico"):
        fresh = _places(item, fields, parent, done, open_rows)
    else:
        fresh = _draw_all(item, random.Random(path), len(open_rows), kept)
    if item.type not in ("objeto", "lista"):
        budget.spend(item.name, fresh)
    for index, value in zip(open_rows, fresh, strict=True):
        values[index] = value
    return values


# --- Valores simples ---


def _key(value: Any) -> tuple[str, Any]:
    """Separa 1, True e "1", que o Python (ou a pessoa) confundiria."""
    return type(value).__name__, value


def _draw_all(item: Field, rng: random.Random, count: int, kept: Sequence[Any]) -> list[Any]:
    if item.type in ("texto", "uuid"):
        draw = _text_drawer(item, rng) if item.type == "texto" else lambda: _uuid(rng)
        size, at = 0, None
    else:
        size, at, pick = _source(item, rng)

        def draw() -> Any:
            return at(pick())

    if not item.options.get("unico"):
        return [draw() for _ in range(count)]

    used = {_key(value) for value in kept if not isinstance(value, dict | list)}
    result = []
    for _ in range(count):
        for _ in range(_REDRAWS):
            value = draw()
            if _key(value) not in used:
                break
        else:
            value = _next_free(item, used, size, at, int(rng.random() * size), count + len(kept))
        used.add(_key(value))
        result.append(value)
    return result


def _next_free(item: Field, used: set, size: int, at, start: int, wanted: int) -> Any:
    # Entre len(used) + 1 valores diferentes, ao menos um está livre.
    for step in range(min(size, len(used) + 1)):
        value = at((start + step) % size)
        if _key(value) not in used:
            return value
    found = f"só há {show_number(size)}" if size else "este campo não tem tantos"
    raise field_error(
        item.name, f'"unico" pede {show_number(wanted)} valores diferentes, e {found}.'
    )


Source = tuple[int, Callable[[int], Any], Callable[[], int]]


def _source(item: Field, rng: random.Random) -> Source:
    """Quantos valores o campo pode ter, o valor de cada índice e o sorteio do índice."""
    if item.type == "opcao":
        choices = item.options["opcoes"]
        totals = list(itertools.accumulate(weight for _, weight in choices))
        last = len(choices) - 1

        def pick() -> int:
            return min(bisect.bisect_right(totals, rng.random() * totals[-1]), last)

        return len(choices), lambda i: choices[i][0], pick
    size, at = _SOURCES[item.type](item.options)
    return size, at, lambda: int(rng.random() * size)


def _integers(options):
    low = options["minimo"]
    return options["maximo"] - low + 1, lambda i: low + i


def _decimals(options):
    scale = 10 ** options["casas"]
    low = round(options["minimo"] * scale)
    size = round(options["maximo"] * scale) - low + 1
    if scale == 1:
        return size, lambda i: float(low + i)
    return size, lambda i: (low + i) / scale


def _pick(index: int, *lists: Sequence[str]) -> list[str]:
    result = []
    for items in lists:
        index, position = divmod(index, len(items))
        result.append(items[position])
    return result


def _names(options):
    lists = (FIRST_NAMES, SURNAMES, SURNAMES)
    return len(FIRST_NAMES) * len(SURNAMES) ** 2, lambda i: " ".join(_pick(i, *lists))


def _ascii(text: str) -> str:
    text = unicodedata.normalize("NFD", text.lower())
    return "".join(c for c in text if c.isascii())


def _emails(options):
    combined = len(FIRST_NAMES) * len(SURNAMES) * len(DOMAINS)

    def at(index: int) -> str:
        number, rest = divmod(index, combined)
        first, last, domain = _pick(rest, FIRST_NAMES, SURNAMES, DOMAINS)
        return f"{_ascii(first)}.{_ascii(last)}{number + 1}@{domain}"

    return combined * 999, at


def _urls(options):
    combined = len(DOMAINS) * len(WORDS)

    def at(index: int) -> str:
        number, rest = divmod(index, combined)
        domain, word = _pick(rest, DOMAINS, WORDS)
        return f"https://{domain}/{_ascii(word)}/{number + 1}"

    return combined * 9_999, at


def _addresses(options):
    combined = len(STREET_KINDS) * len(STREETS)

    def at(index: int) -> str:
        number, rest = divmod(index, combined)
        return f"{' '.join(_pick(rest, STREET_KINDS, STREETS))}, {number + 1}"

    return combined * 2_000, at


def _companies(options):
    lists = (BUSINESS, SURNAMES, SURNAMES, COMPANY_ENDINGS)

    def at(index: int) -> str:
        kind, first, second, ending = _pick(index, *lists)
        return f"{kind} {first} {second} {ending}"

    return len(BUSINESS) * len(SURNAMES) ** 2 * len(COMPANY_ENDINGS), at


def _days(options):
    start = date.fromisoformat(options["inicio"])
    size = (date.fromisoformat(options["fim"]) - start).days + 1
    return size, lambda i: (start + timedelta(days=i)).isoformat()


def _seconds(options):
    start = datetime.fromisoformat(options["inicio"])
    size = (datetime.fromisoformat(options["fim"]) - start) // timedelta(seconds=1) + 1
    return size, lambda i: (start + timedelta(seconds=i)).isoformat()


def _check_digit(digits: str) -> int:
    """Dígito de CPF ou CNPJ: pesos crescentes da direita para a esquerda (no CNPJ, só até 9)."""
    top = 9 if len(digits) > 11 else 11
    weights = itertools.cycle(range(2, top + 1))
    rest = sum(int(d) * w for d, w in zip(reversed(digits), weights, strict=False)) % 11
    return 0 if rest < 2 else 11 - rest


def _wrong_digits(base: str) -> str:
    """Acrescenta os dois dígitos verificadores errados de propósito: o documento não existe."""
    first = _check_digit(base)
    second = _check_digit(f"{base}{first}")
    return f"{base}{(first + 1) % 10}{(second + 1) % 10}"


def _cpf(index: int) -> str:
    n = _wrong_digits(f"{index:09d}")
    return f"{n[:3]}.{n[3:6]}.{n[6:9]}-{n[9:]}"


def _cnpj(index: int) -> str:
    n = _wrong_digits(f"{index:08d}0001")
    return f"{n[:2]}.{n[2:5]}.{n[5:8]}/{n[8:12]}-{n[12:]}"


def _phone(index: int) -> str:
    return f"(00) 9{index // 10_000:04d}-{index % 10_000:04d}"  # o DDD 00 não existe


_SOURCES: dict[str, Callable[[Mapping[str, Any]], tuple[int, Callable[[int], Any]]]] = {
    "inteiro": _integers,
    "decimal": _decimals,
    "booleano": lambda options: (2, bool),
    "nome": _names,
    "email": _emails,
    "url": _urls,
    "cpf": lambda options: (10**9, _cpf),
    "cnpj": lambda options: (10**8, _cnpj),
    "telefone": lambda options: (10**8, _phone),
    "cep": lambda options: (1_000, lambda i: f"00000-{i:03d}"),
    "endereco": _addresses,
    "empresa": _companies,
    "cidade": lambda options: (len(CITIES), lambda i: CITIES[i][0]),
    "uf": lambda options: (len(_STATES), lambda i: _STATES[i]),
    "data": _days,
    "data_hora": _seconds,
}


def _text_drawer(item: Field, rng: random.Random) -> Callable[[], str]:
    low, high = item.options["minimo"], item.options["maximo"]

    def draw() -> str:
        size = low + int(rng.random() * (high - low + 1))
        words = [WORDS[int(rng.random() * len(WORDS))] for _ in range(size)]
        return " ".join(words).capitalize()

    return draw


def _uuid(rng: random.Random) -> str:
    text = "".join(f"{int(rng.random() * 2**32):08x}" for _ in range(4))
    variant = "89ab"[int(text[16], 16) % 4]
    return f"{text[:8]}-{text[8:12]}-4{text[13:16]}-{variant}{text[17:20]}-{text[20:]}"


def _place_key(name: str) -> str:
    """ "cidade_entrega" e "uf_entrega" têm a mesma chave, e por isso combinam."""
    parts = plain_name(name).replace("-", "_").split("_")
    return "_".join(p for p in parts if p not in ("cidade", "municipio", "uf", "estado"))


def _city_for(item: Field, fields: Sequence[Field]) -> Field | None:
    cities = [other for other in fields if other.type == "cidade"]
    same = [city for city in cities if _place_key(city.name) == _place_key(item.name)]
    return next(iter(same or cities), None)


def _places(item, fields, parent: str, done: dict[str, list[Any]], rows: list[int]) -> list[str]:
    rng = random.Random(f"{parent}:@lugar:{_place_key(item.name)}")
    drawn = [CITIES[int(rng.random() * len(CITIES))] for _ in rows]
    if item.type == "uf":
        city = _city_for(item, fields)
        known = done.get(city.name) if city else None
        if known is None:
            return [state for _, state in drawn]
        return [_state_of(known[row]) or state for row, (_, state) in zip(rows, drawn, strict=True)]
    states = next(
        (
            done[other.name]
            for other in fields
            if other.type == "uf" and other.name in done and _city_for(other, fields) is item
        ),
        None,
    )
    result = []
    for row, (name, _) in zip(rows, drawn, strict=True):
        options = [c for c, state in CITIES if states is not None and state == states[row]]
        result.append(options[int(rng.random() * len(options))] if options else name)
    return result


def _state_of(city: Any) -> str | None:
    return _STATE_OF.get(city) if isinstance(city, str) else None


# --- Campos que dependem de outros ---


def _shown(value: Any) -> str:
    if value is None:
        return ""
    return str(value).lower() if isinstance(value, bool) else str(value)


def _models(item: Field, done: dict[str, list[Any]], rows: list[int]) -> list[str]:
    parts = split_model(item.options["modelo"])
    result = []
    total = 0
    for row in rows:
        text = "".join(
            _shown(done[part][row]) if position % 2 else part for position, part in enumerate(parts)
        )
        total += len(text)
        if len(text) > MAX_MODEL_RESULT or total > MAX_CHARS:
            raise field_error(item.name, "o texto montado pelo modelo ficou grande demais.")
        result.append(safe_contacts(text))
    return result


def _check_unique(item: Field, values: Sequence[Any]) -> None:
    texts = [value for value in values if isinstance(value, str)]
    if len(set(texts)) < len(texts):
        raise field_error(
            item.name,
            '"unico" não é possível: o modelo repete valores. Cite nele um campo "sequencia".',
        )


def _objects(item: Field, path: str, old: list[Any], budget: _Budget) -> list[dict]:
    previous = [value if isinstance(value, dict) else None for value in old]
    return _rows(item.options["campos"], path, previous, budget)


def _keeps(fields: Sequence[Field]) -> bool:
    return any(f.keep or _keeps(f.options.get("campos", ())) for f in fields)


def _lists(item: Field, path: str, old: list[Any], budget: _Budget) -> list[list]:
    fields = item.options["campos"]
    low, high = item.options["minimo"], item.options["maximo"]
    simple = fields[0].name == ""
    keeps = _keeps(fields)
    rng = random.Random(path)
    sizes, previous = [], []
    for value in old:
        size = low + int(rng.random() * (high - low + 1))
        items: list[Any] = [None] * size
        if keeps and isinstance(value, list):  # a lista antiga mantém o tamanho dela
            items = [{"": inner} if simple else inner for inner in value]
        sizes.append(len(items))
        previous += [inner if isinstance(inner, dict) else None for inner in items]
        if len(previous) > MAX_CELLS:
            budget.spend(item.name, previous)
    rows = iter(_rows(fields, path, previous, budget))
    return [[r[""] if simple else r for r in itertools.islice(rows, size)] for size in sizes]
