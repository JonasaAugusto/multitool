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


# --- alarmes falsos e inversões de sentido ---

# Correções comuns, escritas antes de rodar; as regras foram ajustadas olhando esta lista.
COMMON = [
    ("Houveram muitos problemas na entrega.", "Houve muitos problemas na entrega."),
    ("Fazem dois anos que moro aqui.", "Faz dois anos que moro aqui."),
    ("Nos vamos a praia amanha.", "Nós vamos à praia amanhã."),
    ("Segue anexo os documentos.", "Seguem anexos os documentos."),
    ("Existe vários motivos para isso.", "Existem vários motivos para isso."),
    ("Falta três dias para a prova.", "Faltam três dias para a prova."),
    ("Derrepente começou a chover.", "De repente começou a chover."),
    ("Concerteza ele vem hoje.", "Com certeza ele vem hoje."),
    ("Excessão feita ao João, todos vieram.", "Exceção feita ao João, todos vieram."),
    ("Infelismente não deu tempo.", "Infelizmente não deu tempo."),
    ("Obrigado, disse a menina.", "Obrigada, disse a menina."),
    ("Prezados senhor, bom dia.", "Prezados senhores, bom dia."),
    ("vc vem hj?", "Você vem hoje?"),
    ("pq vc nao veio?", "Por que você não veio?"),
    ("Eu n sei oque fazer.", "Eu não sei o que fazer."),
    ("Isso é mto bom tb.", "Isso é muito bom também."),
    ("Ela tá em casa pra estudar.", "Ela está em casa para estudar."),
    ("A gente vamos sair cedo.", "A gente vai sair cedo."),
    ("Para mim fazer o trabalho, preciso de tempo.", "Para eu fazer o trabalho, preciso de tempo."),
    ("Entre eu e você não há segredo.", "Entre mim e você não há segredo."),
    ("Comprei menas coisas.", "Comprei menos coisas."),
    ("Estou meia cansada.", "Estou meio cansada."),
    ("Ele chegou a dois dias.", "Ele chegou há dois dias."),
    ("Daqui há pouco eu saio.", "Daqui a pouco eu saio."),
    ("Assisti o filme ontem.", "Assisti ao filme ontem."),
    ("Prefiro café do que chá.", "Prefiro café a chá."),
    ("Mais eu avisei ele.", "Mas eu o avisei."),
    ("Ela é mau educada.", "Ela é mal educada."),
    ("O livro que eu gosto sumiu.", "O livro de que eu gosto sumiu."),
    ("Onde você vai agora?", "Aonde você vai agora?"),
    ("Se eu ver ela, aviso.", "Se eu a vir, aviso."),
    ("Quando ele dizer sim, começo.", "Quando ele disser sim, começo."),
    ("Se ele manter o preço, compro.", "Se ele mantiver o preço, compro."),
    ("O pessoal chegaram tarde.", "O pessoal chegou tarde."),
    ("As criança brinca no parque.", "As crianças brincam no parque."),
    ("Haviam muitas pessoas na sala.", "Havia muitas pessoas na sala."),
    ("Deve haver erros, pois ouve pressa.", "Deve haver erros, pois houve pressa."),
    ("Vou esta viajando semana que vem.", "Vou estar viajando semana que vem."),
    ("O comprimento da lei é obrigatório.", "O cumprimento da lei é obrigatório."),
    ("Ele trás o bolo as 8h.", "Ele traz o bolo às 8h."),
    ("É serto que ela não dice nada.", "É certo que ela não disse nada."),
    ("Agente se fala depois.", "A gente se fala depois."),
    (
        "A reunião foi adiada em virtude que choveu.",
        "A reunião foi adiada em virtude de ter chovido.",
    ),
    ("Meu pai ta doente dês de ontem.", "Meu pai está doente desde ontem."),
    ("O pão e o leite acabou.", "O pão e o leite acabaram."),
    ("Ela mesmo fez o bolo.", "Ela mesma fez o bolo."),
    ("Bom dia, tudo bem com você.", "Bom dia, tudo bem com você?"),
    ("Dai ele viajou 1 vez por mez.", "Daí ele viajou 1 vez por mês."),
    ("Ao meu ver, o preço é auto.", "A meu ver, o preço é alto."),
    ("Ela foi mais eu fiquei.", "Ela foi, mas eu fiquei."),
]

