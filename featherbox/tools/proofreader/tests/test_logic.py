import asyncio
import json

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
