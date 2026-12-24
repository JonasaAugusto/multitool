import json
import random
import time

import pytest
import yaml

from .. import readers
from ..model import MAX_BYTES, MAX_DEPTH, MAX_DIGITS, MAX_NODES, DataError, Moment, Notice, Number
from ..model import group as group_notices
from ..readers import ReadOptions, decode_text, read

LAST = ReadOptions(duplicates="ultima")


def value(data, fmt, options=None):
    return read(data, fmt, options).value


def notices(data, fmt, options=None):
    """Avisos por código: (perda, contagem, caminhos)."""
    grouped = group_notices(read(data, fmt, options).notices)
    return {item.code: (item.loss, item.count, item.path) for item in grouped}


def fails(data, fmt, options=None):
    with pytest.raises(DataError) as caught:
        read(data, fmt, options)
    return caught.value


def fails_at(data, fmt, line, column, options=None):
    error = fails(data, fmt, options)
    assert (error.line, error.column) == (line, column), str(error)
    assert f"(linha {line}, coluna {column})" in str(error)
    return str(error)


# Modelo


def test_error_message_carries_the_position():
    assert str(DataError("Ruim", 2, 5)) == "Ruim (linha 2, coluna 5)"
    assert str(DataError("Ruim", 2)) == "Ruim (linha 2)"
    assert str(DataError("Ruim")) == "Ruim"


def test_group_joins_by_code_and_keeps_five_paths():
    many = [Notice(True, "x", "Perdeu", f"a[{index}]") for index in range(7)]
    other = Notice(False, "y", "Mudou", count=3)
    assert group_notices([*many, other]) == (
        Notice(True, "x", "Perdeu", "a[0], a[1], a[2], a[3], a[4], …", 7),
        other,
    )


# Entrada


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16"])
def test_decode_accepts_utf8_and_utf16_with_bom(encoding):
    assert decode_text("ação".encode(encoding)) == "ação"


def test_other_encodings_are_refused_with_the_position():
    error = fails('{\n"a": "ação"}'.encode("latin-1"), "json")
    assert (error.line, error.column) == (2, 8)
    assert "UTF-8" in str(error)
    assert "UTF-32" in str(fails("{}".encode("utf-32"), "json"))


