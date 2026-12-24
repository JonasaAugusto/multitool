import asyncio
import json
from decimal import Decimal

import pytest

from .. import logic
from .test_logic import FINAL, FIRST, NEXT, Script

ANSWER = "Reduzi o tempo de atendimento em 30% no suporte. Não foi fácil no começo."
QUOTE = "Reduzi o tempo de atendimento em 30%"


def note(name, value=7, quote=QUOTE, reason="Vai direto."):
    return {"criterio": name, "nota": value, "motivo": reason, "trecho": quote}


def notes(**changed):
    return [note(name, **changed.get(name, {})) for name, _ in logic.CRITERIA]


def parse(data, answers=(ANSWER,)):
    scores, warnings = logic.parse_scores(data, answers)
    assert [score.criterion for score in scores] == [name for name, _ in logic.CRITERIA]
    return {score.criterion: score for score in scores}, warnings


def test_good_scores():
    scores, warnings = parse(notes(clareza={"value": 0}, exemplos={"value": 10}))
    assert not warnings and all(score.quote_ok for score in scores.values())
    assert scores["clareza"] == logic.Score("clareza", 0, "Vai direto.", QUOTE, True)
    assert scores["exemplos"].value == 10


@pytest.mark.parametrize(
    "value", [11, -1, 10.5, -0.5, "dez", "8", True, None, [], {}, 10**400, float("nan"), 1e999]
)
def test_value_outside_the_scale_is_refused(value):
    scores, warnings = parse(notes(clareza={"value": value}))
    assert scores["clareza"].value is None and scores["conteudo"].value == 7
    assert len(warnings) == 1 and warnings[0].startswith("Clareza: sem nota.")


def test_fraction_is_not_rounded_in_silence():
    scores, warnings = parse(notes(clareza={"value": 7.5}, exemplos={"value": 7.0}))
    assert scores["clareza"].value is None and scores["exemplos"].value == 7
    assert len(warnings) == 1 and "7.5" in warnings[0] and "não arredondamos" in warnings[0]


def test_missing_repeated_and_invented_criteria():
    data = [note("Clareza"), note("CONTEÚDO"), note("clareza", 10), note("simpatia", 10), "x"]
    scores, warnings = parse(data)
    assert scores["clareza"].value == 7 and scores["conteudo"].value == 7
    assert scores["exemplos"].value is None and scores["objetividade"].value is None
    text = "\n".join(warnings)
    assert "Clareza: a IA repetiu" in text and "não é um dos critérios" in text
    assert "Exemplos: sem nota. A IA não avaliou" in text and "Objetividade: sem nota" in text


@pytest.mark.parametrize("data", [None, [], {}, "10", [None]])
def test_no_scores_at_all(data):
    scores, warnings = parse(data)
    assert {score.value for score in scores.values()} == {None}
    assert "A IA não deu nenhuma nota." in warnings
    assert "Média: sem nota (0 de 4 critérios)" in logic.render_scores(tuple(scores.values()))


def test_average():
    def scores(*values):
        return [logic.Score("clareza", value, "", "", True) for value in values]

    assert logic.average(scores(7, 8, None, 6)) == Decimal("7.0")
    assert "Média: 7,0 (3 de 4 critérios)" in logic.render_scores(scores(7, 8, None, 6))
    assert str(logic.average(scores(7, 7, 8, 7))) == "7.3"  # 7,25 sobe
    assert logic.average(scores(None)) is None and logic.average([]) is None


