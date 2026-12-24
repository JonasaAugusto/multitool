import asyncio
import json
import random
import re
import time

import pytest

from featherbox_kit.ai import AIError, ChatResult, Usage

from .. import logic

REPLY = {
    "texto_corrigido": "# Título\n\nNós vamos à reunião.",
    "alteracoes": [
        {"original": "Nos", "correcao": "Nós", "motivo": "acento"},
        {"original": "igual", "correcao": "igual"},
        None,
    ],
    "observacoes": ["Confirme o horário."],
}
TEXT = "# Título\n\nNos vamos a reunião."


class ChatOnly:
    """IA de outro projeto: só tem o método chat do protocolo AIClient."""

    def __init__(self, content, usage=None):
        self.content, self.usage, self.calls = content, usage or Usage(), []

    async def chat(self, messages, *, model=None, json_mode=False, **_options):
        self.calls.append((messages, model, json_mode))
        return ChatResult(self.content, usage=self.usage)


@pytest.mark.parametrize("text,goal", [("  \n", ""), ("x" * 12_001, ""), ("x", "y" * 301)])
def test_prepare_rejects(text, goal):
    with pytest.raises(logic.InputError):
        logic.prepare(text, goal)


def test_goal_is_optional():
    without = logic.prepare("oi").messages[1]["content"]
    assert "<objetivo-" not in without
    with_goal = logic.prepare("oi", "README").messages[1]["content"]
    assert "README" in with_goal


def test_parse_strips_markers_and_noise():
    request = logic.prepare(TEXT)
    data = {**REPLY, "texto_corrigido": f"<texto-{request.nonce}>\nok\n</texto-{request.nonce}>"}
    result = logic.parse(data, request)
    assert result.full_text == "ok" and request.nonce not in result.text


@pytest.mark.parametrize("data", [None, {}, {"texto_corrigido": 1}, {"texto_corrigido": " "}])
def test_parse_rejects(data):
    with pytest.raises(logic.ResponseError):
        logic.parse(data, logic.prepare("x"))


def test_unchanged_text_message():
    result = logic.parse({"texto_corrigido": "certo"}, logic.prepare("certo"))
    assert logic.render_changes(result) == "Nenhuma correção necessária."


def test_correct_with_any_client():
    client = ChatOnly(json.dumps(REPLY), Usage(10, 5, 15))
    request = logic.prepare(TEXT, "README")
    result = asyncio.run(logic.correct(client, None, request))
    assert client.calls == [(request.messages, None, True)]
    assert result.text == REPLY["texto_corrigido"] and result.modified
    assert result.usage == Usage(10, 5, 15)


def test_correct_passes_the_model():
    client = ChatOnly(json.dumps(REPLY))
    asyncio.run(logic.correct(client, "outro-modelo", logic.prepare(TEXT)))
    assert client.calls[0][1] == "outro-modelo"


def test_reply_out_of_format():
    client = ChatOnly('{"outra": "coisa"}')
    with pytest.raises(logic.ResponseError, match="formato inesperado") as failure:
        asyncio.run(logic.correct(client, None, logic.prepare("x")))
    assert isinstance(failure.value, AIError)


def test_usage_is_optional():
    assert logic.Correction("x", "x", (), (), (), False).usage == Usage()


# Caso real em que o corretor perdia texto em silêncio (2026-12-23).
LOSSY = (
    "Nos vamos a reunião.\n\nO prazo é 10/01 e a multa é de R$ 5.000,00.\n\nNão envie o contrato."
)
LOSSY_REPLY = {
    "texto_corrigido": "Nós vamos à reunião.\n\nEnvie o contrato.",
    "alteracoes": [
        {"original": "Nos", "correcao": "Nós", "motivo": "acento"},
        {"original": "xyz", "correcao": "abc", "motivo": "inventada"},
    ],
}


def fix(original, returned, declared=()):
    data = {"texto_corrigido": returned, "alteracoes": list(declared)}
    return logic.parse(data, logic.prepare(original))


