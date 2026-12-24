"""As 25 combinações, com ida e volta, e documentos ao acaso conferidos por regras à parte."""

import json
import random
from decimal import Decimal

import pytest

from .. import writers
from ..logic import FORMATS, DataError, convert
from ..model import Moment, Number
from ..readers import ReadOptions, _path, read
from .test_logic import SAMPLES

TABLES = {
    "json": '[{"nome": "Ação 😀", "obs": "a;\\"b\\"\\n"}, {"nome": "0123", "obs": "não"}]',
    "yaml": "- nome: Ação 😀\n  obs: 'no'\n- nome: '0123'\n  obs: ' x '\n",
    "toml": '[[pessoa]]\nnome = "Ação 😀"\nobs = "é"\n[[pessoa]]\nnome = "0123"\nobs = "1e3"\n',
    "csv": 'nome,obs\r\nAção 😀,"a,""b""\r\nc"\r\n0123, x \r\n',
    "xml": "<pessoas><pessoa><nome>Ação 😀</nome><obs>a&#13;&amp;</obs></pessoa>"
    "<pessoa><nome>0123</nome><obs>1</obs></pessoa></pessoas>",
}
COMMA = ReadOptions(delimiter=",")
PAIRS = [(source, target) for source in FORMATS for target in FORMATS]


@pytest.mark.parametrize(("source", "target"), PAIRS)
def test_samples_convert_or_are_refused_with_the_reason(source, target):
    if target == "csv" and source != "csv":  # os exemplos não são tabelas
        with pytest.raises(DataError, match="lista de objetos"):
            convert(SAMPLES[source], source, target)
        return
    result = convert(SAMPLES[source], source, target)
    assert "Ação 😀" in result.text
    assert read(result.text, target).value is not None


@pytest.mark.parametrize(("source", "target"), PAIRS)
@pytest.mark.parametrize("samples", [SAMPLES, TABLES], ids=["variado", "tabela"])
def test_round_trip_is_equal_or_was_warned(samples, source, target):
    data = samples[source]
    original = read(data, source).value
    try:
        there = convert(data, source, target)
        back = convert(there.text, target, source)
    except DataError as error:
        assert samples is SAMPLES and "csv" in (source, target), error
        return
    final = read(back.text, source).value
    changes = [notice for notice in [*there.notices, *back.notices]]
    assert changes or json.dumps(plain(final)) == json.dumps(plain(original))
    if samples is TABLES and "Ação" in data:
        rows = final
        while isinstance(rows, dict):
            [rows] = rows.values()
        before = original
        while isinstance(before, dict):
            [before] = before.values()
        assert rows == before  # nenhum texto muda em nenhuma das 25


@pytest.mark.parametrize("target", ["yaml", "xml", "toml"])
def test_text_only_json_comes_back_identical(target):
    data = '{"a": {"b": ["1", "não"], "c": {"@id": "é", "d": " x "}, "z": "", "y": "😀"}}'
    if target == "toml":  # as tabelas ficam por último
        data = '{"a": {"b": ["1", "não"], "z": "", "y": "😀", "c": {"@id": "é", "d": " x "}}}'
    there = convert(data, "json", target)
    assert there.notices == ()
    assert json.loads(convert(there.text, target, "json").text) == json.loads(data)


# Documentos ao acaso. As funções abaixo não usam nada do escritor: elas dizem o que mudou.

TEXTS = ["", " ", "a", "no", "0123", "1e3", "null", "2026-12-23", "=1+1", "-5", "a\nb", " x\r\n"]
TEXTS += ["Ação 😀", '"', "</a>&amp;", "a,b;c", "\t", "'''", "\\n", "\u2028", "# x", "<<", "]]>"]
RARE = ["\x00", "\x0b", "\x85", "\ufeff"]
KEYS = ["a", "b", "c", "item", "raiz", "preço", "preço médio", "1a", "@a", "@b c", "#text", "a.b"]
KEYS += ["x:y", "no", "=k", "é", "", "@", "<", "\n", "@xmlns:x", "@xml:space", "k" * 60]
NUMBERS = ["0", "-0", "5", "-12", str(2**63), "1.10", "1e400", "-0.0", "1E-7", "0.1", "nan", "-inf"]
MOMENTS = [("data", "2026-12-23"), ("hora", "07:32:00.25")]
MOMENTS += [("data-hora", "2026-12-23T10:00:00Z"), ("data-hora", "2026-12-23 10:00:00.1234567")]


def random_value(rng, depth=0):
    kind = rng.random()
    if depth < 4 and kind < (0.9 if depth == 0 else 0.4):
        size = rng.randint(0, 4)
        if rng.random() < 0.5:
            return {rng.choice(KEYS): random_value(rng, depth + 1) for _ in range(size)}
        if rng.random() < 0.5:
            keys = rng.sample(KEYS, 3)
            rows = [rng.sample(keys, rng.randint(1, 3)) for _ in range(size)]
            return [{key: random_value(rng, depth + 2) for key in row} for row in rows]
        return [random_value(rng, depth + 1) for _ in range(size)]
    if kind < 0.75:
        return rng.choice(RARE if rng.random() < 0.02 else TEXTS)
    if kind < 0.8:
        return None
    if kind < 0.85:
        return rng.random() < 0.5
    if kind < 0.95:
        text = rng.choice(NUMBERS)
        return Number(text, text.lstrip("-").isdigit())
    return Moment(*rng.choice(MOMENTS))


