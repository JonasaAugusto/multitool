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
        ctx = services.tool_context("prompt_assistant")
        page = services.registry.page_class("prompt_assistant")(ctx)
        qtbot.addWidget(page)
        return page

    return factory


def test_page_creates_prompt(loop, make_page, fake_deepseek):
    page = make_page()
    page.apply_params({"pedido": "revisar README", "destino": "codigo", "idioma": "en"})
    assert fake_deepseek.requests == [] and page.target.currentData() == "codigo"
    fake_deepseek.reply = REPLY
    page.improve()
    loop.run_until_complete(asyncio.wait([page.task]))
    assert page.output.toPlainText().startswith("Você é revisor")
    assert "• papel" in page.notes.text() and "informe" not in page.notes.text()
    assert fake_deepseek.requests[0]["model"] == "deepseek-flash"
    assert page.run_button.isEnabled()


def test_page_without_key(make_page, fake_deepseek):
    page = make_page(key="")
    page.request.setPlainText("algo")
    page.improve()
    assert page.task is None and "chave" in page.status.text()
    assert fake_deepseek.requests == []


@pytest.mark.parametrize(
    "status,reply,expected", [(401, "", "inválida"), (200, "nada", "JSON"), (200, "{}", "formato")]
)
def test_page_errors_keep_previous_output(loop, make_page, fake_deepseek, status, reply, expected):
    page = make_page()
    page.output.setPlainText("anterior")
    fake_deepseek.status, fake_deepseek.reply = status, reply
    page.request.setPlainText("algo")
    page.improve()
    loop.run_until_complete(asyncio.wait([page.task]))
    assert expected in page.status.text()
    assert page.output.toPlainText() == "anterior" and page.run_button.isEnabled()
