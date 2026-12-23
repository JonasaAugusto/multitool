import asyncio
import json

import pytest

from featherbox_kit.ai import AIError, ChatResult, Usage

from .. import logic

REPLY = {
    "titulo": "Caixa de ferramentas",
    "gancho": "Dez apps em um.",
    "slides": [
        {"titulo": "Problema", "objetivo": "Mostrar a dor", "topicos": ["muitos apps", 7]},
        {"objetivo": "sem título"},
    ],
    "dicas": ["Mostre uma demo"],
}


class ChatOnly:
    """IA de outro projeto: só tem o método chat do protocolo AIClient."""

    def __init__(self, content, usage=None):
        self.content, self.usage, self.calls = content, usage or Usage(), []

    async def chat(self, messages, *, model=None, json_mode=False, **options):
        self.calls.append((messages, model, json_mode, options))
        return ChatResult(self.content, usage=self.usage)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"description": " "},
        {"description": "x" * 8001},
        {"description": "x", "minutes": 0},
        {"description": "x", "minutes": 91},
    ],
)
def test_prepare_rejects(kwargs):
    with pytest.raises(logic.InputError):
        logic.prepare(**kwargs)


def test_markdown():
    text = logic.to_markdown(logic.parse(REPLY))
    assert text.startswith("# Caixa de ferramentas")
    assert "## 1. Problema" in text and "- muitos apps" in text and "sem título" not in text


@pytest.mark.parametrize("data", [None, {}, {"slides": []}, {"slides": [{"titulo": ""}]}])
def test_parse_rejects(data):
    with pytest.raises(logic.ResponseError):
        logic.parse(data)


def test_generate_with_any_client():
    client = ChatOnly(json.dumps(REPLY), Usage(10, 5, 15))
    request = logic.prepare("Um app", audience="Clientes", minutes=5)
    result = asyncio.run(logic.generate(client, None, request))
    assert client.calls == [(request.messages, None, True, {})]
    system, user = (message["content"] for message in request.messages)
    assert "5 minuto" in system and "Um app" in user and "Clientes" in user
    assert result.usage == Usage(10, 5, 15)
    assert "## 1. Problema" in logic.to_markdown(result)


def test_generate_passes_the_model():
    client = ChatOnly(json.dumps(REPLY))
    result = asyncio.run(logic.generate(client, "outro-modelo", logic.prepare("Um app")))
    assert client.calls[0][1] == "outro-modelo" and result.usage == Usage()


@pytest.mark.parametrize("reply,expected", [("x", "JSON"), ("[1]", "formato")])
def test_bad_reply_is_an_ai_error(reply, expected):
    with pytest.raises(AIError, match=expected):
        asyncio.run(logic.generate(ChatOnly(reply), None, logic.prepare("Um app")))
