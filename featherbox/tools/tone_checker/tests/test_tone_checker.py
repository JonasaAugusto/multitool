import asyncio
import json

import pytest

from featherbox.tools.tone_checker import logic

REPLY = {
    "tom": "agressivo",
    "explicacao": "Há cobrança direta.",
    "pontos": [{"trecho": "de novo", "problema": "soa como bronca", "sugestao": "remover"}, 3],
    "reescrita": "Oi! Consegue me mandar o relatório?",
}


@pytest.fixture
def wait():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield lambda task: loop.run_until_complete(asyncio.wait([task]))
    asyncio.set_event_loop(None)
    loop.close()


def make_page(qtbot, services):
    ctx = services.tool_context("tone_checker")
    page = ctx.app.registry.page_class("tone_checker")(ctx)
    qtbot.addWidget(page)
    return page


def fake_services(make_services, fake, key="chave-de-teste"):
    return make_services(deepseek_base_url=fake.url, deepseek_api_key=key)


def test_style_only_leaves_on_rewrite():
    analyze = logic.prepare("oi", style="meu jeito secreto")
    rewrite = logic.prepare("oi", style="meu jeito secreto", rewrite=True)
    assert "meu jeito" not in analyze.messages[1]["content"]
    assert f"<estilo-{rewrite.nonce}>\nmeu jeito" in rewrite.messages[1]["content"]
    assert "JSON" in rewrite.messages[0]["content"]


@pytest.mark.parametrize(
    "kwargs",
    [{"text": " "}, {"text": "x" * 8001}, {"text": "x", "style": "y" * 8001, "rewrite": True}],
)
def test_prepare_rejects(kwargs):
    with pytest.raises(logic.InputError):
        logic.prepare(**kwargs)


@pytest.mark.parametrize(
    "data",
    [None, {}, {"tom": "furioso"}, {"tom": "ok", "reescrita": ""}],
)
def test_parse_rejects(data):
    with pytest.raises(logic.ResponseError):
        logic.parse(data, logic.prepare("oi", rewrite=True))


def test_style_is_saved_only_on_click_and_can_be_forgotten(qtbot, make_services):
    services = make_services()
    confirmed = []
    services.hub.config_confirmed.subscribe(lambda: confirmed.append(1))
    page = make_page(qtbot, services)
    page.style_box.setPlainText("Fala! Tudo certo?")
    assert services.tool_context("tone_checker").data.get("estilo") is None
    page.save_style()
    assert make_page(qtbot, services).style_box.toPlainText() == "Fala! Tudo certo?"
    page.forget_style()
    assert services.tool_context("tone_checker").data.get("estilo") is None
    assert len(confirmed) == 2


@pytest.mark.parametrize("rewrite", [False, True])
def test_page_shows_editable_result(qtbot, make_services, fake_deepseek, wait, rewrite):
    page = make_page(qtbot, fake_services(make_services, fake_deepseek))
    fake_deepseek.reply = json.dumps(REPLY)
    page.apply_params({"texto": "Manda o relatório de novo.", "contexto": "colega"})
    assert not fake_deepseek.requests
    wait(page.run(rewrite))
    assert fake_deepseek.requests[0]["model"] == "deepseek-flash"
    assert "agressivo" in page.verdict.text()
    assert "soa como bronca" in page.analysis.text()
    expected = REPLY["reescrita"] if rewrite else "Manda o relatório de novo."
    assert page.editor.toPlainText() == expected
    assert not page.editor.isReadOnly() and not page.result_card.isHidden()


@pytest.mark.parametrize(
    "key,status,reply,expected",
    [("", 200, "{}", "chave"), ("k", 429, "{}", "Limite"), ("k", 200, "oops", "JSON")],
)
def test_page_errors(qtbot, make_services, fake_deepseek, wait, key, status, reply, expected):
    page = make_page(qtbot, fake_services(make_services, fake_deepseek, key))
    fake_deepseek.status, fake_deepseek.reply = status, reply
    page.message.setPlainText("oi")
    wait(page.run(False))
    assert expected in page.status.text()
    assert page.check_button.isEnabled() and page.result_card.isHidden()
