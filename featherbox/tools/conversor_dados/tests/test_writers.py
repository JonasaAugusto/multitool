import csv
import io
import json
import tomllib

import pytest
import yaml

from .. import writers
from ..model import MAX_DEPTH, DataError, Moment, Number
from ..model import group as group_notices
from ..readers import ReadOptions, read
from ..writers import WriteOptions, write

BIG = Number("12345678901234567890123", True)
PRICE = Number("1.10", False)
DAY = Moment("data", "2026-12-23")


def text(value, fmt, **options):
    return write(value, fmt, WriteOptions(**options))[0]


def notices(value, fmt, **options):
    """Avisos por código: (perda, contagem, caminhos)."""
    grouped = group_notices(write(value, fmt, WriteOptions(**options))[1])
    return {item.code: (item.loss, item.count, item.path) for item in grouped}


def fails(value, fmt, **options):
    with pytest.raises(DataError) as caught:
        write(value, fmt, WriteOptions(**options))
    return str(caught.value)


# Partes comuns


def test_unknown_format_and_options_are_programming_errors():
    with pytest.raises(ValueError, match="formato"):
        write({}, "ini")
    for options in ({"indent": 9}, {"delimiter": "x"}, {"nulls": "apagar"}):
        with pytest.raises(ValueError, match=next(iter(options))):
            WriteOptions(**options)


@pytest.mark.parametrize(
    ("left", "right", "same"),
    [
        ("1.10", "1.1", True),
        ("11e-1", "1.1", True),
        ("1E+3", "1000", True),
        ("0.00", "0e9", True),
        ("-0.0", "0.0", False),
        ("1e" + "9" * 30, "10e" + "9" * 30, False),
        ("1.0000000000000000000001", "1.0", False),
        ("nan", "inf", False),
    ],
)
def test_number_key_is_exact(left, right, same):
    assert (writers.number_key(left) == writers.number_key(right)) is same


def test_output_limit(monkeypatch):
    monkeypatch.setattr(writers, "MAX_OUTPUT", 1024)
    assert text("a" * 1000, "json")
    assert "limite" in fails("a" * 1025, "json")
    assert "limite" in fails("é" * 600, "json")


# JSON


def test_json_layout_order_and_accents():
    value = {"z": ["ação", {}, []], "a": {"😀": None, "b": True}}
    assert text(value, "json") == (
        '{\n  "z": [\n    "ação",\n    {},\n    []\n  ],\n'
        '  "a": {\n    "😀": null,\n    "b": true\n  }\n}\n'
    )
    assert text(value, "json", indent=0) == (
        '{"z": ["ação", {}, []], "a": {"😀": null, "b": true}}\n'
    )
    assert notices(value, "json") == {}


def test_json_keeps_digits_and_warns_about_rounding():
    value = {"a": BIG, "b": PRICE, "c": Number(str(2**53), True), "d": Number("1e999", False)}
    result = text(value, "json", indent=0)
    assert (
        result == '{"a": 12345678901234567890123, "b": 1.10, "c": 9007199254740992, "d": 1e999}\n'
    )
    assert notices(value, "json") == {"numero-preciso": (False, 2, "a, d")}


def test_json_special_characters_are_read_by_another_parser():
    value = {'aspas " e \\': "\x00\x1f\n\t\u2028\x7f"}
    assert json.loads(text(value, "json")) == value


def test_json_date_becomes_text_with_a_notice():
    assert text([DAY], "json", indent=0) == '["2026-12-23"]\n'
    assert notices([DAY], "json") == {"data-texto": (False, 1, "[0]")}


def test_json_nan_and_infinity_become_null_with_loss():
    value = {"a": [Number("nan", False), Number("-inf", False)]}
    assert text(value, "json", indent=0) == '{"a": [null, null]}\n'
    assert notices(value, "json") == {"nao-numero": (True, 2, "a[0], a[1]")}


