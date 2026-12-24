import asyncio
import json

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLineEdit

from featherbox.ui import dialogs

from .. import logic
from .test_ics import read
from .test_logic import REPLY, Reader, long_text

MAIL = "ana" + "@exemplo.com"
MESSAGE = f"Oi 👋🏽! Mande a nota para {MAIL} até sexta.\nO relatório é para 09/01/2090. E o logo?"
CHECK = 5  # coluna "Conferir"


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
        ctx = services.tool_context("task_extractor")
        page = services.registry.page_class("task_extractor")(ctx)
        qtbot.addWidget(page)
        return page

    return factory


def send(loop, page):
    page.extract()
    loop.run_until_complete(asyncio.wait([page.ai.send_now()]))


def tasks(*items):
    names = ("titulo", "prazo", "trecho")
    return json.dumps({"tarefas": [dict(zip(names, item, strict=True)) for item in items]})


@pytest.fixture
def five(loop, make_page, fake_deepseek):
    """Cinco tarefas: três com data que existe, uma relativa e uma sem prazo."""
    page = make_page()
    page.reference.setText("05/01/2090")
    page.text.setPlainText(MESSAGE)
    fake_deepseek.reply = tasks(
        ("Mandar a nota", "2090-01-06", "Mande a nota para"),
        ("Entregar o relatório", "2090-01-09", "O relatório é para 09/01/2090."),
        ("Pagar", "2090-01-07", "pague o boleto"),
        ("Ligar", "sexta", "até sexta"),
        ("Ver o logo", "", "E o logo?"),
    )
    send(loop, page)
    return page


def test_page_extracts_edits_and_saves(loop, make_page, fake_deepseek, tmp_path, monkeypatch):
    page = make_page()
    page.apply_params({"texto": "revise a documentação", "formato": "json"})
    page.extract()
    assert fake_deepseek.requests == [] and not page.export_button.isEnabled()
    fake_deepseek.reply = REPLY
    send(loop, page)
    assert page.table.rowCount() == 2 and "Qual logo?" in page.questions.text()
    assert fake_deepseek.requests[0]["model"] == "deepseek-flash"

    page.export_file()
    assert page.save_button.isEnabled()
    page.table.item(1, 0).setCheckState(Qt.CheckState.Unchecked)
    assert not page.save_button.isEnabled()  # o arquivo anterior ficou desatualizado
    page.table.item(0, 3).setText("Equipe")
    page.export_file()
    target = tmp_path / "saida" / "tarefas.json"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    assert page.save_button.save() == target
    saved = json.loads(target.read_text("utf-8"))["tarefas"]
    assert len(saved) == 1 and saved[0]["responsavel"] == "Equipe"
    assert saved[0]["trecho"] == "revise a documentação" and saved[0]["problemas"]


@pytest.mark.parametrize("personal", [True, False])
def test_what_is_sent_equals_the_preview(loop, make_page, fake_deepseek, personal):
    page = make_page()
    page.text.setPlainText(MESSAGE + "\n\ttab  “aspas” senha: Abc" + "12345!x")
    page.ai.mask_box.setChecked(personal)
    page.reference.setText("05/01/2026")
    page.extract()
    shown, instructions = page.ai.preview.toPlainText(), page.ai.instructions.toPlainText()
    assert "Hoje é 2026-01-05 (segunda-feira)" in shown and not fake_deepseek.requests
    fake_deepseek.reply = REPLY
    loop.run_until_complete(asyncio.wait([page.ai.send_now()]))
    system, user = fake_deepseek.requests[0]["messages"]
    assert (user["content"], system["content"]) == (shown, instructions)
    assert (MAIL in shown) is not personal and "12345!x" not in shown


@pytest.mark.parametrize("field", ["text", "reference", "mask"])
def test_changing_the_input_closes_the_preview(make_page, fake_deepseek, field):
    page = make_page()
    page.text.setPlainText("revise")
    page.extract()
    assert not page.ai.preview_box.isHidden()
    if field == "text":
        page.text.setPlainText("outro")
    elif field == "reference":
        page.reference.setText("01/02/2026")
    else:
        page.ai.mask_box.setChecked(False)
    assert page.ai.preview_box.isHidden() and page.ai.send_now() is None
    assert not fake_deepseek.requests


def highlighted(page):
    return [mark.cursor.selectedText() for mark in page.text.extraSelections()]


def test_selected_task_shows_and_highlights_its_source(five):
    five.table.setCurrentCell(0, 0)
    assert "“Mande a nota para”" in five.source.text() and "Conferir: " in five.source.text()
    assert highlighted(five) == ["Mande a nota para"]  # com emojis antes
    five.table.setCurrentCell(4, 1)
    assert highlighted(five) == ["E o logo?"]
    five.table.setCurrentCell(2, 0)
    assert "não conferida" in five.source.text() and "boleto" not in five.source.text()
    assert highlighted(five) == []
    five.table.setCurrentCell(1, 0)
    five.text.appendPlainText("mais")
    assert highlighted(five) == []
    five.table.setCurrentCell(0, 0)
    assert highlighted(five) == [] and "Mande a nota" in five.source.text()


