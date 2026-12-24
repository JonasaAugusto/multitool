import asyncio

import pytest

from .test_logic import EMAIL, REPLY


@pytest.fixture
def wait():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield lambda task: loop.run_until_complete(asyncio.wait([task]))
    asyncio.set_event_loop(None)
    loop.close()


@pytest.fixture
def make_page(qtbot, make_services, fake_deepseek):
    def factory(key: str = "chave-de-teste"):
        services = make_services(deepseek_base_url=fake_deepseek.url, deepseek_api_key=key)
        ctx = services.tool_context("prompt_assistant")
        page = services.registry.page_class("prompt_assistant")(ctx)
        qtbot.addWidget(page)
        return page

    return factory


@pytest.fixture
def page(make_page):
    return make_page()


def test_page_creates_prompt_only_after_the_second_click(page, fake_deepseek, wait):
    page.apply_params({"pedido": "revisar README", "destino": "codigo", "idioma": "en"})
    fake_deepseek.reply = REPLY
    page.ai.run_button.click()
    assert not page.ai.preview_box.isHidden() and fake_deepseek.requests == []
    wait(page.ai.send_now())
    assert page.ai.send_now() is None and len(fake_deepseek.requests) == 1
    assert page.output.toPlainText().startswith("Você é revisor")
    assert "• papel" in page.notes.text() and "informe" not in page.notes.text()
    assert fake_deepseek.requests[0]["model"] == "deepseek-flash"
    assert page.ai.run_button.isEnabled()


def test_what_is_sent_equals_the_preview(page, fake_deepseek, wait):
    fake_deepseek.reply = REPLY
    page.request.setPlainText(f"resposta para {EMAIL}")
    page.improve()
    shown = [page.ai.instructions.toPlainText(), page.ai.preview.toPlainText()]
    assert EMAIL not in shown[1] and "[[EMAIL-" in shown[1]
    wait(page.ai.send_now())
    assert [m["content"] for m in fake_deepseek.requests[0]["messages"]] == shown


def test_any_change_in_the_input_closes_the_preview(page, fake_deepseek):
    page.request.setPlainText("algo")
    for change in (
        lambda: page.request.setPlainText("outro"),
        lambda: page.target.setCurrentIndex(1),
        lambda: page.language.setCurrentIndex(1),
        lambda: page.ai.mask_box.setChecked(False),
    ):
        page.improve()
        assert not page.ai.preview_box.isHidden()
        change()
        assert page.ai.preview_box.isHidden() and page.ai.send_now() is None
    assert fake_deepseek.requests == []


def test_page_without_key(make_page, fake_deepseek):
    page = make_page(key="")
    page.request.setPlainText("algo")
    page.improve()
    assert page.ai.preview_box.isHidden() and "chave" in page.ai.status.text()
    assert fake_deepseek.requests == []


@pytest.mark.parametrize(
    "status,reply,expected", [(401, "", "inválida"), (200, "nada", "JSON"), (200, "{}", "formato")]
)
def test_page_errors_keep_previous_output(page, fake_deepseek, wait, status, reply, expected):
    page.output.setPlainText("anterior")
    fake_deepseek.status, fake_deepseek.reply = status, reply
    page.request.setPlainText("algo")
    page.improve()
    wait(page.ai.send_now())
    assert expected in page.ai.status.text()
    assert page.output.toPlainText() == "anterior" and page.ai.run_button.isEnabled()