@pytest.mark.parametrize("fmt", list(writers._ADAPTERS))
def test_half_character_is_refused_with_the_path(fmt):
    assert "[0].nome" in fails([{"nome": "\ud83d"}], fmt)
    assert "Unicode" in fails([{"\ud83d": "x"}], fmt)


@pytest.mark.parametrize("fmt", list(writers._ADAPTERS))
def test_too_deep_is_refused(fmt):
    value = "x"
    for _ in range(MAX_DEPTH + 1):
        value = {"a": value}
    assert "níveis" in fails([value], fmt)


def test_json_accepts_the_same_depth_as_the_reader():
    data = "[" * MAX_DEPTH + "]" * MAX_DEPTH
    assert text(read(data, "json").value, "json", indent=0) == data + "\n"


# YAML

TRICKY = (
    *("no", "Y", "on", "0123", "1e3", "0o17", "0x1F", "12:30", "1_000", "null", "~", "", " x "),
    *("2026-12-23", ".inf", "+5", "-", "- a", "a: b", "a #b", "# a", "<<", "=", "&a", "*a", "!x"),
    *("---", "%TAG", "a\nb", "a\n", "a\n\n", "\na", " a\nb", "a \nb", "a\n---\nb", "a\r\nb", "\r"),
    *("a\tb", "\ta\nb", "a\n\tb", "\x00", "\x85", "a\u2028b", "a\n\u2029b", "\ufeff", "\ufeffa\nb"),
    *("ação", "😀", "a\n😀", "\U0010ffff", "'", '"', "\\n", "{", "[a]", "a" * 300, "a b " * 90),
)


@pytest.mark.parametrize("sample", TRICKY)
def test_yaml_text_stays_text_in_two_readers(sample):
    for value in (sample, [sample], {sample: [{sample: sample}], "b": {"c": [[sample]]}}):
        result = text(value, "yaml")
        assert read(result, "yaml").value == value
        assert yaml.safe_load(result) == value
        assert notices(value, "yaml") == {}


def test_yaml_layout_order_and_accents():
    value = {"z": ["ação", {"b": True, "a": None}, {}, []], "a": "linha 1\nlinha 😀"}
    assert text(value, "yaml") == (
        "z:\n- ação\n- b: true\n  a: null\n- {}\n- []\na: |-\n  linha 1\n  linha 😀\n"
    )


def test_yaml_numbers_keep_digits_and_type_in_both_versions():
    value = [BIG, PRICE, Number("1e400", False), Number("1E-7", False), Number("-0", True)]
    result = text(value, "yaml")
    assert result == "- 12345678901234567890123\n- 1.10\n- 1.0e+400\n- 1.0e-7\n- -0\n"
    assert [type(item) for item in yaml.safe_load(result)] == [int, float, float, float, int]
    assert notices(value, "yaml") == {"numero-preciso": (False, 2, "[0], [2]")}


def test_yaml_keeps_nan_infinity_and_dates():
    value = [Number("nan", False), Number("-inf", False), DAY]
    value.append(Moment("data-hora", "2026-12-23T10:00:00.1234567890-03:00"))
    assert read(text(value, "yaml"), "yaml").value == value
    assert notices(value, "yaml") == {}


def test_yaml_time_of_day_becomes_text_with_a_notice():
    assert text([Moment("hora", "07:32:00")], "yaml") == '- "07:32:00"\n'
    assert notices([Moment("hora", "07:32:00")], "yaml") == {"data-texto": (False, 1, "[0]")}
    long = Moment("data-hora", "2026-12-23T10:00:00." + "1" * 101)
    assert notices([long], "yaml") == {"data-texto": (False, 1, "[0]")}


def test_yaml_never_uses_aliases():
    shared = {"a": ["x"]}
    assert text([shared, shared], "yaml") == "- a:\n  - x\n- a:\n  - x\n"


# TOML


