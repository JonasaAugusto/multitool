import asyncio
import json

import pytest

from featherbox_kit.ai import AIConnectionError, AIError, ChatResult, Usage

from .. import logic

REPLY = {
    "tom": "agressivo",
    "explicacao": "Há cobrança direta.",
    "pontos": [{"trecho": "de novo", "problema": "soa como bronca", "sugestao": "remover"}, 3],
    "reescrita": "Oi! Consegue me mandar o relatório?",
}


class ChatOnly:
    """IA de mentira com o mínimo do contrato: só o método chat."""

    def __init__(self, reply=None, error=None):
        self.reply = json.dumps(REPLY if reply is None else reply)
        self.error = error
        self.calls = []

    async def chat(self, messages, *, model=None, json_mode=False, **options):
        self.calls.append((messages, model, json_mode, options))
        if self.error:
            raise self.error
        return ChatResult(self.reply, usage=Usage(10, 5, 15))


def test_style_only_leaves_on_rewrite():
    analyze = logic.prepare("oi", style="meu jeito secreto")
    rewrite = logic.prepare("oi", style="meu jeito secreto", rewrite=True)
    assert "meu jeito" not in analyze.messages[1]["content"]
    assert f"<estilo-{rewrite.nonce}>\nmeu jeito" in rewrite.messages[1]["content"]
    assert "JSON" in rewrite.messages[0]["content"]


@pytest.mark.parametrize(
    "kwargs",
    [{"text": " "}, {"text": "x" * 8001}, {"text": "x", "style": "y" * 8001, "rewrite": True}],
)
def test_prepare_rejects(kwargs):
    with pytest.raises(logic.InputError):
        logic.prepare(**kwargs)


@pytest.mark.parametrize(
    "data",
    [None, {}, {"tom": "furioso"}, {"tom": "ok", "reescrita": ""}],
)
def test_parse_rejects(data):
    with pytest.raises(logic.ResponseError):
        logic.parse(data, logic.prepare("oi", rewrite=True))


def test_review_accepts_any_client_and_reports_tokens():
    client = ChatOnly()
    request = logic.prepare(" Manda de novo. ", context="colega", style="Oi!", rewrite=True)
    result = asyncio.run(logic.review(client, "um-modelo", request))
    assert result.tone == "agressivo" and result.text == REPLY["reescrita"] and result.rewritten
    assert [issue.excerpt for issue in result.issues] == ["de novo"]
    assert result.usage == Usage(10, 5, 15)
    messages, model, json_mode, options = client.calls[0]
    assert messages == request.messages and model == "um-modelo" and json_mode and not options
    tag = request.nonce
    assert messages[1]["content"] == (
        f"<mensagem-{tag}>\nManda de novo.\n</mensagem-{tag}>\n\n"
        f"<contexto-{tag}>\ncolega\n</contexto-{tag}>\n\n<estilo-{tag}>\nOi!\n</estilo-{tag}>"
    )


def test_analysis_keeps_the_original_text():
    result = asyncio.run(logic.review(ChatOnly(), None, logic.prepare("Manda de novo.")))
    assert result.text == "Manda de novo." and not result.rewritten
    assert logic.render_analysis(result) == (
        "Há cobrança direta.\n• “de novo”: soa como bronca\n  Sugestão: remover"
    )


@pytest.mark.parametrize(
    "client,expected",
    [
        (ChatOnly({"tom": "furioso"}), "tom reconhecido"),
        (ChatOnly({}), "vazia"),
        (ChatOnly(error=AIConnectionError("Sem conexão.")), "Sem conexão."),
    ],
)
def test_failures_are_ai_errors(client, expected):
    with pytest.raises(AIError, match=expected):
        asyncio.run(logic.review(client, None, logic.prepare("oi")))
