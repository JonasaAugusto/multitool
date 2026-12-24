import pytest

from ..pages import Document, PageText
from ..proof import check_citation, check_point, ranges, reading_warnings
from .test_blocks import make_document

DOCUMENT = make_document(
    "O contrato começa em 10/01/2026 e vale por doze meses.",
    "A multa por atraso é de R$ 500,00 por dia corrido.",
    "O foro da comarca de Exemplo resolve as disputas.\nTexto repetido em duas páginas aqui.",
    "Texto repetido em duas páginas aqui.",
)
ALL = frozenset((1, 2, 3, 4))


def cite(page, quote, sent=ALL, document=DOCUMENT):
    return check_citation({"pagina": page, "trecho": quote}, document, sent)


def point(text, *citations, document=DOCUMENT, sent=ALL):
    raw = [{"pagina": page, "trecho": quote} for page, quote in citations]
    return check_point({"texto": text, "citacoes": raw}, document, sent)


def test_true_quote_is_proven_as_written_in_the_document():
    found = cite(2, "a MULTA por  atraso é de R$ 500,00")
    assert found.ok and found.page == 2 and found.note == "" and found.place == "página 2"
    assert found.quote == "A multa por atraso é de R$ 500,00"
    assert cite("2", "A multa por atraso é de").ok


def test_wrong_page_is_corrected_only_when_there_is_one_candidate():
    found = cite(1, "A multa por atraso é de R$ 500,00")
    assert found.ok and found.page == 2 and "página 1" in found.note and "página 2" in found.note
    lost = cite(1, "Texto repetido em duas páginas")
    assert not lost.ok and "páginas 3 a 4" in lost.note
    assert cite(None, "A multa por atraso é de R$ 500,00").page == 2


@pytest.mark.parametrize(
    "page,quote,note",
    [
        (2, "A multa por atraso é de R$ 900,00", "não encontrado"),
        (77, "Multa de R$ 5.000 na página 77", "página 77 não foi enviada"),
        (2, "A multa", "curto demais"),
        (2, "", "sem trecho"),
        (True, "Trecho que não existe em lugar nenhum", "não encontrado"),
        ({"a": 1}, None, "sem trecho"),
    ],
)
def test_unproven_quotes(page, quote, note):
    found = cite(page, quote)
    assert not found.ok and note in found.note


def test_page_that_was_not_sent_is_refused():
    found = cite(2, "A multa por atraso é de R$ 500,00", sent=frozenset((1, 3)))
    assert not found.ok and "página 2 não foi enviada" in found.note


def test_point_without_proof_is_marked():
    good = point("A multa é de R$ 500,00.", (2, "multa por atraso é de R$ 500,00"))
    assert good.proven and good.warnings == ()
    bad = point("Multa de R$ 5.000 na página 77.", (77, "Multa de R$ 5.000 por atraso"))
    assert not bad.proven and "sem trecho que comprove" in bad.warnings
    assert any("5.000" in note for note in bad.warnings)
    assert not point("Sem citação.").proven


def test_number_outside_the_quote_is_pointed_out():
    found = point("A multa é de R$ 800,00.", (2, "multa por atraso é de R$ 500,00"))
    assert found.proven and found.warnings == ("número que não está no trecho: 800,00",)


def test_recognized_page_says_the_text_may_be_wrong():
    page = PageText(1, "Prazo de entrega de trinta dias úteis.", "ocr", True)
    document = Document(
        "a.pdf", (page, PageText(2, "", "vazia"), PageText(3, "", "vazia", True)), True
    )
    assert "pode ter erro" in cite(1, "Prazo de entrega de trinta dias", {1}, document).note
    notes = " ".join(reading_warnings(document))
    assert "imagem, que pode ter erro: página 1." in notes and "Sem texto: página 2." in notes


def test_text_without_pages_cites_the_part():
    document = make_document("Um texto qualquer aqui.", "Outro texto bem diferente.", paged=False)
    found = cite(2, "Outro texto bem diferente", {1, 2}, document)
    assert found.ok and found.place == "parte 2" and "página" not in found.note


@pytest.mark.parametrize("item", [None, "texto", {}, {"texto": ["a"]}, {"texto": " "}])
def test_unreadable_points(item):
    assert check_point(item, DOCUMENT, ALL) is None


def test_ranges():
    assert ranges([3, 1, 2, 7, 1500]) == "1 a 3, 7, 1.500"