def test_toml_values_are_read_by_another_parser():
    value = {
        "texto": 'á "😀" \\ \x00\x7f\r\n\u2028',
        "": {"a.b": [True, False], "ção": {}},
        "n": {"i": Number("-9223372036854775808", True), "d": PRICE, "inf": Number("-inf", False)},
        "listas": [[[]], [{"a": "b"}]],
        "tabelas": [{"nome": "x" * 100, "sub": {"a": "1"}}, {}],
    }
    result = text(value, "toml")
    assert "d = 1.10\n" in result
    assert read(result, "toml").value == {
        key: value[key] for key in ("texto", "listas", "", "n", "tabelas")
    }
    parsed = tomllib.loads(result)
    assert parsed["texto"] == value["texto"]
    assert parsed["tabelas"] == value["tabelas"]
    assert notices(value, "toml") == {"ordem-chaves": (False, 1, "")}


def test_toml_order_notice_only_when_it_can_change():
    kept = {"a": "1", "lista": [{"x": "1"}], "t": {"b": "1"}, "u": {}}
    assert list(read(text(kept, "toml"), "toml").value) == list(kept)
    assert notices(kept, "toml") == {}
    moved = {"s": {"t": {}, "a": "1"}}
    assert list(read(text(moved, "toml"), "toml").value["s"]) == ["a", "t"]
    assert notices(moved, "toml") == {"ordem-chaves": (False, 1, "s")}


def test_toml_null_key_is_omitted_with_loss():
    value = {"a": None, "b": {"c d": None, "e": "1"}}
    assert text(value, "toml") == '[b]\ne = "1"\n'
    assert notices(value, "toml") == {"nulo-omitido": (True, 2, 'a, b."c d"')}


def test_toml_null_in_list_is_refused_with_the_path():
    assert "a[1]" in fails({"a": ["x", None]}, "toml")


def test_toml_null_as_empty_text_when_asked():
    value = {"a": None, "b": [None]}
    assert read(text(value, "toml", nulls="vazio"), "toml").value == {"a": "", "b": [""]}
    assert notices(value, "toml", nulls="vazio") == {"nulo-vazio": (True, 2, "a, b[0]")}


def test_toml_integer_out_of_64_bits_is_refused():
    assert text({"a": Number(str(2**63 - 1), True)}, "toml")
    assert "a.b" in fails({"a": {"b": Number(str(2**63), True)}}, "toml")
    assert "64 bits" in fails({"a": Number(str(-(2**63) - 1), True)}, "toml")


def test_toml_huge_exponent_is_refused():
    assert "Expoente" in fails({"a": Number("1e" + "9" * 30, False)}, "toml")


@pytest.mark.parametrize("value", [["x"], "x", Number("5", True)])
def test_toml_root_that_is_not_an_object_goes_to_itens(value):
    assert read(text(value, "toml"), "toml").value == {"itens": value}
    assert notices(value, "toml") == {"raiz-itens": (False, 1, "")}


def test_toml_dates_and_long_fractions():
    value = {
        "a": DAY,
        "b": Moment("hora", "07:32:00.5"),
        "c": Moment("data-hora", "2026-12-23T10:00:00.1234560-03:00"),
        "d": Moment("data-hora", "2026-12-23T10:00:00.1234567Z"),
    }
    parsed = tomllib.loads(text(value, "toml"))
    assert parsed["b"].microsecond == 500_000
    assert parsed["c"].isoformat() == "2026-12-23T10:00:00.123456-03:00"
    assert notices(value, "toml") == {"fracao-cortada": (True, 1, "d")}


def test_toml_mixed_list_has_a_notice():
    value = {"a": ["x", True], "b": [Number("1", True), PRICE], "c": [PRICE, PRICE]}
    assert read(text(value, "toml"), "toml").value == value
    assert notices(value, "toml") == {"lista-mista": (False, 2, "a, b")}


# CSV


