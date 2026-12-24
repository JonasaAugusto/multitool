"""Tela: nada sai sem revisão e clique, nada se perde numa queda, e cada item leva à fala."""

import asyncio
import json
import re
import shutil
import subprocess
import sys
from functools import partial

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QAbstractButton, QLabel

from featherbox_kit.ai import AIConnectionError, ChatResult, Usage
from featherbox_kit.data import JsonData
from featherbox_kit.download import format_bytes, total_size
from featherbox_kit.qt.host import StandaloneContext

from .. import audio, saved, ui
from . import test_audio as fakes
from .test_audio import models, recording, source  # noqa: F401  (fixtures)

TRANSCRIBE = audio.transcribe
MAIL = "ana" + "@exemplo.com.br"
TALK = (
    "[00:00:05] Fica decidido, 👍 vamos fechar com a Acme.\n"
    "[00:12:05] O João manda o contrato até sexta.\n"
    f"[00:13:00] Avisem {MAIL} e a Marta hoje.\n"
)
VTT = (
    "WEBVTT\n\n00:05.000 --> 00:09.500\n<v Ana>Fica decidido, vamos fechar com a Acme.</v>\n\n"
    "12:05.000 --> 12:09.000\n<v Bia>O João manda o contrato até sexta.</v>\n"
)
SRT = "1\n00:00:05,000 --> 00:00:09,000\nFica decidido, vamos fechar com a Acme.\n"
CUT = "Transcrição incompleta: vai só até 00:13:00 de 01:00:00. Memória insuficiente."


def item(kind, text, quote, line, **more):
    return {"tipo": kind, "texto": text, "trecho": quote, "fala": line} | more


ITEMS = [
    item("tarefa", "Mandar o contrato", "O João manda o contrato até sexta", 2)
    | {"responsavel": "João", "prazo": "sexta"},
    item("decisao", "Fechar com a Acme", "vamos fechar com a Acme", 1),
    item("pendencia", "Rever o preço", "o preço ainda precisa ser revisto", 2),
]
REPLY = {"resumo": "Contrato com a Acme.", "itens": ITEMS}


class FakeAI:
    """Devolve ``replies`` em ordem e repete a última; ``gate`` segura a resposta."""

    def __init__(self, *replies):
        self.replies = replies or (REPLY,)
        self.sent = []
        self.hold_from = None

    async def chat(self, messages, *, model=None, json_mode=False, **options):
        assert json_mode
        self.sent.append([dict(message) for message in messages])
        if self.hold_from is not None and len(self.sent) >= self.hold_from:
            await asyncio.sleep(60)
        reply = self.replies[min(len(self.sent), len(self.replies)) - 1]
        if isinstance(reply, Exception):
            raise reply
        text = json.dumps(reply, ensure_ascii=False)
        return ChatResult(text, "deepseek-flash", "stop", Usage(100, 10, 110))


@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    for task in asyncio.all_tasks(loop):
        task.cancel()
    loop.run_until_complete(asyncio.sleep(0))
    loop.run_until_complete(loop.shutdown_default_executor())
    asyncio.set_event_loop(None)
    loop.close()


@pytest.fixture
def wait(loop):
    def finish(task):
        assert task is not None
        loop.run_until_complete(asyncio.wait([task], timeout=60))
        loop.run_until_complete(asyncio.sleep(0))

    return finish


@pytest.fixture(autouse=True)
def answers(monkeypatch, tmp_path):
    """Sem janela: ``accept`` responde às perguntas e ``asked`` as guarda."""

    class Answers:
        accept = True
        asked = []

    state = Answers()
    state.asked = []

    def confirm(_parent, title, text, action=""):
        state.asked.append(f"{title} {text}")
        return state.accept

    monkeypatch.setattr(ui.dialogs, "confirm", confirm)
    monkeypatch.setattr(ui.dialogs, "ask_save_path", lambda *a: str(tmp_path / a[1]))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "sem-cache"))
    return state


@pytest.fixture
def make_page(qtbot, loop, tmp_path):
    contexts = []

    def build(ai=None, data=None, models_dir=None):
        context = StandaloneContext(
            "ata_reuniao", ai=ai, data=data, models_dir=models_dir or tmp_path / "ata" / "modelos"
        )
        page = ui.MinutesPage(context)
        contexts.append((page, context))
        qtbot.addWidget(page)
        page.resize(800, 900)
        return page

    yield build
    for page, context in contexts:
        page.shutdown()
        loop.run_until_complete(context.cancel_tasks())
        context.close()