def test_size_limit_counts_bytes():
    assert "5 MB" in str(fails(b" " * (MAX_BYTES + 1), "json"))
    assert "5 MB" in str(fails("é" * (MAX_BYTES // 2 + 1), "json"))


def test_unknown_format_and_options_are_programming_errors():
    with pytest.raises(ValueError, match="formato"):
        read("", "ini")
    with pytest.raises(ValueError, match="duplicates"):
        ReadOptions(duplicates="primeira")
    with pytest.raises(ValueError, match="delimiter"):
        ReadOptions(delimiter="x")


# JSON


def test_json_numbers_keep_every_digit():
    data = "[12345678901234567890123, 1.10, 1e999, -0, 1.0000000000000000001, 1E+5]"
    assert value(data, "json") == [
        Number("12345678901234567890123", True),
        Number("1.10", False),
        Number("1e999", False),
        Number("-0", True),
        Number("1.0000000000000000001", False),
        Number("1E+5", False),
    ]
    assert notices(data, "json") == {}


def test_json_text_that_looks_like_something_else_stays_text():
    data = {"a": "NO", "b": "0123", "c": "2026-12-23", "d": "NaN", "e": None, "f": True}
    assert value(json.dumps(data), "json") == data


def test_json_repeated_key():
    data = '{"servidor": {"portas": [1, {"a": 1, "a": 2}]}}'
    assert "servidor.portas[1].a" in str(fails(data, "json"))
    assert value(data, "json", LAST)["servidor"]["portas"][1] == {"a": Number("2", True)}
    assert notices(data, "json", LAST) == {"chave-repetida": (True, 1, "servidor.portas[1].a")}


def test_json_path_quotes_unusual_keys():
    assert 'Chave repetida: "a.b"."c\\nd"' in str(fails('{"a.b": {"c\\nd":1,"c\\nd":2}}', "json"))


@pytest.mark.parametrize(
    ("data", "line", "column", "message"),
    [
        ('{\n "a": NaN}', 2, 7, "NaN"),
        ("[-Infinity]", 1, 2, "-Infinity"),
        ("[1,\n 2,]", 2, 4, "vírgula"),
        ('{"a": 1,\n}', 2, 1, "vírgula"),
        ('{\n// oi\n"a": 1}', 2, 1, "comentários"),
        ("{'a': 1}", 1, 2, "aspas duplas"),
        ('["a\nb"]', 1, 4, "controle"),
        ("[1] 2", 1, 5, "depois do fim"),
        ('["a', 1, 2, "fechamento"),
        ("", 1, 1, "vazio"),
    ],
)
def test_json_errors_have_line_and_column(data, line, column, message):
    assert message in fails_at(data, "json", line, column)


def test_json_limits():
    deep = "[" * MAX_DEPTH + "]" * MAX_DEPTH
    assert read(deep, "json")
    assert "níveis" in fails_at("[" + deep + "]", "json", 1, MAX_DEPTH + 1)
    assert "níveis" in str(fails("[" * 1_000_000, "json"))
    assert len(value("[" + "1," * (MAX_NODES - 2) + "1]", "json")) == MAX_NODES - 1
    assert "200.000 valores" in str(fails("[" + "1," * (MAX_NODES - 1) + "1]", "json"))
    assert value("9" * MAX_DIGITS, "json").text == "9" * MAX_DIGITS
    assert "dígitos" in fails_at("[" + "9" * (MAX_DIGITS + 1) + "]", "json", 1, 2)


def test_json_limits_ignore_brackets_inside_text():
    assert value(json.dumps("[" * 500 + '\\"' + "," * MAX_NODES), "json")


def test_json_hostile_text_does_not_stall():
    started = time.perf_counter()
    fails('"' + '\\"' * 1_000_000, "json")
    fails("[" + " " * 4_000_000, "json")
    assert time.perf_counter() - started < 3


def test_json_half_character_is_refused():
    assert "nome" in str(fails('{"nome": "\\ud800"}', "json"))
    assert fails('{"\\ud800": 1}', "json")
    assert value('"\\ud83d\\ude00"', "json") == "😀"


def test_many_notices_are_counted_without_keeping_all_paths():
    data = "[" + ",".join(['{"a":1,"a":2}'] * 1000) + "]"
    assert len(read(data, "json", LAST).notices) == 6
    assert notices(data, "json", LAST)["chave-repetida"][1] == 1000


# TOML


def test_toml_numbers_and_dates_keep_the_spelling():
    data = """
a = 12345678901234567890123
b = 1.10
c = 1e400
d = [+5, 1_000.50, -inf, nan, 0xFF]
e = 2026-12-23
f = 2026-12-23 07:32:00.123456789-03:00
g = 07:32:00
h = {x = 1979-05-27t07:32:00z, y = true}
i = "NO"
"""
    assert value(data, "toml") == {
        "a": Number("12345678901234567890123", True),
        "b": Number("1.10", False),
        "c": Number("1e400", False),
        "d": [
            Number("5", True),
            Number("1000.50", False),
            Number("-inf", False),
            Number("nan", False),
            Number("255", True),
        ],
        "e": Moment("data", "2026-12-23"),
        "f": Moment("data-hora", "2026-12-23 07:32:00.123456789-03:00"),
        "g": Moment("hora", "07:32:00"),
        "h": {"x": Moment("data-hora", "1979-05-27T07:32:00Z"), "y": True},
        "i": "NO",
    }
    assert notices(data, "toml") == {
        "base": (False, 1, "d[4]"),
        "fracao-de-segundo": (False, 1, "f"),
    }


def test_toml_order_of_the_file_does_not_mix_values():
    data = (
        "[a.b]\nx = 1\n[c]\nx = 2\n[a]\ny = 3\n[[d]]\nx = 4\n[a.e]\n0xF = 5\n1.2 = 6\n[[d]]\nx = 7"
    )
    number = {digit: Number(str(digit), True) for digit in range(1, 8)}
    assert value(data, "toml") == {
        "a": {
            "b": {"x": number[1]},
            "y": number[3],
            "e": {"0xF": number[5], "1": {"2": number[6]}},
        },
        "c": {"x": number[2]},
        "d": [{"x": number[4]}, {"x": number[7]}],
    }


def test_toml_comments_are_counted_and_text_is_ignored():
    data = """
# um
a = "x # não" # dois
b = 'x # não'
c = \"\"\"
# não \\"\"\" "" # não
\"\"\"\"\"
d = '''
# não '' # não
'''
e = [ # três
  1, # quatro
]
"f # não" = 1
"""
    assert notices(data, "toml") == {"comentario": (True, 4, "")}


@pytest.mark.parametrize(
    ("data", "line", "column", "message"),
    [
        ("a = 1\r\nb = x", 2, 5, "aspas"),
        ("a = 1\na = 2", 2, 6, "repetida"),
        ("[a]\n[a]", 2, 3, "repetida"),
        ("a = [1", 1, 7, "colchete"),
        ("a = 2026-02-30", 1, 5, "Data"),
        ("a 1", 1, 3, "igual"),
        ('a = "x', 1, 7, "fechamento"),
    ],
)
def test_toml_errors_have_line_and_column(data, line, column, message):
    assert message in fails_at(data, "toml", line, column)
    assert "at line" not in str(fails(data, "toml"))


def test_toml_limits():
    assert "níveis" in fails_at("a = " + "[" * 100_000, "toml", 1, 5 + MAX_DEPTH)
    assert "níveis" in str(fails("a." * 1_000_000 + "a = 1", "toml"))
    assert "níveis" in str(fails(f"[{'a.' * 60}a]\n{'b.' * 60}b = 1", "toml"))
    assert "200.000 valores" in str(fails("a = [" + "1," * MAX_NODES + "1]", "toml"))
    assert "dígitos" in fails_at("a = " + "9" * (MAX_DIGITS + 1), "toml", 1, 5)
    assert "dígitos" in str(fails("a = 0x" + "f" * (MAX_DIGITS - 10), "toml"))
    assert value("", "toml") == {}


# YAML


@pytest.fixture(params=["libyaml", "python"])
def loader(request, monkeypatch):
    """Cada teste roda com o leitor em C e com o leitor em Python."""
    if request.param == "python":
        monkeypatch.setattr(readers, "_yaml_loader", lambda: yaml.SafeLoader)
    elif not yaml.__with_libyaml__:
        pytest.skip("PyYAML sem a libyaml")


@pytest.mark.parametrize(
    "text",
    ["NO", "no", "yes", "on", "Off", "y", "0123", "0890", "-007", "00.5", "1_000", "12:30:45"]
    + ["190:20:30", "2026-02-30", "2001-1-1 1:02:03"],
)
def test_yaml_ambiguous_text_is_kept_with_a_notice(loader, text):
    assert value(f"a: [{text}]", "yaml") == {"a": [text]}
    assert notices(f"a: [{text}]", "yaml") == {"texto-sem-aspas": (False, 1, "a[0]")}
    for quote in "'\"":
        assert value(f"a: {quote}{text}{quote}", "yaml") == {"a": text}
        assert notices(f"a: {quote}{text}{quote}", "yaml") == {}


@pytest.mark.parametrize(
    ("text", "expected", "code"),
    [
        ("", None, None),
        ("~", None, None),
        ("null", None, None),
        ("true", True, None),
        ("False", False, None),
        ("12345678901234567890123", Number("12345678901234567890123", True), None),
        ("-0", Number("-0", True), None),
        ("1.10", Number("1.10", False), None),
        (".5", Number("0.5", False), None),
        ("-1.", Number("-1.0", False), None),
        ("1.0e+999", Number("1.0e+999", False), None),
        ("1E+400", Number("1E+400", False), "expoente-sem-ponto"),
        ("+5511999998888", Number("5511999998888", True), "sinal-de-mais"),
        ("0o17", Number("15", True), "base"),
        ("0xFF", Number("255", True), "base"),
        ("-.INF", Number("-inf", False), None),
        (".nan", Number("nan", False), None),
        ("2026-12-23", Moment("data", "2026-12-23"), None),
        ("2026-12-23 07:32:00.5Z", Moment("data-hora", "2026-12-23 07:32:00.5Z"), None),
        ("nada", "nada", None),
        ("1.2.3", "1.2.3", None),
        (".", ".", None),
        ("! 12", "12", None),
        ("!!str 12", "12", None),
        ("!!str NO", "NO", None),
        ("!!int '12'", Number("12", True), None),
        ("!!float 3", Number("3.0", False), None),
        ("!!timestamp '2026-12-23'", Moment("data", "2026-12-23"), None),
        ("|\n  0123\n", "0123\n", None),
    ],
)
def test_yaml_types_follow_version_1_2(loader, text, expected, code):
    assert value(f"a: {text}", "yaml") == {"a": expected}
    assert list(notices(f"a: {text}", "yaml")) == ([code] if code else [])


def test_yaml_keys_become_text(loader):
    data = "1: a\ntrue: b\n2026-12-23: c\n~: d\nno: e\n0x1F: f\n'2': g"
    assert list(value(data, "yaml")) == ["1", "true", "2026-12-23", "~", "no", "0x1F", "2"]
    assert notices(data, "yaml") == {
        "chave-nao-texto": (False, 5, '1, true, 2026-12-23, "~", 0x1F'),
        "texto-sem-aspas": (False, 1, "no"),
    }
    assert "Chave repetida: 1" in fails_at("1: a\n'1': b", "yaml", 2, 1)
    assert fails_at("? [1, 2]\n: a", "yaml", 1, 3)


def test_yaml_repeated_key(loader):
    data = "servidor:\n  - a: 1\n    a: 2"
    assert "servidor[0].a" in fails_at(data, "yaml", 3, 5)
    assert value(data, "yaml", LAST) == {"servidor": [{"a": Number("2", True)}]}
    assert notices(data, "yaml", LAST) == {"chave-repetida": (True, 1, "servidor[0].a")}


@pytest.mark.parametrize(
    ("data", "tag"),
    [
        ("!!python/object/apply:os.system ['echo oi']", "!!python/object/apply:os.system"),
        ("!!python/name:os.system ''", "!!python/name:os.system"),
        ("!minha {a: 1}", "!minha"),
        ("!!binary aGk=", "!!binary"),
        ("!!set {a, b}", "!!set"),
        ("!!map [1]", "!!map"),
        ("!<tag:exemplo.com,2026:x> 1", "tag:exemplo.com,2026:x"),
    ],
)
def test_yaml_object_tags_are_refused(loader, data, tag):
    assert tag in fails_at(f"a: {data}", "yaml", 1, 4)


def test_yaml_value_that_does_not_match_the_tag(loader):
    for text in ("!!int abc", "!!int 1.5", "!!bool yes", "!!null x", "!!timestamp ontem"):
        assert "não combina" in fails_at(f"a: {text}", "yaml", 1, 4)


def test_yaml_aliases_are_copied(loader):
    data = "a: &x [1, {b: 2}]\nc: *x\nd: *x"
    result = value(data, "yaml")
    assert result["a"] == result["c"] == result["d"]
    assert result["a"] is not result["c"] and result["a"][1] is not result["c"][1]
    assert notices(data, "yaml") == {"alias": (False, 2, "")}


def test_yaml_bomb_is_refused_before_expanding(loader):
    lines = ["a0: &a0 [x, x, x, x, x, x, x, x, x]"]
    for level in range(1, 9):
        lines.append(f"a{level}: &a{level} [{', '.join([f'*a{level - 1}'] * 9)}]")
    started = time.perf_counter()
    assert "200.000 valores" in str(fails("\n".join(lines), "yaml"))
    assert time.perf_counter() - started < 1
    text = "a: &a '" + "x" * 1_000_000 + "'\nb: [" + "*a, " * 20 + "]"
    assert "texto demais" in str(fails(text, "yaml"))


def test_yaml_depth_counts_what_aliases_hide(loader):
    assert "níveis" in fails_at("[" * 50_000, "yaml", 1, MAX_DEPTH + 1)
    assert "níveis" in str(fails("- " * 50_000, "yaml"))
    half = "[" * 60 + "]" * 60
    assert "níveis" in str(fails(f"- &a {half}\n- {'[' * 50}*a{']' * 50}", "yaml"))
    exact = "[" * MAX_DEPTH + "]" * MAX_DEPTH
    assert read(exact, "yaml")


def test_yaml_references_without_a_target(loader):
    assert "contém" in fails_at("a: &a\n  b: *a", "yaml", 2, 6)
    assert "âncora" in fails_at("a: *x", "yaml", 1, 4)
    assert "âncora" in str(fails("a: &x 1\n---\nb: *x", "yaml"))


def test_yaml_documents(loader):
    assert value("a: 1\n---\nb\n", "yaml") == [{"a": Number("1", True)}, "b"]
    assert notices("a\n---\nb\n", "yaml") == {"varios-documentos": (False, 1, "")}
    assert value("", "yaml") is None


@pytest.mark.parametrize(
    ("data", "line", "message"),
    [
        ("a: 1\nb: c: d", 2, "Dois-pontos"),
        ("a: 1\n\tb: 2", 2, ""),
        ("a: [1, 2", 1, "fechamento"),
        ("a: 'x", 1, "aspas"),
        ('a: "\\z"', 1, "Barra"),
        ("a:\n  - b\n c: d", 3, "Recuo"),
        ("é: \x01", 1, "controle"),
        ("a: @x", 1, "crase"),
        ("a: !x!y 1", 1, "prefixo"),
    ],
)
def test_yaml_errors_are_translated_and_have_a_position(loader, data, line, message):
    error = fails(data, "yaml")
    assert error.line == line and error.column >= 1
    assert message in str(error)
    assert "expected" not in str(error) and "found" not in str(error)


def test_yaml_half_character_and_huge_code_are_refused(loader):
    assert fails('a: "\\ud800"', "yaml")
    assert fails('a: "\\UFFFFFFFF"', "yaml")


def test_yaml_long_number(loader):
    assert "dígitos" in fails_at("a: " + "9" * (MAX_DIGITS + 1), "yaml", 1, 4)
    assert "dígitos" in fails_at("a: 0x" + "f" * (MAX_DIGITS - 10), "yaml", 1, 4)


def test_yaml_merge(loader):
    data = """
base: &b {x: a, y: b}
outra: &o {y: c, z: d}
uma: {y: meu, <<: *b}
duas: {<<: [*b, *o], w: e}
texto: {'<<': f}
"""
    result = value(data, "yaml")
    assert result["uma"] == {"x": "a", "y": "meu"}
    assert result["duas"] == {"x": "a", "y": "b", "z": "d", "w": "e"}
    assert result["texto"] == {"<<": "f"}
    assert notices(data, "yaml") == {
        "alias": (False, 3, ""),
        "mesclagem": (False, 2, "uma, duas"),
    }


def test_yaml_merge_errors(loader):
    assert "só aceita objetos" in fails_at("<<: 1", "yaml", 1, 5)
    assert "só aceita objetos" in fails_at("<<: [{a: 1}, b]", "yaml", 1, 5)
    assert "repetida" in fails_at("<<: {a: 1}\n<<: {b: 1}", "yaml", 2, 1)
    assert "a.b" in fails_at("a:\n  <<: {b: 1}\n  b: 1\n  b: 2", "yaml", 4, 3)


def test_yaml_comments_are_counted_and_text_is_ignored(loader):
    data = """# 😀 um
a: "x # não" # dois
b: 'x # não'
c: | # três
  # não
  x # não
# quatro
d: x#não
e: [1, # cinco # ainda cinco
  2]
f: >-
  # não
# seis"""
    assert notices(data, "yaml") == {"comentario": (True, 6, "")}
    assert notices(data.replace("\n", "\r\n"), "yaml") == {"comentario": (True, 6, "")}


def test_yaml_too_many_directives_do_not_stall(loader):
    data = "".join(f"%TAG !a{index}! tag:x\n" for index in range(100_000)) + "--- a"
    started = time.perf_counter()
    assert "%TAG" in fails_at(data, "yaml", 101, 1)
    assert time.perf_counter() - started < 1
    assert value("%TAG !e! tag:yaml.org,2002:\n--- !e!str 1", "yaml") == "1"


def test_toml_lone_carriage_return_is_refused():
    assert "Retorno" in fails_at('a = 1\r\nb = """\r\r\n"""', "toml", 2, 8)


# Os cinco formatos

SAMPLES = {
    "json": '{"a": [1, -2.5e3, "x\\n", null, true], "b": {"c": {}}}',
    "yaml": "a: &x [1, NO, 'q']\nb: *x\nc: {d: 0123, <<: {e: ~}} # c\nf: |\n  t\n---\n- !!str 1\n",
    "toml": "a.b = 1 # c\n[t]\nx = [1, 2.5, 'q']\nd = 2026-12-23T10:00:00Z\n[[u]]\nz = {k = 0xF}\n",
    "csv": 'a;b;c\n1;"x;""y""";3\n4;5;6\n',
    "xml": "<a x='1'><b>t &amp; u</b><!-- c --><b/>m<c><![CDATA[z]]></c></a>",
}


@pytest.mark.parametrize("fmt", SAMPLES)
def test_damaged_files_only_raise_data_error(fmt):
    """Estragos ao acaso, com semente fixa: o arquivo é lido ou recusado, e nada mais escapa."""
    chance = random.Random(405)
    pieces = [*"{}[]:,\"'#\\\n\r\t =-.019eE+_<>&/!*|%?@a\0é😀", '"""', "'''", "<<", "---"]
    for _ in range(800):
        data = SAMPLES[fmt]
        for _ in range(chance.randint(1, 4)):
            start = chance.randrange(len(data) + 1)
            data = data[:start] + chance.choice(pieces) + data[start + chance.randrange(4) :]
        try:
            read(data, fmt, chance.choice([None, LAST]))
        except DataError as error:
            assert str(error)