def plain(value):
    """Valor comparável: número exato com o tipo, data sem diferença de grafia."""
    if isinstance(value, dict):
        return {key: plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [plain(item) for item in value]
    if isinstance(value, Number):
        exact = value.text if "n" in value.text else str(Decimal(value.text).normalize())
        return ["número", value.integer, "0" if value.integer and exact == "-0" else exact]
    if isinstance(value, Moment):
        text = value.text.replace(" ", "T").replace("Z", "+00:00")
        return [value.kind, text.rstrip("0") if "." in text else text]
    return value


def typed_changes(before, after, path):
    """Caminhos em que JSON, YAML ou TOML guardaram outra coisa."""
    if isinstance(before, dict) and isinstance(after, dict):
        if [key for key in before if key in after] != list(after):
            yield path
        for key, item in before.items():
            if key in after:
                yield from typed_changes(item, after[key], [*path, key])
            else:
                yield [*path, key]
    elif isinstance(before, list) and isinstance(after, list) and len(before) == len(after):
        for index, (old, new) in enumerate(zip(before, after, strict=True)):
            yield from typed_changes(old, new, [*path, index])
    elif plain(before) != plain(after):
        yield path


def table_changes(before, after, path):
    while isinstance(before, dict):
        [(key, before)] = before.items()
        path = [*path, key]
    if path:
        yield path
    assert len(before) == len(after)
    for index, (row, cells) in enumerate(zip(before, after, strict=True)):
        if [key for key in cells if key in row] != list(row):
            yield [*path, index]
        for key, cell in cells.items():
            place = [*path, index, key]
            if key in row and isinstance(row[key], dict | list):
                yield place
                yield from typed_changes(row[key], read(cell, "json").value, place)
            elif key not in row or row[key] != cell:
                yield place
                assert key not in row or cell == as_text(row[key])
        assert row.keys() <= cells.keys()


def as_text(value):
    if isinstance(value, bool):
        return str(value).lower()
    return "" if value is None else getattr(value, "text", value)


def tree_changes(before, after, path):
    """``after`` já sem o ``@nome`` que guarda um nome inválido."""
    if isinstance(before, list) and before:
        items = after["item"] if len(before) > 1 else [after["item"]]
        assert list(after) == ["item"]
        yield path
        yield from list_changes(before, items, path)
    elif isinstance(before, dict) and before:
        rest = dict(after) if isinstance(after, dict) else {"#text": after}
        fields = rest.pop("campo", [])
        fields = fields if isinstance(fields, list) else [fields]
        order = []
        for key, item in before.items():
            place = [*path, key]
            named = [dict(field) for field in fields if field["@nome"] == key]
            fields = [field for field in fields if field["@nome"] != key]
            if named:
                yield place
                found = [unlabeled(field) for field in named]
            elif key in rest:
                order.append(key)
                found = rest.pop(key)
                found = found if isinstance(item, list) and len(item) > 1 else [found]
            else:
                yield place  # só "#text" em branco pode sumir
                assert key == "#text" and not as_text(item).strip()
                continue
            if isinstance(item, list) and item:
                yield from list_changes(item, found, place)
            else:
                [single] = found
                yield from tree_changes(item, single, place)
        assert not rest and not fields
        kept = [key for key in after if key in order] if isinstance(after, dict) else order
        if kept != order:
            yield path
        if not isinstance(after, dict):
            yield path
    elif before != after:
        yield path
        assert after == ("" if before in ([], {}) else as_text(before))


def unlabeled(field):
    del field["@nome"]
    return field.get("#text", "") if field.keys() <= {"#text"} else field


def list_changes(before, after, path):
    assert len(before) == len(after)
    if len(before) == 1:
        yield path
    for index, (old, new) in enumerate(zip(before, after, strict=True)):
        yield from tree_changes(old, new, [*path, index])


def changed_paths(before, after, target):
    if target == "csv":
        return table_changes(before, after, [])
    if target == "xml":
        wrapped = not isinstance(before, dict) or list(before) != list(after)
        if not wrapped and isinstance(next(iter(before.values())), list):
            wrapped = True
        return tree_changes(before, after["raiz"] if wrapped else after, [])
    if target == "toml" and not isinstance(before, dict):
        after = after.get("itens")  # sem a chave, era nulo
        return typed_changes(before, after, [])
    return typed_changes(before, after, [])


@pytest.mark.parametrize("target", FORMATS)
def test_random_documents_are_equal_or_warned_at_the_path(target):
    rng = random.Random(408)
    converted = 0
    for number in range(500):
        value = random_value(rng)
        data = writers.write(value, "yaml")[0]
        document = read(data, "yaml")
        value = document.value
        try:
            result = convert(data, "yaml", target)
        except DataError as error:
            assert "conferência" not in str(error), (number, value)
            continue
        converted += 1
        changes = writers.prepare(value, target)[1]
        warned = {notice.path for notice in changes}
        after = read(result.text, target, None if target != "csv" else COMMA).value
        for path in changed_paths(value, after, target):
            assert _path(path) in warned, (number, path, value, result.text)
        assert {notice.code for notice in changes} <= {notice.code for notice in result.notices}
    assert converted > {"csv": 60, "toml": 200, "xml": 400}.get(target, 499)
