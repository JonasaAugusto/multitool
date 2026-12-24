import csv
import io
import tracemalloc

import pytest

from .. import logic, table

EXCEL = "id;comentario;nota\r\n1;Entrega rápida, ótima;5\r\n2;Não gostei;1\r\n"


def cells(data):
    return [tuple(row) for row in csv.reader(io.StringIO(data.decode("utf-8-sig")), delimiter=";")]


def report_for(selection, labels=None, **options):
    labels = labels or ("neutro",) * len(selection.reviews)
    return logic.Report(selection.reviews, tuple(labels), **options)


# -- leitura -------------------------------------------------------------------
@pytest.mark.parametrize("encoding", ["cp1252", "utf-8", "utf-8-sig"])
def test_reads_what_excel_writes(encoding):
    found = table.read(EXCEL.encode(encoding))
    assert found.columns == ("id", "comentario", "nota")
    assert found.rows == (("1", "Entrega rápida, ótima", "5"), ("2", "Não gostei", "1"))
    assert found.suggested() == 1
    assert any("1252" in note for note in found.notes) is (encoding == "cp1252")


@pytest.mark.parametrize("delimiter", [";", ",", "\t"])
def test_quotes_line_breaks_and_delimiters_inside_a_field(delimiter):
    rows = [
        ("id", "texto"),
        ("1", 'Disse "não";\r\ne, pior,\tsumiu'),
        ("2", " espaço \n"),
        ("3", ""),
    ]
    buffer = io.StringIO(newline="")
    csv.writer(buffer, delimiter=delimiter).writerows(rows)
    found = table.read(buffer.getvalue().encode())
    assert [found.header, *found.rows] == rows


def test_the_delimiter_is_the_consistent_one_and_not_the_frequent_one():
    text = "id;texto\n" + "".join(f"{n};bom, barato, rápido, bonito\n" for n in range(5))
    assert table.read(text.encode()).columns == ("id", "texto")
    assert table.read(b"sep=,\r\na,b\r\n1;2,3\r\n").rows == (("1;2", "3"),)


def test_one_column_keeps_each_line_whole():
    found = table.read(b"comentario\nBom, gostei; muito\nRuim\n")
    assert found.rows == (("Bom, gostei; muito",), ("Ruim",))
    assert "Só uma coluna" in found.notes[0]


def test_without_a_header_the_first_line_is_a_comment():
    data = "Chegou tudo quebrado e ninguém respondeu\nBom\n".encode()
    assert "não parece um cabeçalho" in table.read(data).notes[-1]
    found = table.read(data, header=False)
    assert found.columns == ("Coluna 1",) and len(found.select(0).reviews) == 2


def test_uneven_lines_and_unnamed_columns_are_kept():
    found = table.read(b"id;;texto\n1;a;b;sobra\n2\n3;;c\n")
    assert found.columns == ("id", "Coluna 2", "texto", "Coluna 4")
    selected = found.select(2)
    assert selected.reviews == ("b", "c") and selected.lines == (0, 2) and selected.empty == 1


@pytest.mark.parametrize(
    "data,expected",
    [
        (b"", "vazio"),
        (b"\xef\xbb\xbf \r\n", "vazio"),
        (b"so uma linha", "cabeçalho"),
        (b"a;b\n;\n", "cabeçalho"),
        (b"PK\x03\x04resto", "planilha"),
        (b"\x89PNG\x00\x01", "binário"),
        ("a;b\n1;2".encode("utf-16"), "UTF-16"),
        (b"a;b\n1;\x81\x8d", "UTF-8 nem"),
        (b"a;b\n" + b"x" * 6_000_000, "5 MB"),
        (b'id;texto\n1;"abriu e nao fechou\n2;outro\n', "aspas"),
        (b'id;texto\n1;"a" b\n', "aspas"),
        (b"a;b\n" + b"\n" * 20_001, "20.000 linhas"),
        (b";" * 200 + b"\n1", "200 colunas"),
    ],
)
def test_bad_files_say_what_is_wrong(data, expected):
    with pytest.raises(table.TableError, match=expected):
        table.read(data)


def test_too_many_comments_are_refused_and_not_cut():
    data = "id;texto\n" + "".join(f"{n};nota {n}\n" for n in range(2_001))
    selected = table.read(data.encode()).select(1)
    assert len(selected.reviews) == 2_001
    with pytest.raises(logic.InputError, match=r"2\.001"):
        logic.prepare(selected.reviews)


