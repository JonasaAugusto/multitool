import asyncio
import json

import pytest

from featherbox.tools.proofreader import logic

REPLY = {
    "texto_corrigido": "# Título\n\nNós vamos à reunião.",
    "alteracoes": [
        {"original": "Nos", "correcao": "Nós", "motivo": "acento"},
        {"original": "igual", "correcao": "igual"},
        None,
    ],
    "observacoes": ["Confirme o horário."],
}
TEXT = "# Título\n\nNos vamos a reunião."


@pytest.fixture
def wait():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield lambda task: loop.run_until_complete(asyncio.wait([task]))
    asyncio.set_event_loop(None)
    loop.close()


def make_page(qtbot, make_services, fake, key="chave-de-teste"):
    services = make_services(deepseek_base_url=fake.url, deepseek_api_key=key)
    ctx = services.tool_context("proofreader")
    page = ctx.app.registry.page_class("proofreader")(ctx)
    qtbot.addWidget(page)
    return page


@pytest.mark.parametrize("text,goal", [("  \n", ""), ("x" * 12_001, ""), ("x", "y" * 301)])
def test_prepare_rejects(text, goal):
    with pytest.raises(logic.InputError):
        logic.prepare(text, goal)


def test_goal_is_optional():
    without = logic.prepare("oi").messages[1]["content"]
    assert "<objetivo-" not in without
    with_goal = logic.prepare("oi", "README").messages[1]["content"]
    assert "README" in with_goal


def test_parse_strips_markers_and_noise():
    request = logic.prepare(TEXT)
    data = {**REPLY, "texto_corrigido": f"<texto-{request.nonce}>\nok\n</texto-{request.nonce}>"}
    result = logic.parse(data, request)
    assert result.text == "ok" and len(result.changes) == 1


@pytest.mark.parametrize("data", [None, {}, {"texto_corrigido": 1}, {"texto_corrigido": " "}])
def test_parse_rejects(data):
    with pytest.raises(logic.ResponseError):
        logic.parse(data, logic.prepare("x"))


def test_unchanged_text_message():
    result = logic.parse({"texto_corrigido": "certo"}, logic.prepare("certo"))
    assert logic.render_changes(result) == "Nenhuma correção necessária."


def test_page(qtbot, make_services, fake_deepseek, wait):
    page = make_page(qtbot, make_services, fake_deepseek)
    fake_deepseek.reply = json.dumps(REPLY)
    page.apply_params({"texto": TEXT, "objetivo": "ata da reunião"})
    assert not fake_deepseek.requests
    wait(page.correct())
    sent = fake_deepseek.requests[0]
    assert sent["model"] == "deepseek-flash"
    assert "ata da reunião" in sent["messages"][1]["content"]
    assert page.output.toPlainText() == REPLY["texto_corrigido"]
    assert "Confirme o horário." in page.changes.toPlainText()
    assert not page.output.isReadOnly() and not page.result_card.isHidden()


@pytest.mark.parametrize(
    "key,status,reply,expected",
    [("", 200, "{}", "chave"), ("k", 429, "{}", "Limite"), ("k", 200, "x", "JSON")],
)
def test_page_errors(qtbot, make_services, fake_deepseek, wait, key, status, reply, expected):
    page = make_page(qtbot, make_services, fake_deepseek, key)
    fake_deepseek.status, fake_deepseek.reply = status, reply
    page.input.setPlainText(TEXT)
    wait(page.correct())
    assert expected in page.status.text()
    assert page.run_button.isEnabled() and page.result_card.isHidden()