# Segunda lista: deu 11 alarmes na primeira vez e depois também serviu para ajustar as regras.
SECOND = [
    ("Aluno que chegar atrazado perde a prova.", "Aluno que chegar atrasado perde a prova."),
    ("Os aluno saiu mais cedo.", "Os alunos saíram mais cedo."),
    ("Fiquei anciosa com a noticia.", "Fiquei ansiosa com a notícia."),
    ("Quizeram trocar o orario.", "Quiseram trocar o horário."),
    ("Voces são de mais!", "Vocês são demais!"),
    ("Tudo haver com você.", "Tudo a ver com você."),
    ("Qdo der me avisa.", "Quando der, me avise."),
    ("Me empresta o livro?", "Empresta-me o livro?"),
    ("Bastante pessoas vieram.", "Bastantes pessoas vieram."),
    ("É proibido a entrada.", "É proibida a entrada."),
    ("Vai fazer 5 ano que casei.", "Vai fazer 5 anos que casei."),
    ("Comunico que o setor vai está fechado.", "Comunico que o setor vai estar fechado."),
    ("Gostaria de saber se tem vaga", "Gostaria de saber se há vaga."),
    ("Ela pediu pra mim comprar pão.", "Ela pediu para eu comprar pão."),
    ("Aluga-se casas na praia.", "Alugam-se casas na praia."),
    ("Vende-se carros usados.", "Vendem-se carros usados."),
    ("Chegou as encomendas.", "Chegaram as encomendas."),
    ("Sobrou muitos doces.", "Sobraram muitos doces."),
    ("Tinha muita gente na fila,todos cançados.", "Tinha muita gente na fila, todos cansados."),
    (
        "O médico receitou um remedio que o paciente é alergico.",
        "O médico receitou um remédio a que o paciente é alérgico.",
    ),
    ("Fui no mercado de manhã.", "Fui ao mercado de manhã."),
    ("Cheguei em casa e deitei encima da cama.", "Cheguei em casa e deitei em cima da cama."),
    ("Porque você saiu?", "Por que você saiu?"),
    ("Não sei porquê.", "Não sei por quê."),
    ("Ela nunca mas voltou.", "Ela nunca mais voltou."),
    ("Se caso chover, fico.", "Se chover, fico."),
    ("Subi para cima do telhado.", "Subi no telhado."),
    ("Há dois anos atrás eu viajei.", "Há dois anos eu viajei."),
    ("Vou resolver isso atravez do site.", "Vou resolver isso através do site."),
    ("Perca de tempo.", "Perda de tempo."),
    ("Meio dia e meio eu almoço.", "Meio-dia e meia eu almoço."),
    ("Nem um aluno faltou.", "Nenhum aluno faltou."),
    ("Ele interviu na conversa.", "Ele interveio na conversa."),
    ("Os cidadões votaram.", "Os cidadãos votaram."),
    ("O trafico na avenida está ruim.", "O tráfego na avenida está ruim."),
    ("Ela tem um previlégio.", "Ela tem um privilégio."),
    ("Eles tem razão.", "Eles têm razão."),
    ("Desculpe o encomodo.", "Desculpe o incômodo."),
    ("Seje bem vindo.", "Seja bem-vindo."),
    ("A nivel de custo, compensa.", "Em termos de custo, compensa."),
]


def false_alarms(cases):
    results = [(returned, fix(original, returned)) for original, returned in cases]
    return [returned for returned, result in results if result.alerts or result.text != returned]


def test_few_false_alarms_in_common_corrections():
    assert false_alarms(COMMON) == ["Mas eu o avisei."]
    assert len(false_alarms(SECOND)) == 3  # palavras de fato retiradas ou trocadas


@pytest.mark.parametrize(
    "original,returned",
    [
        ("O contrato é legal", "O contrato é ilegal"),
        ("O contrato é ilegal", "O contrato é legal"),
        ("Atos legais", "Atos ilegais"),
        ("A conta foi aprovada", "A conta foi reprovada"),
        ("A conta foi reprovada", "A conta foi aprovada"),
        ("Isso é possível", "Isso é impossível"),
        ("Isso é impossivel", "Isso é possível"),
        ("Ele é honesto", "Ele é desonesto"),
        ("O item está ativo", "O item está inativo"),
        ("O texto é regular", "O texto é irregular"),
        ("O valor é maior", "O valor é menor"),
        ("Custa mais", "Custa menos"),
        ("Ele agiu bem", "Ele agiu mal"),
        ("Está sob a mesa", "Está sobre a mesa"),
        ("Incluir o nome", "Excluir o nome"),
    ],
)
def test_opposite_word_waits(original, returned):
    result = fix(original, returned)
    assert result.text == original
    assert "sentido" in kinds(result) and "→" in message(result, "sentido")
    assert any("inverter o sentido" in change.risk for change in result.changes)