def test_a_big_file_does_not_multiply_in_memory(tmp_path):
    path = tmp_path / "grande.csv"
    path.write_bytes(b"id;texto\n" + b"".join(b"%d;%s\n" % (n, b"x" * 230) for n in range(19_999)))
    huge = tmp_path / "enorme.csv"
    with huge.open("wb") as file:
        file.truncate(400_000_000)
    tracemalloc.start()
    try:
        assert len(table.load(path).rows) == 19_999
        with pytest.raises(table.TableError, match="5 MB"):
            table.load(huge)
        assert tracemalloc.get_traced_memory()[1] < 60_000_000
    finally:
        tracemalloc.stop()


# -- gravação ------------------------------------------------------------------
def test_export_keeps_order_columns_and_text():
    data = (
        'nota;texto;data\r\n5;"Bom;\r\n""ótimo""";01/02\r\n;;\r\n\r\n'
        "1; Ruim ;03/04;extra\r\n1;Bom\r\n"
    )
    source = table.read(data.encode()).select(1)
    labels = ("positivo", None, "neutro")
    themes = (logic.Theme("Preço", (1, 3)),)
    report = report_for(source, labels, positives=themes, negatives=(logic.Theme("Cor", (1,)),))
    assert cells(table.write(report, source)) == [
        ("nota", "texto", "data", "Coluna 4", "sentimento", "temas"),
        ("5", 'Bom;\r\n"ótimo"', "01/02", "", "positivo", "Preço | Cor"),
        ("", "", "", "", "sem classificação", ""),
        ("", "", "", "", "sem classificação", ""),
        ("1", " Ruim ", "03/04", "extra", "sem classificação", ""),
        ("1", "Bom", "", "", "neutro", "Preço"),
    ]


def test_every_line_keeps_its_own_label():
    lines = [f"{n};{'nota ' + str(n) if n % 7 else ''}" for n in range(1_500)]
    source = table.read(("id;texto\n" + "\n".join(lines)).encode()).select(1)
    labels = [logic.SENTIMENTS[int(text.split()[1]) % 3] for text in source.reviews]
    out = cells(table.write(report_for(source, labels), source))[1:]
    assert [row[0] for row in out] == [str(n) for n in range(1_500)]
    for number, row in enumerate(out):
        expected = logic.SENTIMENTS[number % 3] if number % 7 else "sem classificação"
        assert row[2] == expected


def test_export_opens_in_portuguese_excel_and_can_be_read_again():
    source = table.read(EXCEL.encode()).select(1)
    out = table.write(report_for(source), source)
    assert out.startswith(b"\xef\xbb\xbfid;comentario;nota;sentimento;temas\r\n")
    again = table.read(out)
    assert [row[:3] for row in again.rows] == list(source.table.rows)
    second = table.write(report_for(again.select(1)), again.select(1))
    assert table.read(second).columns[-2:] == ("sentimento 2", "temas 2")


@pytest.mark.parametrize(
    "cell", ["=1+1", "+cmd|'/c calc'!A1", "-2+3", "@SUM(A1)", "\t=1", " =1+1", "＝1+1", "=1;=2"]
)
def test_formula_gets_an_apostrophe_wherever_it_is(cell):
    buffer = io.StringIO(newline="")
    csv.writer(buffer, delimiter=";").writerows([(cell, "texto"), (cell, "bom"), ("a", cell)])
    source = table.read(buffer.getvalue().encode()).select(1)
    report = report_for(source, positives=(logic.Theme(cell, (1,)),))
    out = cells(table.write(report, source))
    safe = "'" + cell
    assert out[0][0] == safe and out[1] == (safe, "bom", "neutro", safe) and out[2][1] == safe


def test_signed_numbers_are_not_changed():
    source = table.read(b"valor;texto\n-5;bom\n+1.234,56;bom\n-3%;bom\n").select(1)
    assert [row[0] for row in cells(table.write(report_for(source), source))[1:]] == [
        "-5",
        "+1.234,56",
        "-3%",
    ]


def test_pasted_comments_become_a_table_too():
    report = logic.Report(("bom", "=1"), ("positivo", None))
    assert cells(table.write(report)) == [
        ("id", "comentario", "sentimento", "temas"),
        ("1", "bom", "positivo", ""),
        ("2", "'=1", "sem classificação", ""),
    ]


def test_a_report_from_another_file_is_refused():
    source = table.read(EXCEL.encode()).select(1)
    with pytest.raises(ValueError, match="não é deste arquivo"):
        table.write(logic.Report(("x",), (None,)), source)