def test_column_says_what_to_check_and_editing_checks_again(five):
    def problems(row):
        return five.table.item(row, CHECK).text()

    assert "calculado a partir de 05/01/2090" in problems(0) and problems(1) == ""
    assert logic.NOT_FOUND in problems(2) and "prazo a confirmar" in problems(3)
    assert "05/01/2090" in five.help.text() and "3 para conferir" in five.ai.status.text()
    assert not five.table.item(0, CHECK).flags() & Qt.ItemFlag.ItemIsEditable
    five.table.item(3, 2).setText("2090-02-31")
    assert problems(3) == "data inexistente"
    five.table.item(3, 2).setText("01/01/2090")
    assert problems(3) == "prazo no passado"
    five.table.item(3, 2).setText("08/01/2090")
    assert problems(3) == "" and five.selected_tasks()[3].due == "08/01/2090"
    five.table.item(3, 1).setText("urgente")
    assert five.table.item(3, 1).text() == "média" and "urgente" in problems(3)
    five.table.item(3, 0).setText("")
    assert five.table.item(3, 0).text() == logic.NO_TITLE and "sem título" in problems(3)
    five.table.setCurrentCell(2, 0)
    five.checked_button.click()
    assert problems(2) == "" and not five.checked_button.isEnabled()


def test_calendar_file_has_only_the_tasks_with_a_date(five, monkeypatch, tmp_path):
    five.apply_params({"formato": "ics"})
    five.export_file()
    status = five.status.text()
    assert "3 tarefa(s)" in status and "de fora 2: Ligar; Ver o logo" in status
    assert "por conferir no arquivo: 2" in status
    target = tmp_path / "tarefas.ics"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    assert five.save_button.save() == target
    events = read(target.read_bytes())
    assert [e["DTSTART;VALUE=DATE"] for e in events] == ["20900106", "20900109", "20900107"]
    for row in range(3):
        five.table.item(row, 0).setCheckState(Qt.CheckState.Unchecked)
    five.export_file()
    assert "Nenhuma tarefa marcada" in five.status.text() and not five.save_button.isEnabled()
    for row in (3, 4):
        five.table.item(row, 0).setCheckState(Qt.CheckState.Unchecked)
    five.export_file()
    assert "Marque ao menos uma" in five.status.text()


def test_calendar_identity_survives_edits_on_the_screen(five):
    five.apply_params({"formato": "ics"})
    assert "Nem todo calendário atualiza" in five.reimport_note.text()
    assert not five.reimport_note.isHidden()

    def events():
        five.export_file()
        return read(five.save_button.artifact.path.read_bytes())

    before = events()
    five.table.item(0, 0).setText("Outro título")
    five.table.item(0, 1).setText("alta")
    five.table.item(0, 2).setText("08/01/2090")
    after = events()
    assert [event["UID"] for event in after] == [event["UID"] for event in before]
    assert after[0]["DTSTART;VALUE=DATE"] == "20900108" and int(after[0]["SEQUENCE"]) == 3
    assert after[1]["SEQUENCE"] == "0"


def test_long_text_with_a_cut_part_can_be_completed(loop, make_page, monkeypatch):
    page = make_page()
    page.text.setPlainText(long_text(400, "\n"))
    client = Reader(broken=[2])
    monkeypatch.setattr(type(page.ctx), "ai", property(lambda self: client))
    send(loop, page)
    before = page.table.rowCount()
    assert 0 < before < 400 and "parte 2 de" in page.notice.text()
    assert "Lista incompleta" in page.ai.status.text() and not page.resume_button.isHidden()
    count = len(client.bodies)
    page.resume_button.click()
    assert len(client.bodies) == count  # só mostrou a prévia
    shown = page.ai.preview.toPlainText()
    loop.run_until_complete(asyncio.wait([page.ai.send_now()]))
    assert len(client.bodies) == count + 1 and client.bodies[-1] in shown
    assert page.table.rowCount() == 400
    assert page.notice.isHidden() and page.resume_button.isHidden()


def test_missing_part_keeps_what_the_person_did(loop, make_page, monkeypatch):
    page = make_page()
    page.show()
    page.text.setPlainText(long_text(400, "\n"))
    client = Reader(broken=[2])
    monkeypatch.setattr(type(page.ctx), "ai", property(lambda self: client))
    send(loop, page)
    before = page.table.rowCount()
    last = before - 1
    page.table.item(0, 0).setText("Meu título")
    page.table.item(1, 0).setCheckState(Qt.CheckState.Unchecked)
    page.table.item(2, 2).setText("sexta")
    page.table.setCurrentCell(2, 0)
    page.checked_button.click()
    page.table.setCurrentCell(3, 0)
    page.delete_button.click()
    page.add_button.click()
    page.table.item(last, 0).setText("Minha tarefa")
    page.resume_button.click()
    task = page.ai.send_now()
    page.table.setCurrentCell(last, 3)  # ainda digitando quando a resposta chega
    assert page.source.text() == "Tarefa criada por você."
    page.table.editItem(page.table.item(last, 3))
    page.table.viewport().findChildren(QLineEdit)[-1].setText("Bia")
    loop.run_until_complete(asyncio.wait([task]))
    assert page.table.rowCount() == 400 and page.resume_button.isHidden()
    assert page.table.item(0, 0).text() == "Meu título"
    assert page.table.item(1, 0).checkState() == Qt.CheckState.Unchecked
    assert page.table.item(2, 2).text() == "sexta" and page.table.item(2, CHECK).text() == ""
    assert [page.table.item(399, column).text() for column in (0, 3)] == ["Minha tarefa", "Bia"]
    titles = [task.title for task in page.selected_tasks()]
    assert len(titles) == 399 and not any(title.startswith("Tarefa 3:") for title in titles)
    page.restore_button.click()
    assert page.table.item(3, 0).text().startswith("Tarefa 3:")
    assert page.table.rowCount() == 401 and page.restore_button.isHidden()


