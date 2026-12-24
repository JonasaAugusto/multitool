import asyncio

import pytest

from featherbox.ui import dialogs

from .test_logic import FIELDS, REPLY, answer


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


def test_page_chat_export_and_save(loop, make_page, fake_deepseek, tmp_path, monkeypatch):
    page = make_page()
    page.apply_params({"cenario": "2 leads", "formato": "csv"})
    assert fake_deepseek.requests == []  # nada é enviado sem clique
    fake_deepseek.reply = REPLY
    page.send()
    assert not page.send_button.isEnabled()
    finish(loop, page)
    names = [record["nome"] for record in page.conversation.records]
    assert len(names) == 2 and all(name in page.transcript.toPlainText() for name in names)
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
    assert names[1] in target.read_text("utf-8-sig")

    page.reset()
    assert not page.transcript.toPlainText() and not page.export_button.isEnabled()


def test_page_shows_the_first_records_and_exports_all(loop, make_page, fake_deepseek):
    page = make_page()
    fake_deepseek.reply = answer(quantidade=1000)
    page.prompt.setPlainText("1000 clientes")
    page.send()
    finish(loop, page)
    text = page.transcript.toPlainText()
    assert page.status.text() == "1.000 registro(s)." and page.status.property("level") == "ok"
    assert text.count('"email"') == 20 and "20 primeiros de 1.000" in text
    before = page.conversation.records

    fake_deepseek.reply = answer(FIELDS[:3], quantidade=900)
    page.prompt.setPlainText("900 e sem valor")
    page.send()
    finish(loop, page)
    sent = str(fake_deepseek.requests[1]["messages"])
    assert not any(record["email"] in sent for record in before)
    assert [r["email"] for r in page.conversation.records] == [r["email"] for r in before[:900]]
    assert "100 registros do conjunto anterior ficaram de fora" in page.status.text()
    assert page.status.property("level") == "warn"
    assert "Aviso: Colunas que saíram: valor." in page.transcript.toPlainText()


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