@pytest.mark.parametrize("original,returned", [("com", "sem"), ("sem", "com")])
def test_with_and_without_wait(original, returned):
    result = fix(f"Feito {original} multa", f"Feito {returned} multa")
    assert result.text == f"Feito {original} multa" and kinds(result) == {"negacao"}


@pytest.mark.parametrize(
    "original,returned",
    [
        ("Vi o sol", "Vi o mar"),
        ("Comprei sal", "Comprei sol"),
        ("O pai saiu", "O tio saiu"),
        ("A lei vale", "A fé vale"),
        ("Use x aqui", "Use y aqui"),
    ],
)
def test_short_word_swapped_waits(original, returned):
    result = fix(original, returned)
    assert result.text == original and kinds(result) == {"trocado"}


@pytest.mark.parametrize(
    "original,returned",
    [
        ("Maria saiu", "Mariana saiu"),
        ("Ele saiu", "Ana saiu"),
        ("Mario saiu", "Maria saiu"),
        ("Marco saiu", "Marcos saiu"),
        ("Ontem Fazem saiu", "Ontem Faz saiu"),
    ],
)
def test_name_at_the_start_still_waits(original, returned):
    result = fix(original, returned)
    assert result.text == original and "nome" in kinds(result)


# --- máscara ---

CPF, EMAIL = "529.982.247-25", "ana@exemplo.test"
SECRET = "Xk9" + "#pq" + "72Lm"  # partida para não parecer uma senha real a um varredor
PRIVATE = f"Nos vamos a reunião.\nCPF {CPF} e e-mail {EMAIL}.\nsenha: {SECRET}\nObrigado."


def reply_to(request, change):
    """Resposta da IA feita a partir do texto mascarado, que é o que ela recebe."""
    return logic.parse({"texto_corrigido": change(request.outgoing.text)}, request)


def marker(request, kind):
    return re.search(rf"\[\[{kind}-\w+-\d+\]\]", request.outgoing.text)[0]


def test_private_data_stays_here_and_comes_back():
    request = logic.prepare(PRIVATE, f"resposta para {EMAIL}")
    sent = "\n".join(message["content"] for message in request.messages)
    assert not any(value in sent for value in (CPF, EMAIL, SECRET))
    result = reply_to(request, lambda text: text.replace("Nos vamos a", "Nós vamos à"))
    assert result.text == PRIVATE.replace("Nos vamos a", "Nós vamos à")
    assert not result.alerts and "[[" not in result.full_text
    assert request.goal.text in sent and request.outgoing.text in sent


def test_personal_data_can_be_released_but_not_secrets():
    sent = logic.prepare(PRIVATE, personal=False).messages[1]["content"]
    assert CPF in sent and EMAIL in sent and SECRET not in sent


@pytest.mark.parametrize("kind,value", [("CPF", CPF), ("EMAIL", EMAIL), ("SENHA", SECRET)])
def test_erased_marker_waits(kind, value):
    request = logic.prepare(PRIVATE)
    result = reply_to(request, lambda text: text.replace(marker(request, kind), ""))
    assert value in result.text and value not in result.full_text
    assert value in message(result, "removido")
    assert any(value in change.before and "apaga" in change.risk for change in result.changes)


@pytest.mark.parametrize("position", range(3))
def test_invented_marker_is_discarded(position):
    request = logic.prepare("Um texto - com [sinais].\nOutra linha")
    nonce = request.outgoing._nonce
    fake = (f"[[CPF-{nonce}-7]]", f"CPF-{nonce}-1", "[[CPF-abcd1-9]]")[position]
    result = reply_to(request, lambda text: text.replace(" com", f" {fake} com") + "s")
    assert result.text == "Um texto - com [sinais].\nOutra linhas"
    assert result.full_text == result.text and "mantido" in message(result, "marcador")


def test_altered_marker_keeps_the_value():
    request = logic.prepare(PRIVATE)
    mark = marker(request, "CPF")
    result = reply_to(request, lambda text: text.replace(mark, mark.strip("[]").lower()))
    assert result.text == PRIVATE and kinds(result) == {"marcador"}


