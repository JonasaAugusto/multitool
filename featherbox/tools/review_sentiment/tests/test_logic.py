import asyncio
import json

import pytest

from featherbox_kit.ai import AIError, ChatResult, Usage

from .. import logic

TEXT = "Entrega rápida\nProduto quebrou\nEntrega no prazo"
REPLY = {
    "resumo": "Entrega agrada.",
    "classificacao": {"1": "positivo", "2": "Negativo", "3": "positivo", "9": "positivo"},
    "positivos": [{"tema": "Entrega", "ids": [1, 3, 3, 9]}],
    "negativos": [{"tema": "Qualidade", "ids": [2]}, {"tema": "Inventado", "ids": [50]}],
    "sugestoes": ["Revisar embalagem"],
}


class ChatOnly:
    """IA de outro projeto: só tem o método chat do protocolo AIClient."""

    def __init__(self, content, usage=None):
        self.content, self.usage, self.calls = content, usage or Usage(), []

    async def chat(self, messages, *, model=None, json_mode=False, **options):
        self.calls.append((messages, model, json_mode, options))
        return ChatResult(self.content, usage=self.usage)


def test_split():
    assert logic.split_reviews("a\r\nb\n") == ["a", "b"]
    assert logic.split_reviews("a\ncontinua\n\n\nb") == ["a continua", "b"]


@pytest.mark.parametrize("text", ["", " \n ", "a\n" * 151, "a" * 20_001])
def test_prepare_rejects(text):
    with pytest.raises(logic.InputError):
        logic.prepare(text)


def test_counts_come_from_cited_ids():
    report = logic.parse(REPLY, tuple(logic.split_reviews(TEXT)))
    assert report.counts == {"positivo": 2, "neutro": 0, "negativo": 1}
    assert report.positives[0].ids == (1, 3)
    assert [t.name for t in report.negatives] == ["Qualidade"]
    assert "Entrega (2 menção(ões))" in logic.render(report)


@pytest.mark.parametrize("data", [[], {}, {"classificacao": {}}, {"classificacao": {"1": 5}}])
def test_parse_rejects(data):
    with pytest.raises(logic.ResponseError):
        logic.parse(data, ("a",))


def test_analyze_with_any_client():
    client = ChatOnly(json.dumps(REPLY), Usage(10, 5, 15))
    request = logic.prepare(TEXT)
    report = asyncio.run(logic.analyze(client, None, request))
    assert client.calls == [(request.messages, None, True, {})]
    assert "[1] Entrega rápida\n[2] Produto quebrou" in request.messages[1]["content"]
    assert report.usage == Usage(10, 5, 15) and report.unclassified == 0
    assert "Revisar embalagem" in logic.render(report)


def test_analyze_passes_the_model():
    client = ChatOnly(json.dumps(REPLY))
    report = asyncio.run(logic.analyze(client, "outro-modelo", logic.prepare(TEXT)))
    assert client.calls[0][1] == "outro-modelo" and report.usage == Usage()


@pytest.mark.parametrize("reply,expected", [("x", "JSON"), ("[1]", "formato")])
def test_bad_reply_is_an_ai_error(reply, expected):
    with pytest.raises(AIError, match=expected):
        asyncio.run(logic.analyze(ChatOnly(reply), None, logic.prepare(TEXT)))