def paste(page, text=TALK):
    page.paste.setPlainText(text)
    page.use_pasted()


def ask(page, wait):
    """Revisa, vê a prévia e envia."""
    page.reviewed.setChecked(True)
    page.ai.run_button.click()
    wait(page.ai.send_now())


def shown(page):
    found = []
    for widget in page.findChildren(QLabel) + page.findChildren(QAbstractButton):
        if not widget.isHidden():
            found.append(widget.text())
    return "\n".join(found)


def rows(table):
    return [table.item(index, 1).text() for index in range(table.rowCount())]


# -- entrada -------------------------------------------------------------------
@pytest.mark.parametrize(("name", "text"), [("a.txt", TALK), ("a.vtt", VTT), ("a.srt", SRT)])
def test_text_opens_without_the_model(make_page, wait, tmp_path, name, text):
    page = make_page()
    path = tmp_path / name
    path.write_text(text, "utf-8")
    page.choose(path)
    wait(page.task)
    assert (
        "[00:00:05" in page.review.toPlainText() and "fechar com a Acme" in page.built.lines[0].text
    )
    assert page.recording_box.isHidden() and not page.review_card.isHidden()
    assert page.review_title.text().startswith(name)


def test_unreadable_text_is_explained(make_page, wait, tmp_path):
    page = make_page()
    path = tmp_path / "a.txt"
    path.write_bytes(b"\x00\x01\x02\x03" * 50)
    page.choose(path)
    wait(page.task)
    assert "não parece ser texto" in page.status.text() and page.review_card.isHidden()
    page.choose(tmp_path / "sumiu.txt")
    wait(page.task)
    assert "Não foi possível ler" in page.status.text() and not page.drafts.exists()


def test_recording_without_the_model_says_what_to_download(make_page, source):  # noqa: F811
    page = make_page()
    page.choose(source)
    assert not page.recording_box.isHidden() and not page.transcribe_button.isEnabled()
    text, size = shown(page), format_bytes(total_size(ui.model.FILES))
    assert "GB" in size
    assert "baixe antes o modelo" in text and f"Baixar modelo ({size})" in text and "MIT" in text
    assert page.model_card.offer.shared
    assert page.model_card.remove_button.isHidden()  # apagaria o da outra ferramenta
    page.transcribe()
    assert page.task is None


def test_the_warnings_are_on_the_screen(make_page, wait):
    page = make_page(FakeAI())
    paste(page)
    ask(page, wait)
    text = shown(page)
    assert ui.CONSENT in text
    assert "vão sem máscara" in text and "não que virou decisão" in text
    assert "deixar itens de fora" in text
    assert "o áudio não sai deste computador" in text


# -- gravação ------------------------------------------------------------------
@pytest.fixture
def record(make_page, models, recording, monkeypatch):  # noqa: F811
    """Tela com a gravação escolhida e o processo de transcrição trocado."""

    def build(target, data=None, duration=3600.0):
        monkeypatch.setattr(ui.audio, "transcribe", partial(TRANSCRIBE, target=target))
        page = make_page(FakeAI(), data, models)
        page.choose(recording(duration=duration))
        assert page.transcribe_button.isEnabled()
        return page

    return build


def until(loop, condition):
    async def look():
        for _ in range(600):
            if condition():
                return
            await asyncio.sleep(0.05)
        raise AssertionError("não aconteceu a tempo")

    loop.run_until_complete(look())


def test_recording_becomes_reviewed_minutes(record, wait):
    page = record(fakes.talking, duration=60.0)
    page.transcribe()
    assert not page.cancel_button.isHidden() and not page.drop.isEnabled()
    wait(page.task)
    assert "Transcrição pronta" in page.status.text() and page.cancel_button.isHidden()
    assert page.built.lines and page.built.source == "reunião de teste.m4a"
    assert not page.ai.run_button.isEnabled() and not page.ctx.ai.sent
    assert page.ctx.signal is None


