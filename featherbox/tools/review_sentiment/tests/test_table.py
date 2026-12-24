import csv
import io
import tracemalloc

import pytest

from .. import logic, table

EXCEL = "id;comentario;nota\r\n1;Entrega rápida, ótima;5\r\n2;Não gostei;1\r\n"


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
