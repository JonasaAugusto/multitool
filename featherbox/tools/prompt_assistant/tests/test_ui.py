import asyncio
import json

import pytest

from .. import ui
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


# -- ciclos e versões ----------------------------------------------------------
def answer(prompt, questions=()):
    return json.dumps({"prompt": prompt, "melhorias": ["x"], "perguntas": list(questions)})


@pytest.fixture
def cycle(page, fake_deepseek, wait):
    """Um ciclo completo: com ``adjustment``, ajusta; sem ele, cria."""

    def go(prompt, adjustment=None, questions=()):
        fake_deepseek.reply = answer(prompt, questions)
        if adjustment is None:
            page.request.setPlainText("quero um prompt")
            page.improve()
        else:
            page.adjustment.setPlainText(adjustment)
            page.adjust_button.click()
        wait(page.ai.send_now())

    return go


def prompts(page):
    return [version.prompt for version in page.history.items]


def test_each_adjustment_is_one_request_with_its_own_preview(page, cycle, fake_deepseek, wait):
    cycle("Um.")
    fake_deepseek.reply = answer("Dois.")
    page.adjustment.setPlainText(f"assine com {EMAIL}")
    page.adjust_button.click()
    assert len(fake_deepseek.requests) == 1  # só a criação: o ajuste ainda espera o clique
    shown = [page.ai.instructions.toPlainText(), page.ai.preview.toPlainText()]
    assert "\nUm.\n" in shown[1] and "[[EMAIL-" in shown[1] and EMAIL not in shown[1]
    wait(page.ai.send_now())
    assert [m["content"] for m in fake_deepseek.requests[1]["messages"]] == shown
    assert len(fake_deepseek.requests) == 2 and prompts(page) == ["Um.", "Dois."]
    assert page.history.get(2).request == f"assine com {EMAIL}"
    assert page.adjustment.toPlainText() == "" and "2 tokens em 2 respostas" in page.total.text()


def test_going_back_sends_nothing_and_keeps_the_newer_ones(page, cycle, fake_deepseek):
    cycle("Um.")
    cycle("Dois.", "a")
    page.versions.setCurrentRow(0)
    assert page.output.toPlainText() == "Um." and prompts(page) == ["Um.", "Dois."]
    page.versions.setCurrentRow(1)
    assert page.output.toPlainText() == "Dois." and len(fake_deepseek.requests) == 2
    page.versions.setCurrentRow(0)
    cycle("Três.", "b")
    assert "\nUm.\n" in fake_deepseek.requests[2]["messages"][1]["content"]
    assert prompts(page) == ["Um.", "Dois.", "Três."]


def test_hand_edit_becomes_a_version_before_switching_or_adjusting(page, cycle, fake_deepseek):
    cycle("Um.")
    cycle("Dois.", "a")
    page.output.setPlainText("Dois, editado.")
    page.versions.setCurrentRow(0)
    assert page.output.toPlainText() == "Um."
    assert prompts(page) == ["Um.", "Dois.", "Dois, editado."]
    page.output.setPlainText("Um, editado.")
    cycle("Fim.", "b")
    assert "\nUm, editado.\n" in fake_deepseek.requests[2]["messages"][1]["content"]
    assert prompts(page)[3:] == ["Um, editado.", "Fim."]
    assert page.history.get(4).origin == "edição" and page.versions.count() == 5


def test_own_prompt_can_be_adjusted_without_creating_one(page, cycle):
    page.output.setPlainText("Meu prompt.")
    cycle("Meu prompt curto.", "mais curto")
    assert prompts(page) == ["Meu prompt.", "Meu prompt curto."]


def test_answers_go_along_and_come_back_after_an_error(page, cycle, fake_deepseek, wait):
    cycle("Um.", questions=["Qual o tom?", "Para quem?"])
    page.questions.fields["Qual o tom?"].setText("formal")
    fake_deepseek.status = 500
    page.adjust()
    wait(page.ai.send_now())
    assert page.ai.status.property("level") == "error" and page.adjust_button.isEnabled()
    assert prompts(page) == ["Um."] and page.output.toPlainText() == "Um."
    assert page.questions.fields["Qual o tom?"].text() == "formal"
    sent = len(fake_deepseek.requests)
    fake_deepseek.status = 200
    cycle("Dois.", "")
    text = fake_deepseek.requests[-1]["messages"][1]["content"]
    assert "Pergunta: Qual o tom?\nResposta: formal" in text and "Para quem?" not in text
    assert sent == 2 and len(fake_deepseek.requests) == 3 and page.questions.isHidden()


def test_same_prompt_back_creates_no_version(page, cycle):
    cycle("Um.")
    cycle("Um.", "revise")
    assert prompts(page) == ["Um."] and "Nada mudou" in page.ai.status.text()
    assert page.adjustment.toPlainText() == "revise"