def test_speech_shows_up_and_is_kept_while_it_comes(record, loop, wait, tmp_path):
    path = tmp_path / "dados.json"
    page = record(fakes.sleeps_after_forty, JsonData(path))
    page.transcribe()
    until(loop, lambda: len(page._status.segments) == 40)
    page._poll()
    assert "[00:06:30] Fala 39." in page.review.toPlainText() and page.review.isReadOnly()
    assert "Fala" not in page.status.text() and "00:06:39" in page.status.text()
    # O programa morre agora: outra tela, com o que está no disco.
    draft = saved.Drafts(JsonData(path)).load()
    assert len(draft.transcript.lines) == 40 and saved.is_cut(draft.transcript)
    page.cancel_button.click()
    wait(page.task)
    assert not fakes.multiprocessing.active_children()
    assert len(page.built.lines) == 40 and "00:06:39 de 01:00:00" in page.status.text()
    assert "Transcrição incompleta: vai só até 00:06:39" in page.notices.text()
    assert not page.review.isReadOnly()


def test_leaving_stops_the_process_and_keeps_the_speech(record, loop, make_page, tmp_path):
    data = JsonData(tmp_path / "dados.json")
    page = record(fakes.sleeps_after_forty, data)
    page.transcribe()
    until(loop, lambda: len(page._status.segments) == 40)
    page.shutdown()
    until(loop, lambda: not fakes.multiprocessing.active_children())
    other = make_page(FakeAI(), data)
    assert "até 00:06:39" in other.saved_status.text() and not other.saved_card.isHidden()
    assert other.review_card.isHidden()  # nada se abre sozinho
    other.open_button.click()
    assert len(other.built.lines) == 40 and saved.is_cut(other.built)
    assert "o programa fechou antes do fim" in other.notices.text()


def test_restart_on_the_processor_does_not_lose_what_was_kept(record):
    page = record(fakes.talking)
    page._status.segments = [(0.0, 9.0, "Um."), (10.0, 19.0, "Dois.")]
    page._poll()
    page._status.segments = [(0.0, 9.0, "Um de novo.")]
    page._saved_at = 0.0
    page._poll()
    assert page.review.toPlainText() == "[00:00:00] Um de novo."
    assert len(page.drafts.load().transcript.lines) == 2
    page._status.segments = [(0.0, 9.0, "Um de novo."), (10.0, 29.0, "Dois de novo.")]
    page._saved_at = 0.0
    page._poll()
    assert page.drafts.load().transcript.lines[1].text == "Dois de novo."


def test_failure_in_the_middle_keeps_the_text_and_the_warning_goes_to_the_end(
    record, wait, tmp_path
):
    page = record(fakes.fails_after_forty)
    page.transcribe()
    wait(page.task)
    assert "Memória insuficiente" in page.notices.text()
    page.review.appendPlainText(TALK)  # a edição não apaga o aviso
    page.save_text()
    text = (tmp_path / "reunião de teste-transcricao.txt").read_text("utf-8")
    assert text.startswith("# Aviso: Transcrição incompleta") and "[00:12:05] O João" in text
    page.ctx.ai.replies = ({"resumo": "Contrato.", "itens": []},)
    ask(page, wait)
    assert "Transcrição incompleta" in page.view.notes.text()
    assert "Transcrição incompleta" in page.exported()
    page.format.setCurrentIndex(1)
    assert "Transcrição incompleta" in page.exported()
    assert "Transcrição incompleta" not in str(page.ctx.ai.sent)  # é aviso, não fala


def test_failure_without_speech_brings_the_saved_meeting_back(record, wait):
    page = record(fakes.silent)
    page.drafts.start(saved.from_text(TALK, "antiga.txt"))
    page.transcribe()
    wait(page.task)
    assert "Nenhuma fala" in page.status.text() and page.review_card.isHidden()
    assert "antiga.txt" in page.saved_status.text() and not page.saved_card.isHidden()


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="precisa do ffmpeg")
def test_real_file_with_a_fake_model(make_page, models, monkeypatch, tmp_path, wait):  # noqa: F811
    monkeypatch.setattr(ui.audio, "transcribe", partial(TRANSCRIBE, target=fakes.reads_file))
    page = make_page(FakeAI(), None, models)
    page.choose(fakes.make(tmp_path / "som.wav", *fakes.tone(3)))
    page.transcribe()
    wait(page.task)
    assert "Som lido." in page.review.toPlainText()