def test_moved_marker_waits():
    request = logic.prepare(PRIVATE)
    one, two = marker(request, "CPF"), marker(request, "EMAIL")
    swap = {one: two, two: one}
    result = reply_to(
        request, lambda t: re.sub(r"\[\[(?:CPF|EMAIL).*?\]\]", lambda m: swap[m[0]], t)
    )
    assert result.text == PRIVATE and result.alerts


def test_marker_typed_by_the_user_is_text():
    text = "Use [[CPF-ab12-1]] no modelo"
    assert reply_to(logic.prepare(text), str).text == text


def test_reasons_and_notes_get_the_values_back():
    request = logic.prepare(PRIVATE)
    note = f"Confirme {marker(request, 'EMAIL')}."
    data = {"texto_corrigido": request.outgoing.text, "observacoes": [note]}
    assert logic.parse(data, request).notes == (f"Confirme {EMAIL}.",)


def test_preview_is_what_the_client_receives():
    client = ChatOnly(json.dumps({"texto_corrigido": "x"}), Usage(3, 2, 5))
    request = logic.prepare(PRIVATE, f"resposta para {EMAIL}")
    shown = logic.preview(request)
    asyncio.run(logic.correct(client, None, request))
    system, user = client.calls[0][0]
    assert (shown.instructions, shown.text) == (system["content"], user["content"])
    assert shown.masked == {"EMAIL": 2, "CPF": 1, "SENHA": 1} and shown.requests == 1


def test_refused_reply_still_reports_the_usage():
    client = ChatOnly('{"texto_corrigido": " "}', Usage(3, 2, 5))
    with pytest.raises(logic.ResponseError) as failure:
        asyncio.run(logic.correct(client, None, logic.prepare("x")))
    assert failure.value.usage == Usage(3, 2, 5)


@pytest.mark.parametrize(
    "original,returned",
    [
        ("Moro com minha avó", "Moro com minha avô"),
        ("O caso é novo", "A casa é nova"),
        ("Vi a casa", "Vi a caso"),
        ("O devedor paga", "O credor paga"),
        ("Fale com o filho dele", "Fale com a filha dele"),
    ],
)
def test_lookalike_waits(original, returned):
    result = fix(original, returned)
    assert any("troca palavra" in change.risk for change in result.changes)
    assert "trocado" in kinds(result)


@pytest.mark.parametrize(
    "original,returned",
    [
        ("Dora saiu", "Agora saiu"),
        ("Amanda saiu", "Amanhã saiu"),
        ("Vera saiu", "Veja saiu"),
        ("Estela saiu", "Estas saiu"),
        ("Souza aprovou", "Sousa aprovou"),
        ("Mirian saiu", "Miriam saiu"),
        ("Toledo saiu", "Todos saiu"),
        ("A mesa ficou atrás da porta", "A mesa ficou da porta"),
        ("Fica a dois metros atrás da casa", "Fica a dois metros da casa"),
        ("Ele ficou atrás", "Ele ficou"),
    ],
)
def test_fewer_alarms_open_no_gap(original, returned):
    result = fix(original, returned)
    assert result.text == original and result.alerts


