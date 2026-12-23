import asyncio
import csv
import io
import json

import pytest

from featherbox_kit.ai import AIConnectionError, AIError, AIResponseError, ChatResult, Usage

from .. import logic

REPLY = json.dumps(
    {"mensagem": "Dois leads.", "registros": [{"nome": "Ana Exemplo"}, {"nome": "Bia Teste"}]}
)


class ChatOnly:
    """IA de outro projeto: só tem o método chat do protocolo AIClient."""

    def __init__(self, content, usage=None, finish_reason=""):
        self.result = ChatResult(content, usage=usage or Usage(), finish_reason=finish_reason)
        self.calls = []

    async def chat(self, messages, *, model=None, json_mode=False, **options):
        self.calls.append((messages, model, json_mode, options))
        return self.result


def test_messages_wrap_input_and_keep_history():
    conversation = logic.Conversation()
    first = logic.build_messages("20 leads", conversation)
    assert [m["role"] for m in first] == ["system", "user"]
    tag = first[1]["content"].split(">", 1)[0].lstrip("<")
    assert tag in first[0]["content"]
    conversation.remember("20 leads", logic.Reply("ok", [{"nome": "Ana"}]))
    second = logic.build_messages("adicione cidade", conversation)
    assert [m["role"] for m in second] == ["system", "user", "assistant", "user"]
    assert "20 leads" in second[1]["content"] and "Ana" in second[2]["content"]


@pytest.mark.parametrize("prompt", ["", "   ", "x" * (logic.MAX_PROMPT_CHARS + 1)])
def test_rejects_bad_prompt(prompt):
    with pytest.raises(logic.FakeDataError):
        logic.build_messages(prompt, logic.Conversation())


@pytest.mark.parametrize(
    "data",
    [[], "x", {}, {"registros": "x"}, {"registros": [1]}, {"registros": [{}]}],
)
def test_rejects_unexpected_shape(data):
    with pytest.raises(logic.FakeDataError):
        logic.parse_reply(data)


def test_parse_limits_and_cleans():
    reply = logic.parse_reply({"registros": [{"a": "\ud800"}] * (logic.MAX_RECORDS + 5)})
    assert len(reply.records) == logic.MAX_RECORDS and "primeiros" in reply.message
    reply.records[0]["a"].encode("utf-8")


def test_history_is_bounded():
    records = [{"texto": "x" * 1000} for _ in range(300)]
    messages = logic.build_messages("mais", logic.Conversation("a", records))
    assert len(messages[2]["content"]) <= logic.MAX_HISTORY_CHARS


def test_csv_escapes_formulas_and_nested():
    records = [{"a": "=1+1", "b": {"c": 1}}, {"a": "-5", "d": None, "b": True}]
    rows = list(csv.reader(io.StringIO(logic.to_csv(records))))
    assert rows[0] == ["a", "b", "d"]
    assert rows[1] == ["'=1+1", '{"c": 1}', ""]
    assert rows[2] == ["-5", "true", ""]
    with pytest.raises(logic.FakeDataError):
        logic.export([], "csv")


def test_truncated_reply_has_hint():
    class Client:
        async def chat(self, messages, **kwargs):
            raise AIResponseError("A resposta foi cortada antes de terminar.")

    for client in (Client(), ChatOnly('{"registros": [', finish_reason="length")):
        with pytest.raises(logic.FakeDataError, match="menos registros"):
            asyncio.run(logic.generate(client, "m", []))


def test_generate_with_any_client():
    client = ChatOnly(REPLY, Usage(10, 5, 15))
    messages = logic.build_messages("2 leads", logic.Conversation())
    reply = asyncio.run(logic.generate(client, None, messages))
    assert client.calls == [(messages, None, True, {})]
    assert [r["nome"] for r in reply.records] == ["Ana Exemplo", "Bia Teste"]
    assert reply.message == "Dois leads." and reply.usage == Usage(10, 5, 15)


@pytest.mark.parametrize("content", ["{}", "[]", "null"])
def test_empty_json_keeps_the_message_of_the_tool(content):
    with pytest.raises(logic.FakeDataError, match="formato esperado"):
        asyncio.run(logic.generate(ChatOnly(content), None, []))


def test_other_ai_errors_pass_through():
    class Offline:
        async def chat(self, messages, **options):
            raise AIConnectionError("Sem conexão.")

    with pytest.raises(AIConnectionError, match="Sem conexão"):
        asyncio.run(logic.generate(Offline(), None, []))
    with pytest.raises(AIError, match="JSON válido"):
        asyncio.run(logic.generate(ChatOnly("não é json"), None, []))


def test_exported_json_can_be_loaded_again():
    records = [{"nome": "Ana", "tags": ["a", 1], "ativo": None}]
    assert logic.load_records(logic.export(records, "json").decode()) == records


@pytest.mark.parametrize(
    "text,expected",
    [
        ("nome;cidade", "JSON válido"),
        ('[{"a": NaN}]', "JSON válido"),
        ("[" * 100_000, "JSON válido"),
        ("[]", "lista de registros"),
        ('{"registros": []}', "lista de registros"),
        ('[{"a": 1}, {}]', "lista de registros"),
        (json.dumps([{"a": 1}] * (logic.MAX_RECORDS + 1)), "500"),
    ],
    ids=["csv", "nan", "profundo", "vazio", "objeto", "registro-vazio", "grande"],
)
def test_bad_previous_records(text, expected):
    with pytest.raises(logic.FakeDataError, match=expected):
        logic.load_records(text)