def test_score_without_checked_quote_stays_out_of_the_average():
    changed = {"clareza": {"value": 10, "quote": "Ganhei um prêmio nacional"}}
    scores = tuple(parse(notes(**changed))[0].values())
    assert scores[0].value == 10 and scores[0].unverified  # aparece, mas não conta
    text = logic.render_scores(scores)
    assert logic.average(scores) == Decimal("7.0")
    assert "Clareza: 10 de 10 (não conferida)" in text
    assert "Média: 7,0 (3 de 4 critérios). Fora da média: 1 nota não conferida." in text

    changed["exemplos"] = {"quote": ""}
    changed["conteudo"] = {"value": None, "quote": ""}  # sem nota não é nota que ficou fora
    scores = tuple(parse(notes(**changed))[0].values())
    assert "Média: 7,0 (1 de 4 critérios). Fora da média: 2 notas não conferidas." in (
        logic.render_average(scores)
    )
    scores = tuple(parse(notes(), ["Nunca disse nada disso."])[0].values())
    assert logic.average(scores) is None
    assert logic.render_average(scores) == (
        "Média: sem nota (0 de 4 critérios). Fora da média: 4 notas não conferidas."
    )


@pytest.mark.parametrize(
    "quote", ["Eu aumentei as vendas em 50%", "foi fácil no começo", "Reduzi o tempo em 30% no"]
)
def test_quote_that_was_not_said(quote):
    scores, warnings = parse(notes(clareza={"quote": quote}))
    assert not scores["clareza"].quote_ok and scores["clareza"].value == 7
    assert len(warnings) == 1 and "Clareza: a IA citou algo que você não disse" in warnings[0]
    assert f"Trecho não conferido: “{quote}”" in logic.render_scores(tuple(scores.values()))


def test_missing_and_short_quotes():
    scores, warnings = parse(notes(clareza={"quote": ""}, exemplos={"quote": "em 30%"}))
    assert not scores["clareza"].quote_ok and not scores["exemplos"].quote_ok
    assert warnings == ("Exemplos: o trecho citado é curto demais para ser conferido.",)
    assert "Trecho: não conferido, a IA não citou" in logic.render_scores(tuple(scores.values()))
    scores, warnings = parse(notes(clareza={"quote": "Sim."}), [ANSWER, "Sim."])
    assert scores["clareza"].quote_ok and not warnings


def test_quote_does_not_join_two_answers():
    data = notes(clareza={"quote": "trabalho em equipe todo dia"})
    assert not parse(data, ["Gosto de trabalho em equipe", "todo dia"])[0]["clareza"].quote_ok


def test_interview_checks_each_answer_and_the_whole():
    said = "Organizei a mudança do servidor em um fim de semana."
    turns = {**NEXT, "notas": notes()}
    client = Script(FIRST, turns, turns, {**FINAL, "notas": notes()})
    interview = logic.Interview("Vaga")

    async def talk():
        first = await interview.start(client, None)
        one = await interview.answer(client, None, ANSWER)
        two = await interview.answer(client, None, said)
        return first, one, two, await interview.finish(client, None)

    first, one, two, summary = asyncio.run(talk())
    assert first.scores == () == first.warnings
    assert one.scores[0].quote_ok and not one.warnings
    assert not two.scores[0].quote_ok and "não disse" in two.warnings[0]  # é da resposta anterior
    assert summary.scores[0].quote_ok and not summary.warnings
    text = logic.render_summary(summary)
    assert text.index("Média: 7,0 (4 de 4 critérios)") < text.index(logic.OPINION)
    assert "opinião da IA" in logic.OPINION and "não preveem contratação" in logic.OPINION


def test_quote_with_masked_data_is_checked_against_the_original():
    class Quoting(Script):
        async def chat(self, messages, **options):
            line = messages[-1]["content"].splitlines()[1]
            self.replies[0] = {**self.replies[0], "notas": [note("clareza", quote=line)]}
            return await super().chat(messages, **options)

    client = Quoting(FIRST, NEXT)
    interview = logic.Interview("Vaga")
    asyncio.run(interview.start(client, None))
    answer = "Escreva para ana@exemplo.com.br hoje"
    turn = asyncio.run(interview.answer(client, None, answer))
    assert turn.scores[0].quote == answer and turn.scores[0].quote_ok
    assert "ana@" not in json.dumps(client.calls[-1][0])
