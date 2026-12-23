import asyncio

import pytest

from .. import logic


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
        ctx = services.tool_context("tech_translator")
        page = services.registry.page_class("tech_translator")(ctx)
        qtbot.addWidget(page)
        return page

    return factory


def test_page_translates_only_on_click(loop, make_page, fake_deepseek):
    page = make_page()
    page.apply_params({"texto": "Roll back the deploy.", "direcao": "en-pt"})
    assert fake_deepseek.requests == []
    fake_deepseek.reply = "Faça o rollback do deploy."
    page.translate()
    loop.run_until_complete(asyncio.wait([page.task]))
    assert page.output.toPlainText() == "Faça o rollback do deploy."
    assert page.run_button.isEnabled()
    request = fake_deepseek.requests[0]
    assert request["model"] == "deepseek-flash" and "response_format" not in request
    assert "inglês para o português" in request["messages"][1]["content"]
    assert page.ctx.app.trash.count_pending() == 0


def test_page_without_key(make_page, fake_deepseek):
    page = make_page(key="")
    page.text.setPlainText("hello")
    page.translate()
    assert page.task is None and "chave" in page.status.text()
    assert fake_deepseek.requests == []


@pytest.mark.parametrize("status,reply,expected", [(429, "", "Limite"), (200, "  ", "vazia")])
def test_page_shows_api_errors(loop, make_page, fake_deepseek, status, reply, expected):
    page = make_page()
    fake_deepseek.status, fake_deepseek.reply = status, reply
    page.text.setPlainText("hello")
    page.translate()
    loop.run_until_complete(asyncio.wait([page.task]))
    assert expected in page.status.text() and page.run_button.isEnabled()
    assert page.text.toPlainText() == "hello"


def test_cancel(loop, make_page):
    page = make_page()
    page.text.setPlainText("hello")
    page.translate()
    page.cancel()
    loop.run_until_complete(asyncio.wait([page.task]))
    assert page.task.cancelled() and page.run_button.isEnabled()
    assert "Cancelado" in page.status.text()


def test_truncated_reply_warns(loop, make_page):
    page = make_page()
    page._done(logic.Translation("metade", truncated=True))
    assert "incompleta" in page.status.text()
