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
    assert result.text == "ok" and len(result.changes) == 1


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
    assert logic.Correction("x", (), (), False).usage == Usage()
