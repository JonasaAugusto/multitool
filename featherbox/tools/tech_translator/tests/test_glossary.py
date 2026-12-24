import time

import pytest

from featherbox_kit.data import MemoryData

from .. import glossary
from ..glossary import Term

FILA = Term("fila", "queue")


def test_parse_and_back():
    text = "# meus termos\nfila = queue\n\n pedido  de compra=purchase order \nfila = queue\n"
    terms = glossary.parse_lines(text)
    assert terms == (FILA, Term("pedido de compra", "purchase order"))
    assert glossary.parse_lines(glossary.to_lines(terms)) == terms


@pytest.mark.parametrize("line", ["fila", "= queue", "fila =", "x" * 81 + " = y"])
def test_bad_line_is_refused_with_its_number(line):
    with pytest.raises(glossary.GlossaryError, match="Linha 2"):
        glossary.parse_lines(f"a = b\n{line}")


def test_too_many_terms():
    text = "\n".join(f"termo{i} = term{i}" for i in range(501))
    with pytest.raises(glossary.GlossaryError, match="501"):
        glossary.parse_lines(text)


def test_store_load_and_delete():
    data = MemoryData()
    assert glossary.load(data) == () and glossary.unread(data, ()) == 0
    glossary.store(data, [FILA])
    assert data.get(glossary.KEY) == [{"pt": "fila", "en": "queue"}]
    assert glossary.load(data) == (FILA,) and glossary.unread(data, (FILA,)) == 0
    glossary.store(data, [])
    assert data.get(glossary.KEY) is None


@pytest.mark.parametrize(
    "saved", ["texto", 3, {"pt": "a"}, [1, None, {"pt": "a"}, {"pt": 1, "en": 2}]]
)
def test_strange_saved_value(saved):
    data = MemoryData()
    data.set(glossary.KEY, saved)
    assert glossary.load(data) == () and glossary.unread(data, ()) >= 1


def test_five_thousand_saved_items():
    data = MemoryData()
    data.set(glossary.KEY, [{"pt": f"t{i}", "en": f"e{i}"} for i in range(5000)] + [None])
    terms = glossary.load(data)
    assert len(terms) == 500 and glossary.unread(data, terms) == 4501


@pytest.mark.parametrize(
    "source,target,direction,wrong",
    [
        ("As filas cheias", "The full lines", "pt-en", True),
        ("As filas cheias", "The full queues", "pt-en", False),
        ("A Fila", "The queue", "pt-en", False),
        ("O filamento", "The filament", "pt-en", False),
        ("Nada aqui", "The line", "pt-en", False),
        ("fila e fila", "queue and line", "pt-en", True),
        ("The queues", "As linhas", "en-pt", True),
        ("The queues", "As filas", "en-pt", False),
    ],
)
def test_misses(source, target, direction, wrong):
    assert glossary.misses([FILA], source, target, direction) == ((FILA,) if wrong else ())


@pytest.mark.parametrize(
    "term,source,target",
    [
        (Term("transação", "transaction"), "as transações", "the transactions"),
        (Term("canal", "channel"), "os canais", "the channels"),
        (Term("imagem", "image"), "as imagens", "the images"),
        (Term("consulta", "query"), "as consultas", "the queries"),
        (Term("pedido de compra", "purchase order"), "pedidos de\ncompra", "purchase orders"),
        (Term("C++", "C++"), "em C++ puro", "in pure C++"),
    ],
)
def test_plurals(term, source, target):
    assert glossary.present([term], source, "pt-en") == (term,)
    assert glossary.misses([term], source, target, "pt-en") == ()
    assert glossary.misses([term], source, "nothing", "pt-en") == (term,)


def test_longer_term_wins_and_alternatives():
    wait = Term("fila de espera", "waitlist")
    assert glossary.misses([FILA, wait], "a fila de espera", "the waitlist", "pt-en") == ()
    other = Term("fila", "line")
    assert glossary.misses([FILA, other], "fila e fila", "queue and line", "pt-en") == ()
    both = [Term("apagar", "delete"), Term("excluir", "delete")]
    assert glossary.misses(both, "apagar e excluir", "delete and delete", "pt-en") == ()
    assert glossary.misses(both, "apagar e excluir", "delete", "pt-en") == tuple(both[::-1])


def test_big_glossary_is_fast():
    terms = [Term(f"termo {i}", f"term {i}") for i in range(500)]
    text = "termo 7 e uma frase qualquer. " * 300
    started = time.perf_counter()
    for _ in range(25):
        glossary.present(terms, text, "pt-en")
        glossary.misses(terms, text, text, "pt-en")
    assert time.perf_counter() - started < 10
