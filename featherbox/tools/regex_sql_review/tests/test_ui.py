import asyncio

import pytest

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
        ctx = services.tool_context("regex_sql_review")
        page = services.registry.page_class("regex_sql_review")(ctx)
        qtbot.addWidget(page)
        return page

    return factory


def test_page_uses_pro_model(loop, make_page, fake_deepseek):
    page = make_page()
    page.apply_params({"texto": "DELETE FROM pedidos", "tipo": "sql", "dialeto": "SQLite"})
    assert fake_deepseek.requests == []
    fake_deepseek.reply = REPLY
    page.review()
    loop.run_until_complete(asyncio.wait([page.task]))
    request = fake_deepseek.requests[0]
    assert request["model"] == "deepseek-v4-pro" and request["reasoning_effort"] == "high"
    assert "SQLite" in request["messages"][1]["content"]
    assert "sem WHERE" in page.output.toPlainText()
    assert page.suggestion.toPlainText().endswith(":id")
    assert "alta" in page.status.text() and page.run_button.isEnabled()


def test_page_without_key(make_page, fake_deepseek):
    page = make_page(key="")
    page.code.setPlainText("a+")
    page.review()
    assert page.task is None and "chave" in page.status.text()
    assert fake_deepseek.requests == []


@pytest.mark.parametrize(
    "status,reply,expected",
    [(402, "", "Saldo"), (200, "{quebrado", "JSON"), (200, "{}", "formato esperado")],
)
def test_page_errors(loop, make_page, fake_deepseek, status, reply, expected):
    page = make_page()
    fake_deepseek.status, fake_deepseek.reply = status, reply
    page.code.setPlainText("a+")
    page.review()
    loop.run_until_complete(asyncio.wait([page.task]))
    assert expected in page.status.text()
    assert not page.output.toPlainText() and page.run_button.isEnabled()