def pairs(result):
    return [(change.before, change.after) for change in result.changes]


def kinds(result):
    return {alert.kind for alert in result.alerts}


def test_changes_come_from_the_comparison():
    result = logic.parse(LOSSY_REPLY, logic.prepare(LOSSY))
    assert pairs(result) == [
        ("Nos", "Nós"),
        ("a", "à"),
        ("O prazo é 10/01 e a multa é de R$ 5.000,00.\n\nNão envie", "Envie"),
    ]
    invented = [alert.message for alert in result.alerts if alert.kind == "inventada"]
    assert len(invented) == 1 and "1 mudança" in invented[0]
    reasons = {change.before: change.reason for change in result.changes}
    assert reasons["Nos"] == "acento" and reasons["a"] == ""


def test_reason_follows_only_the_change_it_describes():
    declared = [
        {"original": "Nos vamos a", "correcao": "Nós vamos à", "motivo": "geral"},
        {"original": "a", "correcao": "à", "motivo": "crase"},
    ]
    result = fix("Nos vamos a casa dela", "Nós vamos à casa dela", declared)
    assert [change.reason for change in result.changes] == ["geral", "crase"]
    assert not result.alerts


def test_compose_none_all_and_invalid():
    result = logic.parse(LOSSY_REPLY, logic.prepare(LOSSY))
    everything = range(len(result.changes))
    assert logic.compose(LOSSY, result.changes, []) == LOSSY
    assert logic.compose(LOSSY, result.changes, everything) == result.full_text
    assert result.full_text == LOSSY_REPLY["texto_corrigido"]
    for wrong in ([-1], [len(everything)]):
        with pytest.raises(ValueError):
            logic.compose(LOSSY, result.changes, wrong)


def test_same_text_with_declared_changes():
    result = fix("certo", "certo", [{"original": "serto", "correcao": "certo"}])
    assert not result.modified and not result.changes and kinds(result) == {"inventada"}
    assert "Nenhuma correção necessária." in logic.render_changes(result)


def message(result, kind):
    (found,) = [alert.message for alert in result.alerts if alert.kind == kind]
    return found


def test_lossy_reply_keeps_the_text():
    result = logic.parse(LOSSY_REPLY, logic.prepare(LOSSY))
    assert result.text == LOSSY.replace("Nos", "Nós").replace("vamos a ", "vamos à ")
    assert kinds(result) == {"encolheu", "removido", "numero", "negacao", "inventada"}
    assert "de 88 para 39" in message(result, "encolheu")
    assert "O prazo é 10/01" in message(result, "removido")
    assert "10/01" in message(result, "numero") and "5.000,00" in message(result, "numero")
    assert "não" in message(result, "negacao")
    listed = logic.render_changes(result)
    assert listed.index("“Nos”") < listed.index("à espera da sua decisão") < listed.index("↵")


@pytest.mark.parametrize("size", range(1, len(LOSSY)))
def test_reply_cut_anywhere_never_loses_words(size):
    returned = LOSSY[:size]
    result = fix(LOSSY, returned)
    assert re.findall(r"\w+", result.text) == re.findall(r"\w+", LOSSY)
    if re.findall(r"\w+", returned) != re.findall(r"\w+", LOSSY):
        assert "removido" in kinds(result)


@pytest.mark.parametrize(
    "original,returned",
    [
        ("casa bonita bonita", "casa bonita"),
        ("tres coisas", "três coisas"),
        ("2 dia", "2 dias"),
        ("os menino foi embora", "os meninos foram embora"),
        ("nao quero", "não quero"),
        ("o joao saiu", "o João saiu"),
        ("gosto que voce venha", "gosto de que você venha"),
        ("fim .Outra coisa", "fim. Outra coisa"),
        ("Custa R$5,00 hoje", "Custa R$ 5,00 hoje"),
        ("Veja https://a.test/x agora", "Veja https://a.test/x, agora"),
        ("tem dois dia", "tem duas dias"),
        ("a  b", "a b"),
    ],
)
def test_real_corrections_enter_alone(original, returned):
    result = fix(original, returned)
    assert result.text == returned and not result.alerts
    assert not any(change.risk for change in result.changes)