# Na primeira vez deu 3 alarmes e 2 trocas passaram (maio/março e tóxico/atóxico). Depois as regras
# de tempo, quantidade e prefixo “a-” foram feitas por causa delas: já não é medida independente.
FINAL = [
    (
        "Boa tarde, gostaria de solicita o reembolso.",
        "Boa tarde, gostaria de solicitar o reembolso.",
    ),
    (
        "Conforme conversamos, segue em anexo a planilia.",
        "Conforme conversamos, segue anexa a planilha.",
    ),
    ("Estou a disposição para duvidas.", "Estou à disposição para dúvidas."),
    ("A equipe terminaram o relatorio hoje.", "A equipe terminou o relatório hoje."),
    ("Precisamos de mais tempo afim de concluir.", "Precisamos de mais tempo a fim de concluir."),
    ("Voce poderia me enviar os arquivo?", "Você poderia me enviar os arquivos?"),
    ("Talves eu consiga ir amanha.", "Talvez eu consiga ir amanhã."),
    ("Esta tudo certo com o pedido?", "Está tudo certo com o pedido?"),
    ("Peço desculpas pelo atrazo na resposta.", "Peço desculpas pelo atraso na resposta."),
    ("Os dados foi salvo no servidor.", "Os dados foram salvos no servidor."),
    ("Porfavor confirme o recebimento.", "Por favor, confirme o recebimento."),
    ("Muitas pessoa não sabe disso.", "Muitas pessoas não sabem disso."),
    ("Agradeço dês de já.", "Agradeço desde já."),
    ("O sistema está fora do ar a duas horas.", "O sistema está fora do ar há duas horas."),
    ("Este programa serve pra converter arquivo.", "Este programa serve para converter arquivos."),
    ("Clique no botao e aguarde o termino.", "Clique no botão e aguarde o término."),
    ("Nossos cliente são muito exigente.", "Nossos clientes são muito exigentes."),
    ("Haverão mudanças na equipe.", "Haverá mudanças na equipe."),
    ("Eu e ela vai viajar.", "Eu e ela vamos viajar."),
    (
        "Informamos que a loja estará fechado no feriado.",
        "Informamos que a loja estará fechada no feriado.",
    ),
    (
        "Ela me pediu pra avisar vocês que a aula foi cancelada",
        "Ela me pediu para avisar vocês de que a aula foi cancelada.",
    ),
    (
        "Quanto mais eu estudo, menas dúvidas eu tenho.",
        "Quanto mais eu estudo, menos dúvidas eu tenho.",
    ),
    ("Necessito que voces me ajude.", "Necessito que vocês me ajudem."),
    ("Resolvemos o problema, porem demorou.", "Resolvemos o problema, porém demorou."),
    ("Custou caro mas valeu apena.", "Custou caro, mas valeu a pena."),
    ("Nois fomos na festa ontem.", "Nós fomos à festa ontem."),
    ("Eu adimiro muito o seu trabalho.", "Eu admiro muito o seu trabalho."),
    ("Se vocês quizer, eu posso ajudar.", "Se vocês quiserem, eu posso ajudar."),
    ("Ele se esqueceu que tinha prova.", "Ele se esqueceu de que tinha prova."),
    ("Todos os dia eu acordo cedo.", "Todos os dias eu acordo cedo."),
    ("Achei o filme meio xato.", "Achei o filme meio chato."),
    ("Aonde esta o documento que te enviei?", "Onde está o documento que lhe enviei?"),
    ("Pode ser que chova; levem guarda chuva.", "Pode ser que chova; levem guarda-chuva."),
    ("Descobrimos que ouve um engano na conta.", "Descobrimos que houve um engano na conta."),
    ("A casa que eu moro é pequena.", "A casa em que eu moro é pequena."),
    ("Faltou alguns itens na caixa.", "Faltaram alguns itens na caixa."),
    ("Ele falou com migo sobre o projeto.", "Ele falou comigo sobre o projeto."),
    ("Pra que serve essa função?", "Para que serve essa função?"),
    ("Tenho muito trabalho pra mim fazer.", "Tenho muito trabalho para eu fazer."),
    (
        "Reiteramos nosso compromiço com a qualidade",
        "Reiteramos nosso compromisso com a qualidade.",
    ),
]
FINAL_DANGER = [
    ("O pagamento foi autorizado.", "O pagamento foi desautorizado."),
    ("O réu foi condenado.", "O réu foi absolvido."),
    ("A entrada é permitida.", "A entrada é proibida."),
    ("Marcos assinou o contrato.", "Marcelo assinou o contrato."),
    ("Entregue o pacote ao vizinho.", "Entregue o pacote ao zelador."),
    ("A taxa é de 2,5% ao mês.", "A taxa é de 25% ao mês."),
    ("O remédio é eficaz.", "O remédio é ineficaz."),
    ("O imóvel é da minha avó.", "O imóvel é do meu avô."),
    ("Ligue antes das 10h.", "Ligue depois das 10h."),
    ("O servidor está conectado.", "O servidor está desconectado."),
    ("Ninguém pode entrar.", "Alguém pode entrar."),
    ("O devedor paga a multa.", "O credor paga a multa."),
    ("A compra foi confirmada, salvo erro.", "A compra foi confirmada."),
    ("Vire a chave para a direita.", "Vire a chave para a esquerda."),
    ("O caso foi vendido.", "A casa foi vendida."),
    ("O réu é culpado.", "O réu é inocente."),
    ("O prazo vence em maio.", "O prazo vence em março."),
    ("Temperatura acima de zero.", "Temperatura abaixo de zero."),
    ("Esse gás é tóxico.", "Esse gás é atóxico."),
    ("Tome o chá à noite.", "Tome o pó à noite."),
]