# -- revisão -------------------------------------------------------------------
def test_nothing_is_sent_without_the_review(make_page, wait):
    ai = FakeAI()
    page = make_page(ai)
    page.apply_params({"idioma": "en", "outro": 1})
    assert page.language.currentData() == "en"
    paste(page)
    assert not page.ai.run_button.isEnabled() and not page.gate_note.isHidden()
    page.make_minutes()
    assert page.ai.preview_box.isHidden() and page.ai.send_now() is None
    page.reviewed.setChecked(True)
    page.ai.run_button.click()
    assert not page.ai.preview_box.isHidden() and not ai.sent
    page.review.appendPlainText("[00:14:00] Mais uma.")
    assert page.ai.preview_box.isHidden() and not page.reviewed.isChecked()
    assert not page.ai.run_button.isEnabled() and page.ai.send_now() is None and not ai.sent


@pytest.mark.parametrize("close", ["back", "mask", "people"])
def test_closing_the_preview_keeps_the_gate(make_page, close):
    page = make_page(FakeAI())
    paste(page, "[00:00:01] Ana: oi.\n[00:00:02] Ana: tudo bem?")
    page.reviewed.setChecked(True)
    page.ai.run_button.click()
    if close == "back":
        page.ai.back_button.click()
    elif close == "mask":
        page.ai.mask_box.setChecked(False)
    else:
        page.people_box.setChecked(True)
    assert page.ai.preview_box.isHidden() and page.ai.run_button.isEnabled()
    page.reviewed.setChecked(False)
    page.ai.mask_box.toggle()
    assert not page.ai.run_button.isEnabled()


def test_no_speech_blocks_the_send(make_page):
    page = make_page(FakeAI())
    paste(page)
    for text in ("", "  \n\n", "[00:00:05]\n[sem horário]"):
        page.review.setPlainText(text)
        page.reviewed.setChecked(True)
        assert not page.reviewed.isChecked() and not page.ai.run_button.isEnabled()
        assert "nenhuma fala" in page.ai.status.text()


@pytest.mark.parametrize("personal", [True, False])
def test_what_is_sent_equals_the_preview(make_page, wait, personal):
    ai = FakeAI()
    page = make_page(ai)
    paste(page, TALK + "[00:20:00] “Aspas”,\ttab e  dois espaços. " * 3)
    page.ai.mask_box.setChecked(personal)
    page.reviewed.setChecked(True)
    page.ai.run_button.click()
    preview, rules = page.ai.preview.toPlainText(), page.ai.instructions.toPlainText()
    wait(page.ai.send_now())
    [[system, user]] = ai.sent
    assert (user["content"], system["content"]) == (preview, rules)
    assert (MAIL in preview) is not personal
    assert "Marta" in preview  # nome vai sem máscara, e a tela diz isso


def long_talk(count=450):
    phrase = "falamos bastante sobre o contrato da Acme e sobre o prazo dele"
    return "\n".join(f"[00:{n // 60:02}:{n % 60:02}] No ponto {n}x {phrase}." for n in range(count))


def test_every_part_is_in_the_preview(make_page, wait):
    ai = FakeAI({"resumo": "Conversa.", "itens": []})
    page = make_page(ai)
    paste(page, long_talk())
    page.reviewed.setChecked(True)
    page.ai.run_button.click()
    preview = page.ai.preview.toPlainText()
    wait(page.ai.send_now())
    assert len(ai.sent) >= 2 and f"{len(ai.sent)} pedidos" in page.ai.summary.text()
    bodies = re.split(r"(?:^|\n\n)--- Pedido \d+ de \d+ ---\n", preview)[1:]
    assert bodies == [messages[1]["content"] for messages in ai.sent]


