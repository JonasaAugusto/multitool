import json
import time

import pytest

from ..model import MAX_BYTES, MAX_DEPTH, MAX_DIGITS, MAX_NODES, DataError, Notice, Number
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
