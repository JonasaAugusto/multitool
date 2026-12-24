import csv

import pytest

from ..model import MAX_NODES, DataError, Number
from ..model import group as group_notices
from ..readers import ReadOptions, read

TYPES = ReadOptions(detect_types=True)


def value(data, fmt, options=None):
    return read(data, fmt, options).value


def notices(data, fmt, options=None):
    """Avisos por código: (perda, contagem, caminhos)."""
    grouped = group_notices(read(data, fmt, options).notices)
    return {item.code: (item.loss, item.count, item.path) for item in grouped}


def fails_at(data, fmt, line, column, options=None):
    with pytest.raises(DataError) as caught:
        read(data, fmt, options)
    error = caught.value
    assert (error.line, error.column) == (line, column), str(error)
    return str(error)


# CSV


def test_csv_values_stay_as_written():
    data = 'nome,código,obs\r\nAna,0123,"a ""b"", c\r\nd"\r\n" x ",=1+1,\r\n'
    assert value(data, "csv") == [
        {"nome": "Ana", "código": "0123", "obs": 'a "b", c\r\nd'},
        {"nome": " x ", "código": "=1+1", "obs": ""},
    ]
    assert notices(data, "csv") == {}


@pytest.mark.parametrize(
    ("data", "line", "column", "message"),
    [
        ("a,b\n1,2\n1,2,3,4", 3, 5, "2 colunas, mas esta linha tem 4"),
        ("a,b\n1,2\n1", 3, 1, "2 colunas, mas esta linha tem 1"),
        ('a,b\n"1\n2",2\n1,2,3', 4, 5, "tem 3"),
        ("a,b,a\n1,2,3", 1, 5, "Coluna repetida: a"),
        ("a, ,b\n1,2,3", 1, 3, "Coluna sem nome"),
        ('a,b\r\n1,"2\r\n3,4\r\n', 2, 3, "não fechadas"),
        ('a,b\n1,"2"x', 2, 6, "em dobro"),
        ('"a', 1, 1, "não fechadas"),
    ],
)
def test_csv_errors_have_line_and_column(data, line, column, message):
    assert message in fails_at(data, "csv", line, column)


def test_csv_empty_file_is_refused():
    fails_at("\n\n", "csv", None, None)


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ("a;b\n1,5;2,5", {"a": "1,5", "b": "2,5"}),
        ("a;b\nx;1,5", {"a": "x", "b": "1,5"}),
        ("a\tb\nx, y\tz", {"a": "x, y", "b": "z"}),
        ("a|b\n1|2", {"a": "1", "b": "2"}),
        ('"a";"b"\n"1,2";"3"', {"a": "1,2", "b": "3"}),
        ("a\nx y", {"a": "x y"}),
    ],
)
def test_csv_delimiter_is_found(data, expected):
    assert value(data, "csv") == [expected]


@pytest.mark.parametrize("data", ["a,b;c\n1,2;3", "preço\n1,5\n2"])
def test_csv_doubtful_delimiter_asks(data):
    assert "separador" in fails_at(data, "csv", None, None)
    assert value(data, "csv", ReadOptions(delimiter=";"))


def test_csv_blank_lines_and_lone_header_are_warned():
    assert notices("a,b\n\n1,2\n\n", "csv") == {"linha-em-branco": (True, 2, "")}
    assert value("a,b\n", "csv") == []
    assert notices("a,b\n", "csv") == {"so-cabecalho": (True, 1, "")}


def test_csv_types_only_when_asked():
    data = "n,d,vazio\n10,1.50,\n-3,2,7\n"
    assert value(data, "csv")[0] == {"n": "10", "d": "1.50", "vazio": ""}
    assert value(data, "csv", TYPES) == [
        {"n": Number("10", True), "d": Number("1.50", False), "vazio": ""},
        {"n": Number("-3", True), "d": Number("2", True), "vazio": Number("7", True)},
    ]
    assert notices(data, "csv", TYPES)["tipo-detectado"][:2] == (False, 5)


@pytest.mark.parametrize(
    "text",
    ["0123", "+55", "1e5", "00:10", "123.456.789-09", "12345678909", "1.234.567", "1_000", "-0"]
    + ["true", "NO", "2026-12-23", " 1", "1,5", "nan", "٣", "0x1F", "1234567.1234567890"],
)
def test_csv_doubtful_text_is_never_typed(text):
    options = ReadOptions(detect_types=True, delimiter=";")
    assert value(f"a;b\n{text};x", "csv", options) == [{"a": text, "b": "x"}]


def test_csv_types_are_decided_by_column():
    data = "cep,n\n01310100,1\n13101000,2"
    assert [row["cep"] for row in value(data, "csv", TYPES)] == ["01310100", "13101000"]


def test_csv_limits_and_big_field():
    big = "x" * 200_000
    before = csv.field_size_limit()
    assert value(f"a,b\n{big},1", "csv") == [{"a": big, "b": "1"}]
    assert "200.000 valores" in fails_at("a,b\n" + "1,2\n" * MAX_NODES, "csv", 66668, 1)
    assert csv.field_size_limit() == before
