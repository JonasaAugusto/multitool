"""Prova de cada item, sem IA e só com falas inventadas."""

import pytest

from .. import transcript, verify
from ..transcript import NO_SPEAKER


def source(*rows, confirmed=None):
    read = transcript.parse("\n".join(rows), "a.txt")
    if confirmed is not None:
        read = transcript.with_speakers(read, confirmed)
    return verify.Source(read)


def check(src, **raw):
    data = {"tipo": "tarefa", "texto": "Mandar o contrato", "fala": 1} | raw
    item = verify.check_item(data, src, 1, len(src.transcript.lines))
    if item.proven:  # a verificação do plano: recorte na posição igual ao trecho
        assert src.full_text[item.proof.start : item.proof.end] == item.proof.quote
    return item


TALK = (
    "[00:00:05] Bom dia a todos, vamos começar.",
    "[00:12:05] Ficou combinado, o João manda o contrato até sexta.",
    "[00:13:00] Certo, seguimos para o próximo assunto.",
    "[00:14:00] O orçamento aprovado é de 1.500 reais.",
)
QUOTE = "o João manda o contrato até sexta"


def test_quote_in_the_cited_line():
    item = check(source(*TALK), trecho=QUOTE, fala=2, responsavel="João", prazo="sexta")
    assert item.proven and item.proof.when == "00:12:05" and item.proof.line == 2
    assert (item.owner, item.due, item.warnings) == ("João", "sexta", ())


@pytest.mark.parametrize("line", [1, 3, 4, 0, None, "x", 99, True])
def test_wrong_line_is_corrected_with_a_warning(line):
    item = check(source(*TALK), trecho=QUOTE, fala=line)
    assert item.proven and item.proof.when == "00:12:05"
    assert any("fala 2" in note for note in item.warnings)


@pytest.mark.parametrize("line", [2, "2", "#2", " 2 "])
def test_line_number_may_come_as_text(line):
    assert check(source(*TALK), trecho=QUOTE, fala=line).warnings == ()


@pytest.mark.parametrize("quote", ["o João manda o relatório até sexta", "", "sexta", None, 3])
def test_invented_or_useless_quote(quote):
    item = check(source(*TALK), trecho=quote, fala=2, responsavel="João", prazo="sexta")
    assert not item.proven and item.proof.when == "não conferido"
    assert item.owner == NO_SPEAKER and item.due == ""
    assert "“João”" in " ".join(item.warnings) and "“sexta”" in " ".join(item.warnings)


def test_quote_outside_the_part_is_not_proof():
    raw = {"tipo": "tarefa", "texto": "x", "trecho": QUOTE, "fala": 2}
    assert not verify.check_item(raw, source(*TALK), 3, 4).proven


def test_ambiguous_quote_needs_the_right_line():
    rows = [
        "Vamos fechar esse ponto hoje.",
        "a b c",
        "d e f",
        "g h i",
        "Vamos fechar esse ponto hoje.",
    ]
    src = source(*rows)
    assert check(src, trecho="Vamos fechar esse ponto", fala=5).proof.line == 5
    lost = check(src, trecho="Vamos fechar esse ponto", fala=3)
    assert not lost.proven and "mais de um ponto" in lost.warnings[0]


def test_second_occurrence_inside_the_cited_line():
    src = source("Fechado, vamos com a Acme.", "Então, resumindo o dia: vamos com a Acme.")
    assert check(src, trecho="vamos com a Acme", fala=2).proof.line == 2


def test_quote_across_short_lines():
    src = source("[00:00:10] Fechamos com a Acme?", "[00:00:12] Fechado.", "[00:00:20] Outro.")
    item = check(src, trecho="Fechamos com a Acme? Fechado.", fala=1)
    assert item.proven and (item.proof.line, item.proof.last_line) == (1, 2)
    assert "junta as falas 1 a 2" in item.warnings[0]


def test_numbering_repeated_by_the_ai_is_ignored():
    src = source("[00:00:10 | Ana] Fechamos com a Acme?", "[00:00:12 | Bia] Fechado.")
    echoed = "#1 [00:00:10] Ana | Fechamos com a Acme? #2 [00:00:12] Fechado."
    assert check(src, trecho=echoed).proof.last_line == 2


# -- responsável -----------------------------------------------------------------
def test_name_must_be_in_the_cited_lines():
    src = source("[00:01:00] Alguém manda o contrato até sexta.", "[00:02:00] O João chegou.")
    item = check(src, trecho="manda o contrato até sexta", responsavel="João")
    assert item.owner == NO_SPEAKER and "“João”" in item.warnings[0]


@pytest.mark.parametrize("name", ["Jo", "João", "Ana", "João Silva", "ela", "a", "?"])
def test_part_of_a_name_or_pronoun_is_not_proof(name):
    src = source("A Joana disse que ela manda o contrato amanhã cedo.")
    assert check(src, trecho=src.full_text, responsavel=name).owner == NO_SPEAKER


@pytest.mark.parametrize("name", ["joao", "JOÃO", "Joa\u0303o"])
def test_accent_and_case_do_not_matter(name):
    assert check(source(*TALK), trecho=QUOTE, fala=2, responsavel=name).owner == "João"


def test_name_in_the_line_but_outside_the_quote_is_warned():
    item = check(source(*TALK), trecho="manda o contrato até sexta", fala=2, responsavel="João")
    assert item.owner == "João" and "fora do trecho" in item.warnings[0]


