import asyncio
import json

import pytest
from PySide6.QtWidgets import QLabel

from .test_logic import CODE, REPLY


@pytest.fixture
def wait():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield lambda task: loop.run_until_complete(asyncio.wait([task]))
    asyncio.set_event_loop(None)
    loop.close()


def make_page(qtbot, make_services, fake, key="chave-de-teste"):
    services = make_services(deepseek_base_url=fake.url, deepseek_api_key=key)
    ctx = services.tool_context("code_explainer")
    page = ctx.app.registry.page_class("code_explainer")(ctx)
    qtbot.addWidget(page)
    return page


def test_page_explains_with_pro_model(qtbot, make_services, fake_deepseek, wait):
    page = make_page(qtbot, make_services, fake_deepseek)
    fake_deepseek.reply = json.dumps(REPLY)
    page.apply_params({"codigo": CODE, "linguagem": "Python"})
    assert not fake_deepseek.requests  # nada é enviado sem clique
    wait(page.explain())
    assert fake_deepseek.requests[0]["model"] == "deepseek-v4-pro"
    text = page.output.toPlainText()
    assert "4 |     print(x)" in text and "Imprime se verdadeiro." in text
    assert page.run_button.isEnabled() and not page.result_card.isHidden()


@pytest.mark.parametrize(
    "key,status,reply,expected",
    [
        ("", 200, "{}", "chave"),
        ("chave-de-teste", 401, "{}", "inválida"),
        ("chave-de-teste", 200, "isto não é json", "JSON"),
        ("chave-de-teste", 200, "[1]", "formato"),
    ],
)
def test_page_errors(qtbot, make_services, fake_deepseek, wait, key, status, reply, expected):
    page = make_page(qtbot, make_services, fake_deepseek, key)
    fake_deepseek.status, fake_deepseek.reply = status, reply
    page.code.setPlainText(CODE)
    wait(page.explain())
    assert expected in page.status.text()
    assert page.run_button.isEnabled() and page.result_card.isHidden()


def test_page_empty_input_sends_nothing(qtbot, make_services, fake_deepseek):
    page = make_page(qtbot, make_services, fake_deepseek)
    assert page.explain() is None
    assert "Cole" in page.status.text() and not fake_deepseek.requests


def test_page_shows_privacy_and_tokens(qtbot, make_services, fake_deepseek, wait):
    page = make_page(qtbot, make_services, fake_deepseek)
    assert any("DeepSeek" in label.text() for label in page.ai.findChildren(QLabel))
    fake_deepseek.reply = json.dumps(REPLY)
    page.code.setPlainText(CODE)
    wait(page.explain())
    assert page.ai.usage.text() == "Tokens usados: total 1" and not page.ai.usage.isHidden()
    assert page.ai.cancel_button.isHidden()


@pytest.mark.parametrize("stop", ["cancel_button", "shutdown"])
def test_page_cancels_the_request(qtbot, make_services, fake_deepseek, wait, monkeypatch, stop):
    page = make_page(qtbot, make_services, fake_deepseek)
    started = []

    async def slow(*_args, **_options):
        started.append(1)
        await asyncio.Event().wait()

    monkeypatch.setattr(page.ctx.ai, "chat", slow)
    page.code.setPlainText(CODE)
    task = page.explain()
    wait(asyncio.get_event_loop().create_task(asyncio.sleep(0.01)))
    assert started and page.explain() is None
    if stop == "shutdown":
        page.shutdown()
    else:
        page.ai.cancel_button.click()
        assert page.run_button.isEnabled() and "Cancelado" in page.status.text()
    wait(task)
    assert task.cancelled() and page.result_card.isHidden() and len(started) == 1
