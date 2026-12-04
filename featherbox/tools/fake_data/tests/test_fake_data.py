import asyncio
import csv
import io
import json

import pytest

from featherbox.services.deepseek import DeepSeekError
from featherbox.tools.fake_data import logic
from featherbox.ui import dialogs

REPLY = json.dumps(
    {"mensagem": "Dois leads.", "registros": [{"nome": "Ana Exemplo"}, {"nome": "Bia Teste"}]}
)


@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    loop.close()
    asyncio.set_event_loop(None)


@pytest.fixture
def make_page(qtbot, make_services, fake_deepseek):
    def factory(key: str = "chave-de-teste"):
        services = make_services(deepseek_base_url=fake_deepseek.url, deepseek_api_key=key)
        ctx = services.tool_context("fake_data")
        page = services.registry.page_class("fake_data")(ctx)
        qtbot.addWidget(page)
        return page

    return factory


def finish(loop, page):
    loop.run_until_complete(asyncio.wait([page.task]))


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


def test_page_chat_export_and_save(loop, make_page, fake_deepseek, tmp_path, monkeypatch):
    page = make_page()
    page.apply_params({"cenario": "2 leads", "formato": "csv"})
    assert fake_deepseek.requests == []  # nada é enviado sem clique
    fake_deepseek.reply = REPLY
    page.send()
    assert not page.send_button.isEnabled()
    finish(loop, page)
    assert "Ana Exemplo" in page.transcript.toPlainText()
    assert page.send_button.isEnabled() and not page.prompt.toPlainText()
    request = fake_deepseek.requests[0]
    assert request["model"] == "deepseek-flash"
    assert request["response_format"] == {"type": "json_object"}

    assert page.ctx.app.trash.count_pending() == 0
    page.export_file()
    assert page.ctx.app.trash.count_pending() == 1
    target = tmp_path / "saida" / "dados.csv"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    assert page.save_button.save() == target
    assert "Bia Teste" in target.read_text("utf-8-sig")

    page.reset()
    assert not page.transcript.toPlainText() and not page.export_button.isEnabled()


def test_page_without_key_sends_nothing(make_page, fake_deepseek):
    page = make_page(key="")
    page.prompt.setPlainText("2 leads")
    page.send()
    assert page.task is None and fake_deepseek.requests == []
    assert "chave" in page.status.text()


@pytest.mark.parametrize(
    "status,reply,expected",
    [(500, "", "erro 500"), (200, "não é json", "JSON válido"), (200, "[1]", "formato esperado")],
)
def test_page_errors_keep_prompt(loop, make_page, fake_deepseek, status, reply, expected):
    page = make_page()
    fake_deepseek.status, fake_deepseek.reply = status, reply
    page.prompt.setPlainText("2 leads")
    page.send()
    finish(loop, page)
    assert expected in page.status.text()
    assert page.prompt.toPlainText() == "2 leads" and page.send_button.isEnabled()
    assert not page.conversation.records


def test_truncated_reply_has_hint():
    class Client:
        async def chat_json(self, messages, **kwargs):
            raise DeepSeekError("A resposta foi cortada antes de terminar.")

    with pytest.raises(logic.FakeDataError, match="menos registros"):
        asyncio.run(logic.generate(Client(), "m", []))
