import csv

import pytest

from ..model import MAX_DEPTH, MAX_NODES, DataError, Number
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


# XML


def xml_notices(data, options=None):
    result = notices(data, "xml", options)
    result.pop("elemento-unico", None)
    return result


def test_xml_structure():
    data = """<?xml version="1.0"?>
<loja nome="A &amp; B">
  <item id="1">um</item>
  <item>0123</item>
  <vazio/>
  <fim>  x  </fim>
  <bloco><![CDATA[a < b]]></bloco>
</loja>"""
    assert value(data, "xml") == {
        "loja": {
            "@nome": "A & B",
            "item": [{"@id": "1", "#text": "um"}, "0123"],
            "vazio": "",
            "fim": "  x  ",
            "bloco": "a < b",
        }
    }
    assert notices(data, "xml") == {"elemento-unico": (False, 1, "")}
    assert notices("<a>x</a>", "xml") == notices("<a><b/><b/></a>", "xml") == {}


@pytest.mark.parametrize(
    "doctype",
    [
        "<!DOCTYPE a>",
        '<!DOCTYPE a [<!ENTITY x "y">]>',
        '<!DOCTYPE a [<!ENTITY x SYSTEM "{path}">]>',
        '<!DOCTYPE a SYSTEM "{path}">',
        '<!DOCTYPE a PUBLIC "x" "http://127.0.0.1:9/x.dtd">',
        '<!DOCTYPE a [<!ENTITY % x SYSTEM "{path}"> %x;]>',
    ],
)
def test_xml_doctype_is_refused_and_nothing_is_opened(doctype, tmp_path, monkeypatch):
    secret = tmp_path / "segredo.txt"
    secret.write_text("SEGREDO", encoding="utf-8")
    data = doctype.replace("{path}", secret.as_uri()) + "<a>&x;</a>"
    value("<a/>", "xml")  # carrega o expat antes de proibir a abertura de arquivos

    def forbidden(*_args, **_kwargs):
        raise AssertionError("tentou abrir algo")

    monkeypatch.setattr("builtins.open", forbidden)
    monkeypatch.setattr("socket.socket.connect", forbidden)
    for source in (data, data.encode(), data.encode("utf-16")):
        with pytest.raises(DataError, match="DOCTYPE") as caught:
            read(source, "xml")
        assert caught.value.line == 1
        assert "SEGREDO" not in str(caught.value)


def test_xml_entity_bomb_is_refused():
    lines = ['<!ENTITY a0 "' + "x" * 1000 + '">']
    lines += [f'<!ENTITY a{i} "{f"&a{i - 1};" * 10}">' for i in range(1, 10)]
    fails_at(f"<!DOCTYPE a [{''.join(lines)}]><a>&a9;</a>", "xml", 1, 13)


def test_xml_what_is_lost_is_warned():
    data = "<?pi x?><a><!-- c --><b>1</b> solto <c/><b>2</b><?pi y?></a>"
    assert value(data, "xml") == {"a": {"b": ["1", "2"], "c": "", "#text": " solto "}}
    assert xml_notices(data) == {
        "instrucao-xml": (True, 2, "a"),
        "comentario": (True, 1, ""),
        "texto-misturado": (True, 1, "a"),
        "ordem-xml": (True, 1, "a.b"),
    }


def test_xml_space_preserve_keeps_the_indentation():
    data = '<a xml:space="preserve"> <b> </b></a>'
    assert value(data, "xml") == {"a": {"@xml:space": "preserve", "b": " ", "#text": " "}}
    assert value("<a> <b> </b></a>", "xml") == {"a": {"b": " "}}
    assert value("<a><b/>\u00a0</a>", "xml") == {"a": {"b": "", "#text": "\u00a0"}}


def test_xml_namespace_stays_in_the_name():
    data = '<n:a xmlns:n="urn:x"><b/></n:a>'
    assert value(data, "xml") == {"n:a": {"@xmlns:n": "urn:x", "b": ""}}
    assert xml_notices(data) == {"namespace": (False, 1, "n:a")}


def test_xml_types_only_when_asked():
    data = '<a n="10"><b>1.5</b><c>0123</c><d>12345678909</d></a>'
    assert value(data, "xml")["a"]["@n"] == "10"
    assert value(data, "xml", TYPES) == {
        "a": {"@n": Number("10", True), "b": Number("1.5", False), "c": "0123", "d": "12345678909"}
    }
    assert xml_notices(data, TYPES)["tipo-detectado"] == (False, 2, "a.@n, a.b")


def test_xml_encodings():
    text = '<?xml version="1.0" encoding="{}"?><a>ação</a>'
    for name in ("utf-8", "iso-8859-1", "windows-1252", "utf-16"):
        assert value(text.format(name).encode(name), "xml") == {"a": "ação"}
    assert value(text.format("iso-8859-1"), "xml") == {"a": "ação"}
    for name in ("inventada", "shift_jis", "utf-7", "rot13", "zlib_codec"):
        with pytest.raises(DataError, match="(?i)codificação") as caught:
            read(text.format(name).encode(), "xml")
        assert caught.value.line == 1
    fails_at("<a>\nação</a>".encode("latin-1"), "xml", 2, 2)


@pytest.mark.parametrize(
    ("data", "line", "column", "message"),
    [
        ("<a>\n<b></a>", 2, 6, "fechamento"),
        ('<a x="1" x="2"/>', 1, 10, "Atributo repetido"),
        ("<a>&nada;</a>", 1, 4, "Entidade"),
        ("<a>1 & 2</a>", 1, 7, "&amp;"),
        ("<a/><b/>", 1, 5, "depois do elemento raiz"),
        ("<a>\x01</a>", 1, 4, "não aceita"),
        ("", 1, 1, "nenhum elemento"),
        ("<a>", 1, 4, ""),
    ],
)
def test_xml_errors_have_line_and_column(data, line, column, message):
    assert message in fails_at(data, "xml", line, column)


def test_xml_limits():
    deep = "<a>" * MAX_DEPTH + "</a>" * MAX_DEPTH
    assert value(deep, "xml")
    assert "níveis" in fails_at(f"<a>{deep}</a>", "xml", 1, 3 * MAX_DEPTH + 1)
    assert "200.000 valores" in fails_at("<a>" + "<b/>" * MAX_NODES, "xml", 1, 4 * MAX_NODES)