@pytest.mark.parametrize(
    "original,returned,kind,risk",
    [
        ("Custa R$ 1.250,00 hoje", "Custa R$ 1.520,00 hoje", "numero", "número"),
        ("Dia 10/01 cedo", "Dia 10/02 cedo", "numero", "número"),
        ("Faltam três dias", "Faltam dois dias", "numero", "número"),
        ("Saldo de -5 reais", "Saldo de 5 reais", "numero", "número"),
        ("Artigo B12 vale", "Artigo C12 vale", "numero", "número"),
        ("De 10 a 20 vagas", "De 20 a 10 vagas", "numero", "número"),
        ("Veja https://a.test/x hoje", "Veja https://a.test/y hoje", "link", "link"),
        ("Veja [isto](https://a.test/x).", "Veja [isto](https://b.test/x).", "link", "link"),
        ("Mande a joao@a.test hoje", "Mande a joão@a.test hoje", "link", "link"),
        ("Abra relatorio.pdf hoje", "Abra relatório.pdf hoje", "link", "link"),
        ("Rode `rm -r` hoje", "Rode `rm -rf` hoje", "codigo", "código"),
        ("Rode:\n```\nnao = 1\n```", "Rode:\n```\nnão = 1\n```", "codigo", "código"),
        ("```\nif a:\n    b\n```", "```\nif a:\n  b\n```", "codigo", "código"),
        ("Não envie nada", "Envie nada", "negacao", "negação"),
        ("Envie o contrato", "Não envie o contrato", "negacao", "negação"),
        ("Feito com multa", "Feito sem multa", "negacao", "negação"),
        ("Fale com Ana Souza hoje", "Fale com Ana Sousa hoje", "nome", "nome"),
        ("Maria aprovou", "Mariana aprovou", "nome", "nome"),
        ("Fale com maria hoje", "Fale com Joana hoje", "nome", "nome"),
        ("um\n\ndois", "um dois", "quebra", "quebras"),
        ("um dois", "um\ndois", "quebra", "quebras"),
        ("Casa muito bonita", "Casa bonita", "removido", "apaga"),
        ("Obrigado.\nAté logo.", "Até logo.", "removido", "apaga"),
        ("Parabéns 👍 a todos", "Parabéns a todos", "removido", "apaga"),
        ("O contrato foi aprovado", "A banana estava madura", "trocado", "troca"),
        ("Vendi a casa", "Vendi a moto", "trocado", "troca"),
        ("O homem morde o cachorro", "O cachorro morde o homem", "ordem", "ordem"),
        ("Primeiro isto.\nDepois outro.", "Depois outro.\nPrimeiro isto.", "ordem", "ordem"),
        ("E é a lei.\nO rei vai e vem.", "O rei vai e vem.\nE é a lei.", "ordem", "ordem"),
    ],
)
def test_dangerous_change_waits(original, returned, kind, risk):
    result = fix(original, returned)
    assert result.text == original and result.full_text == returned
    assert kind in kinds(result)
    assert any(risk in change.risk for change in result.changes)
    assert "à espera da sua decisão" in logic.render_changes(result)


def test_added_text_waits():
    paragraph = "Este parágrafo foi inventado pela IA e não estava no texto original."
    result = fix("Um texto curto aqui.", f"Um texto curto aqui.\n\n{paragraph}")
    assert result.text == "Um texto curto aqui." and "cresceu" in kinds(result)
    assert fix("Aprovado o plano.", "Aprovado o plano com ressalvas.").text == "Aprovado o plano."
    assert fix("um\ndois", "um\nnovo\ndois").text == "um\ndois"