def test_missing_part_is_asked_for_the_message_of_the_table(loop, make_page, monkeypatch):
    page = make_page()
    page.text.setPlainText(long_text(400, "\n"))
    client = Reader(broken=[2])
    monkeypatch.setattr(type(page.ctx), "ai", property(lambda self: client))
    send(loop, page)
    count = len(client.bodies)
    client.broken = {count + 1}
    page.text.setPlainText("Tarefa 9: outra mensagem.")
    send(loop, page)  # falhou: a tabela continua sendo a da primeira
    page.resume_button.click()
    assert "outra mensagem" not in page.ai.preview.toPlainText()
    loop.run_until_complete(asyncio.wait([page.ai.send_now()]))
    assert page.table.rowCount() == 400


def test_cancelling_keeps_the_parts_already_received(loop, make_page, monkeypatch):
    page = make_page()
    page.text.setPlainText(long_text(400, "\n"))

    class Slow(Reader):
        async def chat(self, messages, **options):
            if len(self.bodies) == 1:
                page.ai.cancel_button.click()
                await asyncio.sleep(0)
            return await super().chat(messages, **options)

    client = Slow()
    monkeypatch.setattr(type(page.ctx), "ai", property(lambda self: client))
    send(loop, page)
    assert "Cancelado" in page.ai.status.text() and page.table.rowCount() > 50
    assert "Lista incompleta" in page.notice.text() and not page.resume_button.isHidden()


def test_reference_date_must_be_a_date(make_page, fake_deepseek):
    page = make_page()
    page.text.setPlainText("revise")
    page.reference.setText("31/02/2026")
    page.extract()
    assert "Data de referência" in page.ai.status.text() and page.ai.send_now() is None


def test_text_from_the_reply_is_never_read_as_html(loop, make_page, fake_deepseek):
    page = make_page()
    page.text.setPlainText("<b>pague</b> agora")
    reply = {"tarefas": [{"titulo": "A", "trecho": "<b>pague</b> agora"}], "duvidas": ["<b>x</b>"]}
    fake_deepseek.reply = json.dumps(reply)
    send(loop, page)
    page.table.setCurrentCell(0, 0)
    assert page.source.textFormat() == page.questions.textFormat() == Qt.TextFormat.PlainText
    assert "<b>pague</b>" in page.source.text()


def test_page_without_tasks(loop, make_page, fake_deepseek):
    page = make_page()
    fake_deepseek.reply = '{"tarefas": []}'
    page.text.setPlainText("bom dia")
    send(loop, page)
    assert "Nenhuma tarefa" in page.ai.status.text() and not page.export_button.isEnabled()


def test_page_without_key(make_page, fake_deepseek):
    page = make_page(key="")
    page.text.setPlainText("faça algo")
    page.extract()
    assert page.ai.send_now() is None and "chave" in page.ai.status.text()
    assert fake_deepseek.requests == []


@pytest.mark.parametrize("status,reply,expected", [(503, "", "erro 503"), (200, "x", "JSON")])
def test_failure_keeps_the_table(loop, five, fake_deepseek, status, reply, expected):
    fake_deepseek.status, fake_deepseek.reply = status, reply
    send(loop, five)
    assert expected in five.ai.status.text() and five.ai.run_button.isEnabled()
    assert five.table.rowCount() == 5


def test_deleting_and_adding_change_what_is_exported(five):
    assert five.restore_button.isHidden() and not five.delete_button.isEnabled()
    five.table.setCurrentCell(1, 0)
    five.delete_button.click()
    five.add_button.click()
    assert five.table.item(4, 0).text() == logic.NO_TITLE
    five.table.item(4, 0).setText("Comprar pão")
    five.table.item(4, 2).setText("10/01/2090")
    five.apply_params({"formato": "ics"})
    five.export_file()
    events = read(five.save_button.artifact.path.read_bytes())
    assert [event["SUMMARY"] for event in events] == ["Mandar a nota", "Pagar", "Comprar pão"]
    for _ in range(5):
        five.table.setCurrentCell(0, 0)
        five.delete_button.click()
    assert five.table.rowCount() == 0 and not five.export_button.isEnabled()
    five.restore_button.click()
    assert five.table.rowCount() == 6