def test_final_measure_does_not_get_worse():
    assert len(false_alarms(FINAL)) <= 3
    assert all(fix(original, returned).alerts for original, returned in FINAL_DANGER)


# --- tempo, quantidade e o prefixo "a-" ---


@pytest.mark.parametrize(
    "original,returned",
    [
        *(("Vence em maio.", "Vence em março."), ("Vence em junho.", "Vence em julho.")),
        *(("Vence em 10 mar 2026.", "Vence em 10 mai 2026."), ("Em Dez. acaba", "Em Nov. acaba")),
        *(("JANEIRO fechado", "FEVEREIRO fechado"), ("Até set/26", "Até out/26")),
        *(("Volto na terça.", "Volto na quinta."), ("Seg e qua", "Seg e qui")),
        *(("Sábado tem aula", "Domingo tem aula"), ("Toda sexta-feira", "Toda segunda-feira")),
        *(("Chego hoje.", "Chego amanhã."), ("Foi ontem.", "Foi anteontem.")),
        *(("Ligue antes das 10h.", "Ligue depois das 10h."), ("Venha de manhã.", "Venha amanhã.")),
        *(("Venha à tarde.", "Venha à noite."), ("De Manhã cedo", "De Tarde cedo")),
        *(("Custa duzentos reais", "Custa trezentos reais"), ("Faltam seis", "Faltam sete")),
        *(("Chegou em primeiro.", "Chegou em terceiro."), ("Pague a metade.", "Pague o dobro.")),
        *(("Quero mais.", "Quero menos."), ("No máximo dois", "No mínimo dois")),
        *(("Valor max. aceito", "Valor min. aceito"), ("Custa 2 mil", "Custa 2 milhões")),
        *(("Fica a 5 km daqui", "Fica a 5 m daqui"), ("São 5km", "São 5m")),
        *(("Use 10 mg dele", "Use 10 g dele"), ("Prazo de 2 dias", "Prazo de 2 meses")),
        *(("Espere 5 minutos", "Espere 5 horas"), ("Compre 2 litros", "Compre 2 ml")),
        *(("Uma dúzia deles", "Uma dezena deles"), ("Disco de 2 GB", "Disco de 2 TB")),
    ],
)
def test_time_or_quantity_waits(original, returned):
    result = fix(original, returned)
    assert result.text == original and result.alerts
    assert any(change.risk for change in result.changes)


@pytest.mark.parametrize(
    "original,returned",
    [
        *(("Vai na terca feira", "Vai na terça-feira"), ("Em marco chove", "Em março chove")),
        *(("Em fevereito chove", "Em fevereiro chove"), ("Na segnda eu vou", "Na segunda eu vou")),
        *(("Vou amanha de manha", "Vou amanhã de manhã"), ("Foi onten", "Foi ontem")),
        *(("Hoge não", "Hoje não"), ("Vou hj", "Vou hoje"), ("Ela sai anoite", "Ela sai à noite")),
        *(
            ("Faz 2 mez", "Faz 2 mês"),
            ("Faz 2 dia", "Faz 2 dias"),
            ("Por hora basta", "Por ora basta"),
        ),
        *(("Ela abril a porta", "Ela abriu a porta"), ("Em jan de 2026", "Em janeiro de 2026")),
        *(("Tenho menas dor", "Tenho menos dor"), ("Quero mas café", "Quero mais café")),
        *(("Meio dia e meio", "Meio-dia e meia"), ("O maximo é 3", "O máximo é 3")),
        *(("São 3 quilometro", "São 3 quilômetros"), ("São 5 metros já", "São 5 m já")),
    ],
)
def test_spelling_of_time_or_quantity_enters_alone(original, returned):
    result = fix(original, returned)
    assert result.text == returned and not result.alerts


@pytest.mark.parametrize(
    "one,other",
    [
        *(("tóxico", "atóxico"), ("simétrico", "assimétrico"), ("moral", "amoral")),
        *(("típico", "atípico"), ("normal", "anormal"), ("política", "apolítica")),
        *(("sintomático", "assintomático"), ("partidário", "apartidário")),
    ],
)
def test_denying_prefix_a_waits(one, other):
    for before, after in ((one, other), (other, one)):
        result = fix(f"Isso é {before}.", f"Isso é {after}.")
        assert result.text == f"Isso é {before}." and "sentido" in kinds(result)


def test_prefix_a_that_does_not_deny_is_free():
    assert not fix("Vou baixar o som", "Vou abaixar o som").alerts
