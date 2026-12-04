import asyncio
import json

import pytest

from featherbox.tools.pitch_outline import logic

REPLY = {
    "titulo": "Caixa de ferramentas",
    "gancho": "Dez apps em um.",
    "slides": [
        {"titulo": "Problema", "objetivo": "Mostrar a dor", "topicos": ["muitos apps", 7]},
        {"objetivo": "sem título"},
    ],
    "dicas": ["Mostre uma demo"],
}


@pytest.fixture
def wait():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield lambda task: loop.run_until_complete(asyncio.wait([task]))
    asyncio.set_event_loop(None)
    loop.close()


def make_page(qtbot, make_services, fake, key="chave-de-teste"):
    services = make_services(deepseek_base_url=fake.url, deepseek_api_key=key)
    ctx = services.tool_context("pitch_outline")
    page = ctx.app.registry.page_class("pitch_outline")(ctx)
    qtbot.addWidget(page)
    return page


@pytest.mark.parametrize(
    "kwargs",
    [
        {"description": " "},
        {"description": "x" * 8001},
        {"description": "x", "minutes": 0},
        {"description": "x", "minutes": 91},
    ],
)
def test_prepare_rejects(kwargs):
    with pytest.raises(logic.InputError):
        logic.prepare(**kwargs)


def test_markdown():
    text = logic.to_markdown(logic.parse(REPLY))
    assert text.startswith("# Caixa de ferramentas")
    assert "## 1. Problema" in text and "- muitos apps" in text and "sem título" not in text


@pytest.mark.parametrize("data", [None, {}, {"slides": []}, {"slides": [{"titulo": ""}]}])
def test_parse_rejects(data):
    with pytest.raises(logic.ResponseError):
        logic.parse(data)


def test_page(qtbot, make_services, fake_deepseek, wait):
    page = make_page(qtbot, make_services, fake_deepseek)
    fake_deepseek.reply = json.dumps(REPLY)
    page.apply_params({"descricao": "Um app", "publico": "Clientes", "minutos": 5})
    assert not fake_deepseek.requests
    wait(page.generate())
    sent = fake_deepseek.requests[0]
    assert sent["model"] == "deepseek-flash"
    assert "5 minuto" in sent["messages"][0]["content"]
    assert "Clientes" in sent["messages"][1]["content"]
    assert "## 1. Problema" in page.output.toPlainText()
    assert not page.output.isReadOnly() and not page.result_card.isHidden()


@pytest.mark.parametrize(
    "key,status,reply,expected",
    [("", 200, "{}", "chave"), ("k", 401, "{}", "inválida"), ("k", 200, "x", "JSON")],
)
def test_page_errors(qtbot, make_services, fake_deepseek, wait, key, status, reply, expected):
    page = make_page(qtbot, make_services, fake_deepseek, key)
    fake_deepseek.status, fake_deepseek.reply = status, reply
    page.description.setPlainText("Um app")
    wait(page.generate())
    assert expected in page.status.text()
    assert page.run_button.isEnabled() and page.result_card.isHidden()
