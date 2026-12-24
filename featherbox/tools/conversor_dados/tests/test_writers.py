import json

import pytest

from .. import writers
from ..model import MAX_DEPTH, DataError, Moment, Number
from ..model import group as group_notices
from ..readers import read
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