def test_csv_is_read_by_another_parser():
    value = [
        {"nome": 'Ana "A", S.', "obs;": "linha 1\r\nlinha 2\n", " c ": "ação 😀"},
        {"nome": " x ", "obs;": "\x00\t", " c ": "'"},
    ]
    for delimiter, char in ((",", ","), (";", ";"), ("tab", "\t"), ("|", "|")):
        result = text(value, "csv", delimiter=delimiter)
        assert list(csv.DictReader(io.StringIO(result, newline=""), delimiter=char)) == value
        assert read(result, "csv", ReadOptions(delimiter=delimiter)).value == value
        assert notices(value, "csv", delimiter=delimiter) == {}


def test_csv_layout():
    assert text([{"a": "1", "b": "x"}], "csv") == "a,b\r\n1,x\r\n"
    assert text([{"\ufeffa": ""}, {"\ufeffa": "b"}], "csv") == '"\ufeffa"\r\n""\r\nb\r\n'


def test_csv_null_and_missing_become_the_same_empty_cell_with_loss():
    value = [{"a": None, "b": ""}, {"b": "x"}, {"c": "y"}]
    assert text(value, "csv") == "a,b,c\r\n,,\r\n,x,\r\n,,y\r\n"
    assert notices(value, "csv") == {
        "celula-vazia": (True, 6, "[0].a, [0].c, [1].a, [1].c, [2].a, …"),
    }


def test_csv_types_become_text():
    value = [{"i": BIG, "d": PRICE, "b": True, "dia": DAY, "n": Number("nan", False)}]
    assert text(value, "csv") == (
        "i,d,b,dia,n\r\n12345678901234567890123,1.10,true,2026-12-23,nan\r\n"
    )
    assert notices(value, "csv") == {
        "tipo-texto": (False, 3, "[0].i, [0].d, [0].b"),
        "data-texto": (True, 1, "[0].dia"),
        "nao-numero": (True, 1, "[0].n"),
    }


def test_csv_nested_value_is_json_in_the_cell():
    value = [{"a": ["x", {"b": Number("nan", False)}], "c": {}}]
    [row] = csv.DictReader(io.StringIO(text(value, "csv"), newline=""))
    assert json.loads(row["a"]) == ["x", {"b": None}]
    assert row["c"] == "{}"
    assert notices(value, "csv") == {
        "celula-json": (False, 2, "[0].a, [0].c"),
        "nao-numero": (True, 1, "[0].a[1].b"),
    }


def test_csv_formula_has_a_notice_and_is_not_changed():
    cells = ["=1+1", "+cmd", "-2+3", "@SUM(A1)", "\t=1", "-5", "+1,5", "1=1"]
    value = [{"a": cell} for cell in cells]
    assert read(text(value, "csv"), "csv", ReadOptions(delimiter=",")).value == value
    assert notices(value, "csv") == {
        "formula": (False, 5, "[0].a, [1].a, [2].a, [3].a, [4].a"),
    }


def test_csv_column_order_has_a_notice():
    value = [{"a": "1", "b": "2"}, {"b": "3", "a": "4"}]
    assert text(value, "csv") == "a,b\r\n1,2\r\n4,3\r\n"
    assert notices(value, "csv") == {"ordem-chaves": (False, 1, "[1]")}


def test_csv_list_inside_an_object_loses_the_name_with_a_notice():
    value = {"clientes": {"cliente": [{"a": "1"}]}}
    assert text(value, "csv") == "a\r\n1\r\n"
    assert notices(value, "csv") == {"nome-da-lista": (True, 1, "clientes.cliente")}


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ({"a": "1"}, "lista de objetos"),
        ({"a": [{"b": "1"}], "c": "2"}, "lista de objetos"),
        (["x"], "lista de objetos"),
        (None, "lista de objetos"),
        ([], "vazia"),
        ([{}, {}], "nenhuma coluna"),
        ([{" ": "1"}], "sem nome"),
        ([{str(index): "x"} for index in range(1000)], "1000 colunas"),
    ],
)
def test_csv_other_shapes_are_refused_with_the_reason(value, message):
    assert message in fails(value, "csv")