def test_lost_placeholder_is_shown_with_its_version(page, cycle):
    cycle("Escreva para [público-alvo].")
    assert page.alerts.isHidden() and "[público-alvo]" in page.notes.text()
    cycle("Escreva para alguém.", "mude o tom")
    assert "[público-alvo]" in page.alerts.text() and not page.alerts.isHidden()
    page.versions.setCurrentRow(0)
    assert page.alerts.isHidden()


def test_oldest_version_leaves_the_list(page, cycle):
    cycle("0")
    for number in range(1, 31):
        page.output.setPlainText(str(number))
        page._keep_edit()
    assert page.versions.count() == 30 and "saíram: 1" in page.dropped.text()
    page.output.setPlainText("editado")
    page.versions.setCurrentRow(0)  # a mais antiga: escolhida, não pode ser a que sai
    assert page.output.toPlainText() == "1" and page.versions.currentRow() == 0
    assert prompts(page)[0] == "1" and prompts(page)[-1] == "editado"


def test_cancelling_keeps_everything(page, cycle, fake_deepseek, wait):
    cycle("Um.")
    page.adjustment.setPlainText("mais curto")
    page.adjust()
    task = page.ai.send_now()
    page.ai.cancel_button.click()
    wait(task)
    assert prompts(page) == ["Um."] and page.adjustment.toPlainText() == "mais curto"
    assert page.adjust_button.isEnabled()


def test_starting_over_asks_first(page, cycle, monkeypatch):
    asked = []
    monkeypatch.setattr(ui, "confirm", lambda *args: asked.append(args) or len(asked) > 1)
    cycle("Um.")
    page.restart_button.click()
    assert prompts(page) == ["Um."] and page.output.toPlainText() == "Um."
    page.restart_button.click()
    assert prompts(page) == [] and page.output.toPlainText() == "" and len(asked) == 2
    page.restart_button.click()
    assert len(asked) == 2 and page.versions_card.isHidden() and "1 token" in page.total.text()


# -- comparação ----------------------------------------------------------------
def changed_parts(box):
    """Os trechos destacados da caixa e se estão riscados e sublinhados."""
    found, block = [], box.document().begin()
    while block.isValid():
        for item in block:
            part = item.fragment()
            style = part.charFormat()
            if style.fontStrikeOut() or style.fontUnderline():
                found.append((part.text(), style.fontStrikeOut(), style.fontUnderline()))
        block = block.next()
    return found


def test_comparison_shows_what_left_and_what_came_without_ai(page, cycle, fake_deepseek, wait):
    cycle("Use dois exemplos.")
    assert page.comparison.isHidden()
    cycle("Use três exemplos.", "a")
    cycle("Use três casos.", "b")
    view = page.comparison
    assert (view.old.currentData(), view.new.currentData()) == (2, 3)
    view.old.setCurrentIndex(0)
    view.button.click()
    wait(view.task)
    assert view.before.toPlainText() == "Use dois exemplos." and view.before.isReadOnly()
    assert view.after.toPlainText() == "Use três casos."
    assert changed_parts(view.before) == [("dois", True, False), ("exemplos", True, False)]
    assert changed_parts(view.after) == [("três", False, True), ("casos", False, True)]
    assert "retirado “dois”; incluído “três”" in view.words.toPlainText()
    assert "não diz qual versão funciona melhor" in view.words.toPlainText()
    view.old.setCurrentIndex(1)
    assert view.result.isHidden() and len(fake_deepseek.requests) == 3


def test_text_above_the_limit_is_told(page, wait):
    for text in ("a", "x" * 100_001):
        page.output.setPlainText(text)
        page._keep_edit()
    page.comparison.compare()
    wait(page.comparison.task)
    assert "grande demais" in page.comparison.status.text() and page.comparison.result.isHidden()
    assert page.comparison.button.isEnabled()


def test_old_comparison_does_not_appear_after_the_choice_changed(page, cycle, wait):
    cycle("Um.")
    cycle("Dois.", "a")
    page.comparison.compare()
    task = page.comparison.task
    page.comparison.old.setCurrentIndex(1)
    wait(task)
    assert page.comparison.result.isHidden() and page.comparison.button.isEnabled()


@pytest.mark.parametrize("style", ["fluent", "material"])
@pytest.mark.parametrize("mode", ["light", "dark"])
def test_highlight_can_be_read(style, mode):
    def light(color):
        parts = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        red, green, blue = (
            c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in parts
        )
        return 0.2126 * red + 0.7152 * green + 0.0722 * blue

    palette = ui.theme.palette_for(style, mode)
    for background in (palette.danger, palette.accent):
        low, high = sorted((light(background), light(palette.accent_text)))
        assert (high + 0.05) / (low + 0.05) >= 4.5