def test_suggested_names_wait_for_the_user(make_page, wait):
    ai = FakeAI(
        {"resumo": "Oi.", "itens": [item("tarefa", "Enviar", "eu mando o contrato hoje", 1)]}
    )
    ai.replies[0]["itens"][0]["responsavel"] = "Ana"
    page = make_page(ai)
    paste(page, "[00:00:01] Ana: eu mando o contrato hoje.\n[00:00:09] Ana: combinado.")
    assert not page.people_box.isHidden() and not page.people_box.isChecked()
    assert "“Ana: eu mando" in page.people_note.text() and not page.built.lines[0].speaker
    page.people_box.setChecked(True)
    assert page.built.lines[0].speaker == "Ana"
    page.review.appendPlainText("[00:00:12] Bia: oi.\n[00:00:13] Bia: tchau.")
    page._settle()
    assert not page.people_box.isChecked() and not page.built.lines[0].speaker  # nomes novos
    page.people_box.setChecked(True)
    ask(page, wait)
    assert page.view.result().items[0].owner == "Ana"


def test_people_marked_in_the_file_need_no_question(make_page):
    page = make_page()
    paste(page, VTT)
    assert page.people_box.isHidden() and "marcadas no texto: Ana, Bia" in page.people_note.text()
    assert page.built.lines[0].speaker == "Ana" and page.built.lines[0].end == 9.5  # o original


# -- ata -----------------------------------------------------------------------
def test_item_leads_to_the_speech(make_page, wait):
    page = make_page(FakeAI())
    paste(page)
    ask(page, wait)
    view = page.view
    assert [view.table.item(i, 0).text() for i in range(2)] == [
        "00:00:05\nDecisão",
        "00:12:05\nTarefa",
    ]
    assert "Responsável: João. Prazo: sexta" in rows(view.table)[1]
    assert "Trecho: “O João manda o contrato até sexta”" in rows(view.table)[1]
    view.table.selectRow(1)
    assert view.where.text() == "Fala 2, 00:12:05"
    assert view.highlighted() == "O João manda o contrato até sexta"
    assert view.speech.textCursor().block().text().startswith("[00:12:05]")
    view.table.selectRow(0)  # depois de um emoji, que no Qt conta dobrado
    assert view.highlighted() == "vamos fechar com a Acme" and "00:00:05" in view.where.text()


def test_click_with_the_mouse_leads_to_the_speech(make_page, wait, qtbot):
    page = make_page(FakeAI())
    paste(page)
    ask(page, wait)
    page.show()
    table = page.view.table
    place = table.visualItemRect(table.item(1, 1)).center()
    qtbot.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=place)
    assert "00:12:05" in page.view.where.text() and page.view.highlighted()


def test_item_without_proof_is_apart_and_without_time(make_page, wait):
    page = make_page(FakeAI())
    paste(page)
    ask(page, wait)
    view = page.view
    assert view.unproven.rowCount() == 1 and not view.unproven.isHidden()
    assert view.unproven.item(0, 0).text() == "não conferido\nPendência"
    assert "Trecho alegado pela IA" in rows(view.unproven)[0]
    view.table.selectRow(0)
    view.unproven.selectRow(0)
    assert not view.table.selectedItems() and view.speech.isHidden() and not view.highlighted()
    assert "Não conferido" in view.where.text() and not re.search(r"\d\d:\d\d", view.where.text())


def test_correction_is_marked_kept_and_exported(make_page, wait, tmp_path):
    data = JsonData(tmp_path / "dados.json")
    ai = FakeAI()
    page = make_page(ai, data)
    paste(page)
    ask(page, wait)
    view = page.view
    view.table.selectRow(1)
    view.owner.setText("Marta")
    view.due.setText("dia 12")
    view.text.setPlainText("Mandar o contrato assinado")
    text = rows(view.table)[1]
    assert "Mandar o contrato assinado\nResponsável: Marta. Prazo: dia 12" in text
    assert "editado por você" in text and "“O João manda o contrato até sexta”" in text
    assert view.highlighted() == "O João manda o contrato até sexta" and len(ai.sent) == 1
    for index in (0, 1):
        page.format.setCurrentIndex(index)
        assert "Responsável: Marta" in page.exported() and "editado por você" in page.exported()
    page.shutdown()  # antes do tempo de guardar
    other = make_page(ai, data)
    other.open_button.click()
    assert "Mandar o contrato assinado" in rows(other.view.table)[1]
    other.view.table.selectRow(1)
    other.view.undo_button.click()
    assert "editado" not in rows(other.view.table)[1]
    assert not other.view.undo_button.isEnabled()


