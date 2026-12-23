import asyncio

import pytest

from featherbox.ui import dialogs

from .test_logic import REPLY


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
