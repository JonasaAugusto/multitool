import asyncio
import json

import pytest

from featherbox.ui import dialogs

from .test_logic import REPLY

MAIL = "ana" + "@exemplo.com"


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


@pytest.fixture
def page(qtbot, make_services, fake_deepseek):
    fake_deepseek.reply = json.dumps(REPLY)
    return make_page(qtbot, make_services, fake_deepseek)


@pytest.fixture
def ready(page, wait):
    page.description.setPlainText("Um app")
    page.generate()
    wait(page.ai.send_now())
    return page


def test_page(page, fake_deepseek, wait):
    page.apply_params({"descricao": "Um app", "publico": "Clientes", "minutos": 5})
    page.generate()
    assert not fake_deepseek.requests  # só a prévia
    wait(page.ai.send_now())
    (sent,) = fake_deepseek.requests
    assert sent["model"] == "deepseek-flash"
    assert "5 minuto" in sent["messages"][0]["content"]
    assert "Clientes" in sent["messages"][1]["content"]
    assert "## 1. Problema" in page.output.toPlainText()
    assert not page.output.isReadOnly() and not page.result_card.isHidden()


@pytest.mark.parametrize("personal", [True, False])
def test_what_is_sent_equals_the_preview(page, fake_deepseek, wait, personal):
    page.ai.mask_box.setChecked(personal)
    page.description.setPlainText(f"App 👋🏽 de {MAIL}\n\tsenha: " + "Xk9" + "!segredo77")
    page.generate()
    shown, instructions = page.ai.preview.toPlainText(), page.ai.instructions.toPlainText()
    wait(page.ai.send_now())
    (request,) = fake_deepseek.requests
    system, user = request["messages"]
    assert (user["content"], system["content"]) == (shown, instructions)
    assert (MAIL in shown) is not personal and "segredo77" not in shown


@pytest.mark.parametrize("field", ["description", "audience", "minutes", "mask"])
def test_changing_the_input_closes_the_preview(page, fake_deepseek, field):
    page.description.setPlainText("Um app")
    page.generate()
    {
        "description": lambda: page.description.setPlainText("Outro"),
        "audience": lambda: page.audience.setEditText("Outro"),
        "minutes": lambda: page.minutes.setValue(3),
        "mask": page.ai.mask_box.toggle,
    }[field]()
    assert page.ai.send_now() is None and not fake_deepseek.requests


@pytest.mark.parametrize(
    "key,status,reply,expected",
    [("", 200, "{}", "chave"), ("k", 401, "{}", "inválida"), ("k", 200, "x", "JSON")],
)
def test_page_errors(qtbot, make_services, fake_deepseek, wait, key, status, reply, expected):
    page = make_page(qtbot, make_services, fake_deepseek, key)
    fake_deepseek.status, fake_deepseek.reply = status, reply
    page.description.setPlainText("Um app")
    page.generate()
    if task := page.ai.send_now():
        wait(task)
    assert expected in page.ai.status.text()
    assert page.ai.run_button.isEnabled() and page.result_card.isHidden()


def test_opening_a_readme_fills_the_box_and_sends_nothing(page, fake_deepseek, tmp_path):
    file = tmp_path / "README.md"
    file.write_text("![selo](x.svg)\nUm <b>app</b>", "utf-8")
    page.description.setPlainText("digitado antes")
    page.open_file(file)
    assert page.description.toPlainText() == "Um app\n"
    assert "1 imagem ou selo, 2 marcas de HTML" in page.file_status.text()
    page.use_original()
    assert "<b>app</b>" in page.description.toPlainText()
    page.description.undo()
    page.description.undo()
    assert page.description.toPlainText() == "digitado antes"
    page.open_file(tmp_path / "nada.md")
    assert "ler" in page.file_status.text()
    assert not fake_deepseek.requests and page.ai.preview_box.isHidden()


def test_export_carries_the_edits_without_the_ai(ready, fake_deepseek, wait, tmp_path, monkeypatch):
    from pptx import Presentation

    page = ready
    page.output.setPlainText(page.output.toPlainText().replace("Problema", "Minha edição"))
    wait(page.export())
    assert page.save_button.isEnabled() and "conferir" in page.status.text()
    target = tmp_path / "saida" / "pitch.pptx"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    assert page.save_button.save() == target
    assert Presentation(target).slides[1].shapes.title.text == "Minha edição"
    page.output.appendPlainText("- mais um")
    assert not page.save_button.isEnabled()  # o arquivo anterior ficou desatualizado
    assert len(fake_deepseek.requests) == 1


def test_edit_during_the_export_is_not_lost(ready, wait):
    task = ready.export()
    assert ready.export() is None
    ready.output.appendPlainText("- mais um")
    wait(task)
    assert not ready.save_button.isEnabled() and "Gere de novo" in ready.status.text()
    ready.output.clear()
    wait(ready.export())
    assert "nenhum slide" in ready.status.text() and ready.export_button.isEnabled()


def test_what_to_check_follows_the_edits(ready):
    assert "Dez apps" in ready.review.text() and "• muitos apps" in ready.review.text()
    ready.output.setPlainText("# T\n## 1. Um app\n- 10 mil usuários\n")
    ready._timer.timeout.emit()
    assert "• 10 mil usuários" in ready.review.text() and "muitos" not in ready.review.text()
    ready.output.setPlainText("# T\n## 1. Um app\n")
    ready._timer.timeout.emit()
    assert ready.review.text().startswith("Nenhum número")


def test_new_reply_can_be_undone(ready, fake_deepseek, wait):
    ready.output.appendPlainText("- minha linha")
    fake_deepseek.reply = json.dumps({"slides": [{"titulo": "Novo"}]})
    ready.generate()
    wait(ready.ai.send_now())
    assert "Ctrl+Z" in ready.ai.status.text() and "Novo" in ready.output.toPlainText()
    ready.output.undo()
    assert "minha linha" in ready.output.toPlainText()