def test_rewritten_line_is_not_mixed():
    original = "O prazo é amanhã e vamos entregar tudo\nas casa verde"
    result = fix(original, "Entregaremos tudo até amanhã\nas casas verdes")
    assert result.text == "O prazo é amanhã e vamos entregar tudo\nas casas verdes"
    # Metade de "com migo" → "comigo" daria "comigo migo".
    assert fix("com migo por que", "comigo porque").text == "com migo por que"


SAMPLE = """# Aviso de mudança

Prezada Ana Souza, a reunião de 12/03 às 14h30 foi adiada para sexta.

- Leve o contrato assinado, nunca a cópia.
- O valor é de R$ 1.250,00, sem desconto.

Rode `backup --tudo` antes e veja https://exemplo.test/ajuda para dúvidas."""


@pytest.mark.parametrize("seed", range(150))
def test_random_damage_never_goes_unseen(seed):
    chance = random.Random(seed)
    parts = re.findall(r"\w+|\s+|[^\w\s]", SAMPLE)
    for _ in range(chance.randint(1, 6)):
        start = chance.randrange(len(parts))
        end = start + chance.randint(1, 12)
        action = chance.choice(("delete", "move", "repeat"))
        piece = parts[start:end]
        if action != "repeat":
            del parts[start:end]
        if action != "delete":
            where = chance.randrange(len(parts) + 1)
            parts[where:where] = piece
    returned = "".join(parts).strip()
    result = fix(SAMPLE, returned)
    every = range(len(result.changes))
    assert logic.compose(SAMPLE, result.changes, []) == SAMPLE
    assert logic.compose(SAMPLE, result.changes, every) == result.full_text
    # Só palavras curtas de ligação podem sair sem decisão do usuário.
    for word in re.findall(r"\w{4,}|\d+", SAMPLE):
        assert result.text.count(word) >= SAMPLE.count(word)
    if len(re.findall(r"\w{4,}", returned)) < len(re.findall(r"\w{4,}", SAMPLE)):
        assert result.alerts


@pytest.mark.parametrize(
    "text",
    ["a" * 12_000, "x" + " " * 11_998 + "x", "`" * 12_000, "`a" * 6_000, "1." * 6_000]
    + ["https://" + ")" * 11_992, "a@" * 6_000, "a." * 6_000, "a\u0301" * 6_000]
    + ["a\nb\n" * 2_400, "nao 10 " * 1_700, "```\n" * 3_000],
    ids=range(12),
)
def test_hostile_text_is_fast(text):
    for returned in (text[: len(text) // 2] + "b", text[::-1] + "c", text.replace("a", "a 1 ")):
        start = time.perf_counter()
        fix(text, returned)
        assert time.perf_counter() - start < 1


def test_prompt_forbids_deleting():
    system = logic.prepare("oi").messages[0]["content"]
    assert "Apagar conteúdo não é" in system and "{{" not in system


def test_trailing_spaces_are_not_listed():
    result = fix("um  \ndois", "um\ndois", [{"original": "x", "correcao": "y"}])
    assert result.text == "um\ndois" and all(change.trivial for change in result.changes)
    assert kinds(result) == {"inventada"} and "•" not in logic.render_changes(result)


def test_too_many_lines_is_refused_before_sending():
    with pytest.raises(logic.InputError, match="linhas"):
        logic.prepare("a\n" * 5_000 + "a")


def test_reply_too_large_to_compare():
    for returned in ("a\n" * 5_001 + "a", "a" * 100_001):
        with pytest.raises(logic.ResponseError, match="conferir"):
            fix("a", returned)


def test_lone_surrogate_does_not_break_the_result():
    fix("oi", "oi \ud800").full_text.encode()


@pytest.mark.parametrize("declared", [None, 3, "x", [None, 1, {"original": 2}, {}]])
def test_strange_list_is_ignored(declared):
    data = {"texto_corrigido": "Nós", "alteracoes": declared}
    result = logic.parse(data, logic.prepare("Nos"))
    assert pairs(result) == [("Nos", "Nós")] and not result.alerts
