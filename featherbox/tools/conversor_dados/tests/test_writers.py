import csv
import io
import json
import time
import tomllib
from xml.parsers import expat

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


def test_toml_paths_follow_the_original_and_a_null_root_is_omitted():
    assert notices([{"a": None}], "toml")["nulo-omitido"] == (True, 1, "[0].a")
    assert text(None, "toml") == ""
    assert notices(None, "toml") == {"raiz-itens": (False, 1, ""), "nulo-omitido": (True, 1, "")}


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


# XML


def body(value, **options):
    """O XML em uma linha só, sem a declaração."""
    result = text(value, "xml", indent=0, **options)
    declaration = '<?xml version="1.0" encoding="UTF-8"?>\n'
    assert result.startswith(declaration)
    return result.removeprefix(declaration).rstrip("\n")


def same_xml(value):
    """O nosso leitor devolve o mesmo valor, com e sem recuo."""
    for indent in (0, 2):
        assert read(text(value, "xml", indent=indent), "xml").value == value
    return notices(value, "xml") == {}


def test_xml_layout_attributes_and_lists():
    value = {"loja": {"@id": "1", "item": [{"@cor": "azul", "#text": "a"}, "b"], "fim": ""}}
    assert text(value, "xml") == (
        '<?xml version="1.0" encoding="UTF-8"?>\n<loja id="1">\n'
        '  <item cor="azul">a</item>\n  <item>b</item>\n  <fim/>\n</loja>\n'
    )
    assert same_xml(value)


def test_xml_escapes_text_and_attributes():
    risky = "</a>&amp;<b x='1' y=\"2\">]]>\r\n\t fim \r"
    value = {"a": {"@x": risky, "#text": risky}}
    assert same_xml(value)
    seen = []
    parser = expat.ParserCreate()
    parser.buffer_text = True
    parser.StartElementHandler = lambda name, attributes: seen.append((name, attributes))
    parser.CharacterDataHandler = seen.append
    parser.Parse(body(value).encode(), True)
    assert "".join(seen[1:]) == risky and seen[0] == ("a", {"x": risky})


def test_xml_text_beside_elements_gets_no_indentation():
    assert same_xml({"a": {"b": {"c": "1"}, "#text": " x "}})
    assert same_xml({"a": {"@xml:space": "preserve", "b": {"c": ["1", "2"]}, "#text": "  "}})


def test_xml_null_is_an_empty_element_with_loss():
    assert body({"a": {"b": None, "@c": None}}) == '<a c=""><b/></a>'
    assert notices({"a": {"b": None}}, "xml") == {"nulo-vazio": (True, 1, "a.b")}


def test_xml_types_become_text():
    value = {"a": {"i": BIG, "d": PRICE, "b": False, "dia": DAY, "n": Number("inf", False)}}
    assert body(value) == (
        "<a><i>12345678901234567890123</i><d>1.10</d><b>false</b><dia>2026-12-23</dia><n>inf</n></a>"
    )
    assert notices(value, "xml") == {
        "tipo-texto": (False, 3, "a.i, a.d, a.b"),
        "data-texto": (True, 1, "a.dia"),
        "nao-numero": (True, 1, "a.n"),
    }


@pytest.mark.parametrize("value", [["1", "2"], "x", {"a": "1", "b": "2"}, {"a": ["1", "2"]}])
def test_xml_without_a_single_root_uses_raiz(value):
    assert body(value).startswith("<raiz>")
    assert notices(value, "xml") == {"elemento-raiz": (False, 1, "")}


def test_xml_invalid_names_go_to_an_attribute():
    value = {"a": {"preço médio": "1", "1a": ["2", "3"], "preço": "4", "": {"@nome": "5"}}}
    assert body(value) == (
        '<a><campo nome="preço médio">1</campo><campo nome="1a">2</campo><campo nome="1a">3</campo>'
        '<campo nome=""><campo nome="@nome">5</campo></campo><preço>4</preço></a>'
    )
    assert notices(value, "xml") == {
        "nome-invalido": (False, 4, 'a."preço médio", a.1a, a."", a."".@nome'),
        "ordem-chaves": (False, 1, "a"),
    }


