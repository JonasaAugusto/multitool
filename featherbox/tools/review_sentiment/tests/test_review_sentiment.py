import asyncio
import json

import pytest

from featherbox.tools.review_sentiment import logic

TEXT = "Entrega rápida\nProduto quebrou\nEntrega no prazo"
REPLY = {
    "resumo": "Entrega agrada.",
    "classificacao": {"1": "positivo", "2": "Negativo", "3": "positivo", "9": "positivo"},
    "positivos": [{"tema": "Entrega", "ids": [1, 3, 3, 9]}],
    "negativos": [{"tema": "Qualidade", "ids": [2]}, {"tema": "Inventado", "ids": [50]}],
    "sugestoes": ["Revisar embalagem"],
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
    ctx = services.tool_context("review_sentiment")
    page = ctx.app.registry.page_class("review_sentiment")(ctx)
    qtbot.addWidget(page)
    return page


def test_split():
    assert logic.split_reviews("a\r\nb\n") == ["a", "b"]
    assert logic.split_reviews("a\ncontinua\n\n\nb") == ["a continua", "b"]


@pytest.mark.parametrize("text", ["", " \n ", "a\n" * 151, "a" * 20_001])
def test_prepare_rejects(text):
    with pytest.raises(logic.InputError):
        logic.prepare(text)


def test_counts_come_from_cited_ids():
    report = logic.parse(REPLY, tuple(logic.split_reviews(TEXT)))
    assert report.counts == {"positivo": 2, "neutro": 0, "negativo": 1}
    assert report.positives[0].ids == (1, 3)
    assert [t.name for t in report.negatives] == ["Qualidade"]
    assert "Entrega (2 menção(ões))" in logic.render(report)


@pytest.mark.parametrize("data", [[], {}, {"classificacao": {}}, {"classificacao": {"1": 5}}])
def test_parse_rejects(data):
    with pytest.raises(logic.ResponseError):
        logic.parse(data, ("a",))


def test_page(qtbot, make_services, fake_deepseek, wait):
    page = make_page(qtbot, make_services, fake_deepseek)
    fake_deepseek.reply = json.dumps(REPLY)
    page.apply_params({"reviews": TEXT})
    assert "3 comentário" in page.counter.text() and not fake_deepseek.requests
    wait(page.analyze())
    assert fake_deepseek.requests[0]["model"] == "deepseek-flash"
    assert "Revisar embalagem" in page.output.toPlainText()
    assert not page.result_card.isHidden()


@pytest.mark.parametrize(
    "key,status,reply,expected",
    [("", 200, "{}", "chave"), ("k", 500, "{}", "500"), ("k", 200, "x", "JSON")],
)
def test_page_errors(qtbot, make_services, fake_deepseek, wait, key, status, reply, expected):
    page = make_page(qtbot, make_services, fake_deepseek, key)
    fake_deepseek.status, fake_deepseek.reply = status, reply
    page.input.setPlainText(TEXT)
    wait(page.analyze())
    assert expected in page.status.text()
    assert page.run_button.isEnabled() and page.result_card.isHidden()