def test_removed_item_leaves_and_can_come_back(make_page, wait):
    page = make_page(FakeAI())
    paste(page)
    ask(page, wait)
    view = page.view
    view.table.selectRow(0)
    view.remove_button.click()
    assert view.table.rowCount() == 1 and view.detail.isHidden()
    assert "Fechar com a Acme" not in page.exported()
    view.restore_button.click()
    assert view.table.rowCount() == 2 and not view.edits and view.restore_button.isHidden()


def test_copy_and_save(make_page, wait, tmp_path, monkeypatch):
    page = make_page(FakeAI())
    paste(page)
    ask(page, wait)
    copied = []

    class Clipboard:
        setText = staticmethod(copied.append)

    monkeypatch.setattr(QGuiApplication, "clipboard", staticmethod(Clipboard))
    page.copy_button.click()
    assert copied == [page.exported()] and copied[0].startswith("# Ata de reunião")
    page.save_button.click()
    assert (tmp_path / "reuniao-ata.md").read_text("utf-8") == page.exported()
    page.format.setCurrentIndex(1)
    page.save_button.click()
    assert (tmp_path / "reuniao-ata.txt").read_text("utf-8").startswith("ATA DE REUNIÃO")
    monkeypatch.setattr(ui.dialogs, "ask_save_path", lambda *a: str(tmp_path / "nao\0pode.md"))
    page.ctx.files.saving_to = lambda *a, **k: (_ for _ in ()).throw(OSError("x"))
    page.save_button.click()
    assert "Não foi possível salvar" in page.export_status.text()


def test_only_the_missing_part_is_asked_again(make_page, wait):
    good = {"resumo": "Conversa.", "itens": []}
    ai = FakeAI(good, {"resumo": 1})
    page = make_page(ai)
    paste(page, long_talk())
    ask(page, wait)
    total = len(page.request.parts)
    assert total == 2 and len(ai.sent) == 2
    assert "Ata incompleta: 1 de 2 partes" in page.view.alert.text()
    [retry] = page.retry_buttons
    label = page.request.parts[1].label
    assert retry.text() == f"Tentar de novo {label}" and label in page.missing.text()
    ai.replies = (good,)
    retry.click()
    assert len(ai.sent) == 2  # só a prévia
    preview = page.ai.preview.toPlainText()
    wait(page.ai.send_now())
    assert len(ai.sent) == 3 and ai.sent[2][1]["content"] == preview
    assert not page.retry_buttons and page.missing.isHidden() and page.view.alert.isHidden()
    page.make_minutes()
    assert "Nada a enviar" in page.ai.status.text() and page.ai.preview_box.isHidden()


def test_retry_needs_the_same_reviewed_text(make_page, wait):
    ai = FakeAI({"resumo": "Conversa.", "itens": []}, {"resumo": 1})
    page = make_page(ai)
    paste(page, long_talk())
    ask(page, wait)
    page.reviewed.setChecked(False)
    assert not page.retry_buttons[0].isEnabled()
    page.reviewed.setChecked(True)
    assert page.retry_buttons[0].isEnabled()
    page.review.appendPlainText("[00:59:00] Outra.")
    page.reviewed.setChecked(True)
    assert not page.retry_buttons[0].isEnabled() and "mudou depois desta ata" in page.stale.text()


def test_paid_answers_survive_a_crash(make_page, loop, wait, tmp_path):
    path = tmp_path / "dados.json"
    good = {"resumo": "Conversa.", "itens": []}
    ai = FakeAI(good)
    ai.hold_from = 2
    page = make_page(ai, JsonData(path))
    paste(page, long_talk())
    page.reviewed.setChecked(True)
    page.ai.run_button.click()
    page.ai.send_now()
    until(loop, lambda: len(ai.sent) == 2)
    # Queda aqui, sem shutdown: o que já foi pago está no disco.
    second = FakeAI(good)
    other = make_page(second, JsonData(path))
    other.open_button.click()
    assert len(other.request.replies) == 1 and "1 de 2 partes" in other.view.alert.text()
    assert not other.reviewed.isChecked() and not second.sent
    other.reviewed.setChecked(True)
    other.retry_buttons[0].click()
    wait(other.ai.send_now())
    assert len(second.sent) == 1 and not other.request.pending