@pytest.mark.parametrize("name", ["a><b", "a b='1'", "x:y", "a:b:c", "xmlns:x", "-a", "@a b", "ﬀ:"])
def test_xml_name_cannot_inject_markup_or_undeclared_prefix(name):
    value = {"r": {name: "1", "ok": "2"}}
    assert read(text(value, "xml"), "xml").value == {
        "r": {"campo": {"@nome": name, "#text": "1"}, "ok": "2"}
    }
    assert list(notices(value, "xml")) == ["nome-invalido"]


def test_xml_keeps_declared_namespaces():
    value = {
        "n:a": {"@xmlns:n": "urn:n", "@xmlns": "urn:d", "n:b": {"@n:c": "1", "@xml:lang": "pt"}}
    }
    assert same_xml(value)
    assert "campo" in body({"a": {"@xmlns:n": "", "b": "1"}})
    sibling = {"r": {"a": {"@xmlns:n": "urn:n", "n:b": "1"}, "c": {"n:d": "1"}}}
    assert notices(sibling, "xml") == {"nome-invalido": (False, 1, "r.c.n:d")}


@pytest.mark.parametrize("fmt", ["json", "xml"])
def test_long_keys_and_many_prefixes_do_not_stall(fmt):
    start = time.perf_counter()
    many = {f"@xmlns:n{index}": "urn:n" for index in range(5000)}
    many |= {f"n{index}:a": {"b": BIG} for index in range(5000)}
    assert text({"r": many}, fmt)
    assert text({"k" * 1_000_000: {f"t{index}": BIG for index in range(5000)}}, fmt)
    assert time.perf_counter() - start < 10  # o custo não pode crescer com o quadrado


def test_xml_empty_and_nested_lists():
    value = {"a": {"v": [], "o": {}, "m": [["1", "2"], []], "u": ["x"]}}
    assert body(value) == "<a><v/><o/><m><item>1</item><item>2</item></m><m/><u>x</u></a>"
    assert notices(value, "xml") == {
        "lista-vazia": (True, 2, "a.v, a.m[1]"),
        "objeto-vazio": (True, 1, "a.o"),
        "lista-em-lista": (False, 2, "a.m[0], a.m[1]"),
        "lista-unica": (True, 1, "a.u"),
    }
    assert body([["1", None]]) == "<raiz><item><item>1</item><item/></item></raiz>"
    assert notices([["1", None]], "xml")["nulo-vazio"] == (True, 1, "[0][1]")


def test_xml_text_key_alone_blank_or_out_of_order():
    assert body({"a": {"#text": "x"}}) == "<a>x</a>"
    assert notices({"a": {"#text": "x"}}, "xml") == {"so-texto": (False, 1, "a")}
    blank = {"a": {"b": "1", "#text": " \n"}}
    assert notices(blank, "xml") == {"texto-em-branco": (True, 1, "a.#text")}
    alone = {"a": {"#text": None}, "b c": {"#text": "x"}}
    assert body(alone) == '<raiz><a/><campo nome="b c">x</campo></raiz>'
    assert notices(alone, "xml")["objeto-vazio"] == (True, 1, "a")
    assert notices(alone, "xml")["so-texto"] == (False, 1, '"b c"')
    assert notices({"a": {"#text": "x", "@b": "1"}}, "xml") == {"ordem-chaves": (False, 1, "a")}


@pytest.mark.parametrize("char", ["\x00", "\x0b", "\x1f", "\ufffe"])
def test_xml_control_character_is_refused_with_the_path(char):
    assert "a.b[1]" in fails({"a": {"b": ["x", char]}}, "xml")
    assert "XML não aceita" in fails({"a": {char: "x"}}, "xml")