@pytest.mark.parametrize("claim", ["Ana", "eu", "Ana Souza"])
def test_first_person_with_a_marked_speaker(claim):
    src = source("[00:01:00 | Ana Souza] Pode deixar, eu faço isso amanhã.", "[00:02:00 | Bia] Ok.")
    assert check(src, trecho="eu faço isso amanhã", responsavel=claim).owner == "Ana Souza"
    assert check(src, trecho="eu faço isso amanhã", responsavel="Bia").owner == NO_SPEAKER


def test_first_person_without_confirmation():
    rows = ["Ana: eu faço isso amanhã cedo.", "Bia: ótimo.", "Ana: certo.", "Bia: sim."]
    for quote in ("eu faço isso amanhã cedo", "Ana: eu faço isso amanhã cedo"):
        for claim in ("Ana", "eu"):
            item = check(source(*rows), trecho=quote, responsavel=claim)
            assert item.owner == NO_SPEAKER and f"“{claim}”" in " ".join(item.warnings)
            assert (
                check(source(*rows, confirmed=True), trecho=quote[-24:], responsavel=claim).owner
                == "Ana"
            )


def test_speaker_who_did_not_take_it_is_not_the_owner():
    src = source("[00:01:00 | Ana] Alguém precisa mandar o contrato.", "[00:02:00 | Bia] Ok.")
    assert (
        check(src, trecho="Alguém precisa mandar o contrato", responsavel="Ana").owner == NO_SPEAKER
    )
    src = source("[00:01:00 | Ana] Eu acho que alguém precisa mandar.", "[00:02:00 | Bia] Ok.")
    assert check(src, trecho=src.transcript.lines[0].text, responsavel="Ana").owner == NO_SPEAKER


def test_two_people():
    src = source("O João e a Marta mandam o contrato amanhã.")
    item = check(src, trecho=src.full_text, responsavel="João, Marta e Pedro")
    assert item.owner == "João, Marta" and "“Pedro”" in item.warnings[0]


# -- prazo -------------------------------------------------------------------------
@pytest.mark.parametrize("due", ["20/12/2026", "sexta que vem", "25", "segunda", "sexta-feira"])
def test_due_that_was_not_said(due):
    item = check(source(*TALK), trecho=QUOTE, fala=2, prazo=due)
    assert item.due == "" and f"“{due}”" in " ".join(item.warnings)


def test_due_is_kept_as_spoken():
    src = source("O João entrega até Sexta-Feira, dia 10/12, sem falta.")
    assert check(src, trecho=src.full_text, prazo="sexta feira").due == "Sexta-Feira"
    assert check(src, trecho=src.full_text, prazo="dia 10/12").due == "dia 10/12"
    assert check(src, trecho=src.full_text, prazo="dia 10").due == ""


@pytest.mark.parametrize("value", ["não informado", "Não identificado", "-", "", None, "N/A"])
def test_empty_owner_and_due_are_not_suggestions(value):
    item = check(source(*TALK), trecho=QUOTE, fala=2, responsavel=value, prazo=value)
    assert (item.owner, item.due, item.warnings) == (NO_SPEAKER, "", ())


# -- sentido -----------------------------------------------------------------------
def test_number_that_is_not_in_the_quote():
    quote = "O orçamento aprovado é de 1.500 reais"
    assert (
        check(source(*TALK), texto="Orçamento de 1500 reais", trecho=quote, fala=4).warnings == ()
    )
    item = check(source(*TALK), texto="Orçamento de 15.000 reais", trecho=quote, fala=4)
    assert "número que não está no trecho: 15.000" in item.warnings


@pytest.mark.parametrize(
    "row",
    [
        "Talvez a gente contrate a Acme em breve.",
        "A gente não contrata a Acme em breve.",
        "Vamos pensar em contratar a Acme em breve.",
        "Será que a gente contrata a Acme em breve",
        "A gente contrata a Acme em breve?",
    ],
)
def test_doubt_or_denial(row):
    assert verify.DOUBT in check(source(row), texto="Contratar", trecho=row).warnings


def test_doubt_left_out_of_the_quote():
    src = source("Eu não sei se vamos contratar a Acme.", "Seguimos então.")
    assert verify.DOUBT in check(src, texto="Contratar", trecho="vamos contratar a Acme").warnings
    src = source("Vamos contratar a Acme agora?", "Seguimos então.")
    assert verify.DOUBT in check(src, texto="Contratar", trecho="Vamos contratar a Acme").warnings
    src = source("Isso não. Vamos contratar a Acme agora.", "Não sei.")
    assert check(src, texto="Contratar", trecho="Vamos contratar a Acme agora.").warnings == ()


def test_name_or_date_only_in_the_text():
    item = check(source(*TALK), texto="A Marta manda na quinta", trecho=QUOTE, fala=2)
    assert "nome ou data que não está no trecho: Marta, quinta" in item.warnings


def test_unknown_kind_and_junk():
    src = source(*TALK)
    item = check(src, tipo="ordem", trecho=QUOTE, fala=2)
    assert item.kind == "pendencia" and "não disse se é" in item.warnings[0]
    assert check(src, tipo="Decisão", trecho=QUOTE, fala=2).kind == "decisao"
    for junk in (None, 3, "x", [], {}, {"texto": " ", "trecho": None}):
        assert verify.check_item(junk, src, 1, 4) is None