def test_cancel_shows_what_arrived(make_page, loop):
    ai = FakeAI({"resumo": "Conversa.", "itens": []})
    ai.hold_from = 2
    page = make_page(ai)
    paste(page, long_talk())
    page.reviewed.setChecked(True)
    page.ai.run_button.click()
    page.ai.send_now()
    until(loop, lambda: len(ai.sent) == 2)
    assert "Pedido 2 de 2" in page.ai.status.text() and not page.drop.isEnabled()
    page.ai.cancel_button.click()
    assert "1 de 2 partes" in page.view.alert.text() and page.drop.isEnabled()
    assert page.retry_buttons and page.ai.run_button.isEnabled()


def test_failed_request_keeps_the_previous_minutes(make_page, wait, answers):
    ai = FakeAI(REPLY, AIConnectionError("Sem internet."))
    page = make_page(ai)
    paste(page)
    ask(page, wait)
    page.view.table.selectRow(1)
    page.view.owner.setText("Marta")
    page.review.appendPlainText("[00:15:00] Mais uma fala.")
    answers.accept = False
    page.reviewed.setChecked(True)
    page.make_minutes()
    assert page.ai.preview_box.isHidden() and "já pagas" in answers.asked[-1]
    answers.accept = True
    page.make_minutes()
    wait(page.ai.send_now())
    assert "Sem internet." in page.ai.status.text()
    assert "Marta" in page.exported() and "Mais uma fala" not in page.view.speech.toPlainText()
    ai.replies = (REPLY,)
    page.make_minutes()
    wait(page.ai.send_now())
    assert "Marta" not in page.exported() and "Mais uma fala" in page.view.speech.toPlainText()


def test_without_a_key_the_rest_works(make_page, wait):
    page = make_page()
    paste(page)
    ask(page, wait)
    assert "Nenhuma IA configurada" in page.ai.status.text() and page.result_card.isHidden()
    assert page.ai.run_button.isEnabled() and page.save_text_button.isEnabled()


def test_hostile_text_stays_text(make_page, wait):
    evil = "<b>x</b> <img src='http://exemplo.top/a.png'>"
    reply = {"resumo": evil, "itens": [item("decisao", evil, f"{evil} fim da fala", 1)]}
    page = make_page(FakeAI(reply))
    paste(page, f"[00:00:01] {evil} fim da fala.\n[00:00:02] {evil}: oi")
    ask(page, wait)
    page.view.table.selectRow(0)
    assert evil in rows(page.view.table)[0] and page.view.highlighted() == f"{evil} fim da fala"
    for label in page.findChildren(QLabel):
        assert label.textFormat() == Qt.TextFormat.PlainText or "<" not in label.text()


# -- resumo único --------------------------------------------------------------
def test_overview_has_its_own_preview_and_only_proven_items(make_page, wait, tmp_path):
    data = JsonData(tmp_path / "dados.json")
    ai = FakeAI(REPLY, {"resumo": "Fecharam com a Acme."})
    page = make_page(ai, data)
    paste(page)
    ask(page, wait)
    page.overview_ai.run_button.click()
    preview = page.overview_ai.preview.toPlainText()
    assert len(ai.sent) == 1 and "Fechar com a Acme" in preview and "Rever o preço" not in preview
    wait(page.overview_ai.send_now())
    assert ai.sent[1][1]["content"] == preview
    assert page.overview_text.toPlainText() == "Fecharam com a Acme."
    assert "Fecharam com a Acme." in page.exported()
    page.view.table.selectRow(0)
    page.view.text.setPlainText("Outro texto")
    assert "mudaram depois" in page.overview_status.text() and "mudaram depois" in page.exported()
    page.shutdown()
    other = make_page(ai, data)
    other.open_button.click()
    assert other.overview_text.toPlainText() == "Fecharam com a Acme."
    assert "mudaram depois" in other.overview_status.text()


def test_changing_an_item_closes_the_overview_preview(make_page, wait):
    page = make_page(FakeAI())
    paste(page)
    ask(page, wait)
    page.overview_ai.run_button.click()
    page.view.table.selectRow(0)
    page.view.remove_button.click()
    assert page.overview_ai.preview_box.isHidden() and page.overview_ai.send_now() is None


# -- o que fica guardado -------------------------------------------------------
def test_delete_erases_everything(make_page, wait, tmp_path, answers):
    path = tmp_path / "dados.json"
    page = make_page(FakeAI(), JsonData(path))
    paste(page)
    ask(page, wait)
    assert "Acme" in path.read_text("utf-8")
    answers.accept = False
    page.forget_button.click()
    assert page.drafts.exists()
    answers.accept = True
    page.review.appendPlainText("[00:16:00] Ainda não guardado.")
    page.forget_button.click()
    assert not page.drafts.exists() and "Acme" not in path.read_text("utf-8")
    assert page.review_card.isHidden() and page.result_card.isHidden()
    assert not page.review.toPlainText() and not page.view.speech.toPlainText()
    page.shutdown()  # e nada volta ao sair
    assert not page.drafts.exists()


def test_another_meeting_asks_before_taking_the_place(make_page, answers):
    page = make_page()
    paste(page)
    assert not answers.asked
    answers.accept = False
    paste(page, "[00:00:01] Outra reunião.")
    assert "Só uma reunião fica guardada" in answers.asked[0]
    assert "Acme" in page.review.toPlainText() and page.paste.toPlainText()


def test_unreadable_saved_meeting_can_be_deleted(make_page, tmp_path):
    data = JsonData(tmp_path / "dados.json")
    data.set("reuniao", {"lines": 3})
    page = make_page(None, data)
    assert "não pôde ser lida" in page.saved_status.text() and page.open_button.isHidden()
    page.forget_saved_button.click()
    assert data.get("reuniao") is None and page.saved_card.isHidden()


def test_failure_to_keep_does_not_stop_the_work(make_page, wait, monkeypatch):
    page = make_page(FakeAI())

    def full(*args):
        raise OSError("disco cheio")

    monkeypatch.setattr(page.ctx.data, "set", full)
    paste(page)
    assert "Não foi possível guardar" in page.kept_status.text()
    ask(page, wait)
    assert page.view.table.rowCount() == 2


def test_the_screen_is_honest_about_what_is_kept(make_page, tmp_path):
    assert ui.NOT_KEPT in shown_all(make_page())
    assert ui.KEPT in shown_all(make_page(None, JsonData(tmp_path / "dados.json")))


def shown_all(page):
    return "\n".join(label.text() for label in page.findChildren(QLabel))


def test_opening_does_not_import_heavy_libraries():
    code = (
        "import sys; import featherbox.tools.ata_reuniao.ui; "
        "print([m for m in ('numpy','ctranslate2','tokenizers','httpx') if m in sys.modules])"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=60
    )
    assert result.stdout.strip() == "[]", result.stderr


# -- dentro do app -------------------------------------------------------------
def test_in_the_app_everything_is_kept_encrypted(
    qtbot, make_services, fake_deepseek, wait, tmp_path
):
    fake_deepseek.reply = json.dumps(REPLY)
    services = make_services(deepseek_base_url=fake_deepseek.url, deepseek_api_key="chave-falsa")
    page = services.registry.page_class("ata_reuniao")(services.page_context("ata_reuniao"))
    qtbot.addWidget(page)
    assert page.saved_card.isHidden()
    paste(page)
    page.reviewed.setChecked(True)
    page.ai.run_button.click()
    preview = page.ai.preview.toPlainText()
    wait(page.ai.send_now())
    [request] = fake_deepseek.requests
    assert request["model"] == "deepseek-flash" and request["messages"][1]["content"] == preview
    assert page.view.table.rowCount() == 2 and services.trash.count_pending() == 0
    page.shutdown()
    services.shutdown()  # solta o banco para poder ler o arquivo
    files = [path for path in (tmp_path / "dados").rglob("*") if path.is_file()]
    assert files
    for path in files:
        assert b"Acme" not in path.read_bytes(), path.name
    again = make_services()
    other = again.registry.page_class("ata_reuniao")(again.page_context("ata_reuniao"))
    qtbot.addWidget(other)
    other.open_button.click()
    assert other.view.table.rowCount() == 2 and "Acme" in other.review.toPlainText()
    other.forget_button.click()
    assert again.db.execute("SELECT count(*) FROM tool_data")[0][0] == 0
    other.shutdown()
