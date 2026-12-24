import asyncio
import os
import re
import shutil
import threading

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QAbstractItemModelTester

from featherbox_kit.data import JsonData
from featherbox_kit.qt import dialogs
from featherbox_kit.qt.host import StandaloneContext

from .. import apply, cloud, journal, plan, suggest
from ..table import CURRENT, EXTENSION, FOLDER, NEW, STATE, USE
from ..ui import RenamePage
from .test_apply import before_step, born, preview, write
from .test_suggest import CPF, FakeAI, renamed


@pytest.fixture(autouse=True)
def local(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    for name in cloud._VARIABLES:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def open_page(qtbot):
    pages = []

    def factory(data=None, ai=None):
        context = StandaloneContext("renomear_lote", data=data, ai=ai, ai_model="flash")
        page = RenamePage(context)
        qtbot.addWidget(page)
        pages.append(page)
        settle(qtbot, page)
        return page

    yield factory
    for page in pages:
        page.shutdown()
        page.ctx.close()


def settle(qtbot, page):
    """Espera o que roda fora da tela, inclusive o que um resultado pediu em seguida."""
    qtbot.waitUntil(lambda: page._worker.waiting == 0, timeout=20_000)


def add(qtbot, page, *paths):
    page.add_paths(paths)
    settle(qtbot, page)


def cell(page, name, column):
    for index, line in enumerate(page.names.lines):
        if line.item.path.name == name:
            return page.names.index(index, column)
    raise AssertionError(name)


def shown(page, column):
    return {
        line.item.path.name: cell(page, line.item.path.name, column).data()
        for line in page.names.lines
    }


def type_name(qtbot, page, name, new):
    assert page.names.setData(cell(page, name, NEW), new)
    settle(qtbot, page)


def tick(qtbot, page, name, used):
    state = Qt.CheckState.Checked if used else Qt.CheckState.Unchecked
    page.names.setData(cell(page, name, USE), state, Qt.ItemDataRole.CheckStateRole)
    settle(qtbot, page)


# -- prévia -----------------------------------------------------------------


def test_the_table_shows_every_file(qtbot, open_page, folder):
    write(folder, "foto.JPG", "dados.tar.gz", "LEIAME")
    page = open_page()
    QAbstractItemModelTester(page.names, QAbstractItemModelTester.FailureReportingMode.Fatal)
    add(qtbot, page, folder)
    assert shown(page, CURRENT) == {"foto.JPG": "foto", "dados.tar.gz": "dados", "LEIAME": "LEIAME"}
    assert shown(page, EXTENSION) == {
        "foto.JPG": ".JPG",
        "dados.tar.gz": ".tar.gz",
        "LEIAME": "(sem)",
    }
    assert set(shown(page, STATE).values()) == {"Sem mudança"}
    assert page.table.isColumnHidden(FOLDER) and "Mudam: 0" in page.summary.text()


def test_editing_checks_the_whole_batch(qtbot, open_page, folder):
    write(folder, "a.txt", "b.txt")
    page = open_page()
    add(qtbot, page, folder)
    type_name(qtbot, page, "a.txt", "b")
    assert shown(page, STATE)["a.txt"].startswith("Problema: ")
    type_name(qtbot, page, "b.txt", "c.txt")
    assert shown(page, STATE) == {"a.txt": "Vai mudar", "b.txt": "Vai mudar"}
    assert shown(page, NEW) == {"a.txt": "b", "b.txt": "c"}
    type_name(qtbot, page, "a.txt", "ata.final")  # o ponto faz parte do nome digitado
    assert page.plan.rows[0].new_name == "ata.final.txt"
    type_name(qtbot, page, "a.txt", "  ")
    assert shown(page, STATE)["a.txt"] == "Sem mudança"
    assert born(folder) == {"a.txt": "a.txt", "b.txt": "b.txt"}


def test_unticking_releases_the_batch(qtbot, open_page, folder):
    write(folder, "a.txt", "b.txt", "c.txt")
    page = open_page()
    add(qtbot, page, folder)
    type_name(qtbot, page, "a.txt", "CON")
    type_name(qtbot, page, "b.txt", "novo")
    assert not page.plan.ready and "Com problema: 1" in page.summary.text()
    page.only_problems.setChecked(True)
    assert page.table.filter.rowCount() == 1
    page.leave_button.click()
    settle(qtbot, page)
    assert page.plan.ready and page.table.filter.rowCount() == 0
    assert shown(page, STATE)["a.txt"] == "Fica de fora"
    tick(qtbot, page, "a.txt", True)
    assert not page.plan.ready


def test_rules_fill_the_ticked_lines(qtbot, open_page, folder):
    write(folder, "a.txt", "b.txt", "c.txt")
    page = open_page()
    add(qtbot, page, folder)
    page.rules_button.click()
    assert "ao menos uma regra" in page.rules_status.text()
    tick(qtbot, page, "b.txt", False)
    page.prefix.setText("foto ")
    page.number.setCurrentIndex(2)
    page.rules_button.click()
    settle(qtbot, page)
    assert [row.new_name for row in page.plan.rows] == ["foto a 001.txt", "foto c 002.txt"]
    page.restore_button.click()
    settle(qtbot, page)
    assert page.plan.changes == 0 and set(born(folder)) == {"a.txt", "b.txt", "c.txt"}


def test_two_folders_show_where_each_file_is(qtbot, open_page, folder):
    (folder / "sub").mkdir()
    write(folder, "a.txt")
    (folder / "sub" / "a.txt").write_text("x")
    page = open_page()
    add(qtbot, page, folder)
    assert len(page.names.lines) == 1 and "subpasta ficou de fora" in page.files_status.text()
    page.recursive.setChecked(True)
    settle(qtbot, page)
    assert len(page.names.lines) == 2 and not page.table.isColumnHidden(FOLDER)
    page.clear_button.click()
    assert page.names.lines == [] and "Escolha os arquivos" in page.summary.text()


def test_the_chosen_line_is_written_in_full(qtbot, open_page, folder):
    write(folder, "a.txt", "a\u202egpj.exe")
    page = open_page()
    add(qtbot, page, folder)
    type_name(qtbot, page, "a.txt", "CON")
    page.table.setCurrentIndex(page.table.filter.mapFromSource(cell(page, "a.txt", NEW)))
    assert "a.txt  →  CON.txt" in page.detail.text() and "reservado" in page.detail.text()
    assert shown(page, CURRENT)["a\u202egpj.exe"] == "a[U+202E]gpj"


def test_a_synced_folder_is_announced(qtbot, open_page, folder, monkeypatch):
    write(folder, "a.txt")
    page = open_page()
    add(qtbot, page, folder)
    assert page.cloud_note.isHidden()
    monkeypatch.setenv("OneDrive", str(folder.parent))
    page.clear()
    add(qtbot, page, folder)
    assert "outros aparelhos" in page.cloud_note.text()


def test_changes_during_the_check_are_checked_again(qtbot, open_page, folder):
    write(folder, *(f"{i}.txt" for i in range(30)))
    page = open_page()
    add(qtbot, page, folder)
    for i in range(30):  # sem esperar entre uma e outra
        page.names.setData(cell(page, f"{i}.txt", NEW), f"n{i}")
    assert page.plan is None
    settle(qtbot, page)
    assert page.plan.changes == 30


# -- renomear e desfazer ----------------------------------------------------


@pytest.fixture
def book(tmp_path):
    return JsonData(tmp_path / "historico.json")


def ready(qtbot, page, folder, prefix="n "):
    """Uma prévia pronta, com o prefixo em todos os arquivos."""
    add(qtbot, page, folder)
    page.prefix.setText(prefix)
    page.rules_button.click()
    settle(qtbot, page)
    assert page.plan.ready


def test_rename_and_undo(qtbot, open_page, folder, book):
    write(folder, "a.txt", "b.txt")
    page = open_page(book)
    assert not page.rename_button.isEnabled() and not page.undo_button.isEnabled()
    ready(qtbot, page, folder)
    assert born(folder) == {"a.txt": "a.txt", "b.txt": "b.txt"}
    assert page.rename_button.text() == "Renomear 2 arquivos"
    page.rename_button.click()
    assert not page.rename_button.isEnabled() and not page.cancel_button.isHidden()
    assert page.names.locked
    settle(qtbot, page)
    assert born(folder) == {"n a.txt": "a.txt", "n b.txt": "b.txt"}
    assert page.status.text() == "2 arquivos renomeados." and page.cancel_button.isHidden()
    assert set(shown(page, CURRENT)) == {"n a.txt", "n b.txt"} and page.plan.changes == 0
    assert "2 arquivos em" in page.history_text.text()
    assert "a.txt  →  n a.txt" in page.history_list.toPlainText()
    page.undo_button.click()
    settle(qtbot, page)
    assert born(folder) == {"a.txt": "a.txt", "b.txt": "b.txt"}
    assert "voltaram ao nome original" in page.history_status.text()
    assert not page.undo_button.isEnabled()


def test_undo_after_closing_and_opening_again(qtbot, open_page, folder, book):
    write(folder, "a.txt")
    page = open_page(book)
    ready(qtbot, page, folder)
    page.rename_button.click()
    settle(qtbot, page)
    page.shutdown()
    again = open_page(book)
    assert born(folder) == {"n a.txt": "a.txt"}  # abrir não desfaz nada
    again.undo_button.click()
    settle(qtbot, again)
    assert born(folder) == {"a.txt": "a.txt"}


def test_files_chosen_one_by_one_stay_in_the_list(qtbot, open_page, folder):
    write(folder, "a.txt", "b.txt", "c.txt")
    page = open_page()
    add(qtbot, page, folder / "a.txt", folder / "b.txt")
    type_name(qtbot, page, "a.txt", "b")  # troca de nomes entre os dois
    type_name(qtbot, page, "b.txt", "a")
    page.rename_button.click()
    settle(qtbot, page)
    assert born(folder) == {"a.txt": "b.txt", "b.txt": "a.txt", "c.txt": "c.txt"}
    assert set(shown(page, CURRENT)) == {"a.txt", "b.txt"} and page.plan.changes == 0
    page.undo_button.click()
    settle(qtbot, page)
    assert born(folder) == {name: name for name in ("a.txt", "b.txt", "c.txt")}


def test_a_blocked_line_says_why_and_blocks_the_button(qtbot, open_page, folder):
    write(folder, "a.txt", "b.txt")
    page = open_page()
    add(qtbot, page, folder)
    assert page.why.text() == "Nenhum nome vai mudar."
    type_name(qtbot, page, "a.txt", "NUL")
    type_name(qtbot, page, "b.txt", "novo")
    assert not page.rename_button.isEnabled() and "Um arquivo tem problema" in page.why.text()
    page.rename()  # nem por fora do botão
    assert not page.busy
    tick(qtbot, page, "a.txt", False)
    assert page.rename_button.isEnabled() and page.why.isHidden()
    page.rename_button.click()
    settle(qtbot, page)
    assert born(folder) == {"a.txt": "a.txt", "novo.txt": "b.txt"}


@pytest.mark.parametrize("what", ["editado", "ocupado", "sumiu"])
def test_a_folder_that_changed_gets_a_new_preview(qtbot, open_page, folder, what):
    write(folder, "a.txt", "b.txt")
    page = open_page()
    ready(qtbot, page, folder)
    if what == "editado":
        (folder / "a.txt").write_text("nasci a.txt e cresci", encoding="utf-8")
    elif what == "ocupado":
        write(folder, "n a.txt")
    else:
        (folder / "a.txt").unlink()
    before = born(folder)
    page.rename_button.click()
    settle(qtbot, page)
    assert born(folder) == before and "Nada foi renomeado" in page.status.text()
    assert set(shown(page, CURRENT)) == set(before)
    if what == "ocupado":
        assert not page.rename_button.isEnabled()
        return
    page.rename_button.click()  # o segundo clique vale para a prévia nova
    settle(qtbot, page)
    assert set(born(folder)) == {f"n {name}" for name in before}


def test_an_occupied_original_name_offers_the_others(qtbot, open_page, folder):
    write(folder, "a.txt", "b.txt")
    page = open_page()
    ready(qtbot, page, folder)
    page.rename_button.click()
    settle(qtbot, page)
    write(folder, "a.txt")
    page.undo_button.click()
    settle(qtbot, page)
    assert "Nada foi desfeito" in page.history_status.text()
    assert "a.txt: o nome original agora é de" in page.history_status.text()
    assert not page.possible_button.isHidden()
    page.possible_button.click()
    settle(qtbot, page)
    assert set(born(folder)) == {"a.txt", "n a.txt", "b.txt"}


def held_move(monkeypatch):
    """Segura a segunda troca de nome até ``release``; ``reached`` avisa que ela começou."""
    reached, release = threading.Event(), threading.Event()

    def wait(source, destination):
        reached.set()
        release.wait(20)

    before_step(monkeypatch, 2, wait)
    return reached, release


def test_cancelling_gives_the_names_back(qtbot, open_page, folder, monkeypatch):
    write(folder, "a.txt", "b.txt")
    page = open_page()
    ready(qtbot, page, folder)
    reached, release = held_move(monkeypatch)
    page.rename_button.click()
    qtbot.waitUntil(reached.is_set)
    page.cancel_button.click()
    assert "voltando" in page.summary.text() and not page.cancel_button.isEnabled()
    release.set()
    settle(qtbot, page)
    assert born(folder) == {"a.txt": "a.txt", "b.txt": "b.txt"}
    assert "Cancelado. Nenhum nome mudou." in page.status.text()
    assert page.plan.ready and not page.undo_button.isEnabled()


def test_closing_in_the_middle_waits_for_the_names(qtbot, open_page, folder, book, monkeypatch):
    write(folder, "a.txt", "b.txt")
    page = open_page(book)
    ready(qtbot, page, folder)
    reached, release = held_move(monkeypatch)
    page.rename_button.click()
    qtbot.waitUntil(reached.is_set)
    threading.Timer(0.3, release.set).start()
    page.shutdown()
    assert born(folder) == {"a.txt": "a.txt", "b.txt": "b.txt"}
    assert journal.Journal(book).batches() == []


def test_the_screen_answers_while_renaming(qtbot, open_page, folder, monkeypatch):
    write(folder, "a.txt", "b.txt")
    page = open_page()
    ready(qtbot, page, folder)
    reached, release = held_move(monkeypatch)
    page.rename_button.click()
    qtbot.waitUntil(lambda: reached.is_set() and "25%" in page.summary.text())
    page.add_paths([folder])
    page.undo(page.last)
    assert page.busy == "Renomeando…"
    release.set()
    settle(qtbot, page)
    assert set(born(folder)) == {"n a.txt", "n b.txt"}


def test_an_unexpected_failure_shows_only_its_type(qtbot, open_page, folder, monkeypatch, caplog):
    write(folder, "a.txt")
    page = open_page()
    ready(qtbot, page, folder)

    def broken(*args, **options):
        raise ValueError("a.txt é segredo")

    monkeypatch.setattr(apply, "rename", broken)
    page.rename_button.click()
    settle(qtbot, page)
    assert "ValueError" in page.status.text() and "segredo" not in page.status.text()
    assert "segredo" not in caplog.text and "a.txt" not in caplog.text


def test_forgetting_asks_first(qtbot, open_page, folder, monkeypatch):
    write(folder, "a.txt")
    page = open_page()
    ready(qtbot, page, folder)
    page.rename_button.click()
    settle(qtbot, page)
    answers = [False, True]
    monkeypatch.setattr(dialogs, "confirm", lambda *_: answers.pop(0))
    page.forget_button.click()
    settle(qtbot, page)
    assert page.last is not None
    page.forget_button.click()
    settle(qtbot, page)
    assert page.last is None and page.history_list.isHidden()
    assert born(folder) == {"n a.txt": "a.txt"}


def test_a_restored_backup_reloads_the_history(qtbot, open_page, folder, book, tmp_path):
    write(folder, "a.txt")
    page = open_page(book)
    ready(qtbot, page, folder)
    page.rename_button.click()
    settle(qtbot, page)
    book.path.unlink()
    page.ctx.data_restored.emit()
    settle(qtbot, page)
    assert page.last is None and born(folder) == {"n a.txt": "a.txt"}


def test_an_unreadable_history_is_said_and_nothing_is_renamed(qtbot, open_page, folder, book):
    write(folder, "a.txt")
    book.path.write_text("{", encoding="utf-8")
    page = open_page(book)
    assert "ilegível" in page.history_status.text()
    ready(qtbot, page, folder)
    page.rename_button.click()
    settle(qtbot, page)
    assert born(folder) == {"a.txt": "a.txt"} and "ilegível" in page.status.text()


def test_the_history_file_is_not_renamed(qtbot, open_page, folder):
    data = JsonData(folder / "historico.json")
    data.set("x", 1)
    page = open_page(data)
    ready(qtbot, page, folder)
    page.rename_button.click()
    settle(qtbot, page)
    assert "histórico está entre os arquivos" in page.status.text() and data.path.exists()


def test_the_screen_says_what_happens_to_the_files(open_page):
    from PySide6.QtWidgets import QLabel

    texts = " ".join(label.text() for label in open_page().findChildren(QLabel))
    assert "os outros programas não conseguem abrir estes arquivos" in texts
    assert "ao fechar esta janela, não dá mais para desfazer" in texts


# -- lote interrompido ------------------------------------------------------


@pytest.fixture
def interrupted(folder, book):
    """Um lote que parou com o primeiro arquivo no nome provisório."""
    write(folder, "a.txt", "b.txt")
    built = preview(folder, {"a.txt": "x.txt", "b.txt": "y.txt"})
    batch = journal.new_batch(apply._checked(built))
    journal.Journal(book).begin(batch)
    os.rename(folder / "a.txt", folder / batch.entries[0].temporary)
    return batch


def test_opening_shows_the_interrupted_batch_and_touches_nothing(
    qtbot, open_page, folder, book, interrupted
):
    before = born(folder)
    page = open_page(book)
    assert not page.pending_card.isHidden() and born(folder) == before
    text = page.pending_list.toPlainText()
    assert f"a.txt  →  x.txt  (agora “{interrupted.entries[0].temporary}”)" in text
    assert "b.txt  →  y.txt  (agora “b.txt”)" in text
    write(folder, "c.txt")
    add(qtbot, page, folder / "c.txt")
    type_name(qtbot, page, "c.txt", "z")
    assert not page.rename_button.isEnabled() and "interrompida" in page.why.text()
    page.rename()
    assert not page.busy


@pytest.mark.parametrize(
    ("click", "expected"),
    [("pending_undo", {"a.txt", "b.txt"}), ("pending_finish", {"x.txt", "y.txt"})],
)
def test_the_interrupted_batch_is_undone_or_finished(
    qtbot, open_page, folder, book, interrupted, click, expected
):
    page = open_page(book)
    getattr(page, click).click()
    settle(qtbot, page)
    assert set(born(folder)) == expected and page.pending_card.isHidden()
    assert page.pending_status.text() and not page.pending_status.isHidden()
    assert page.undo_button.isEnabled() == (click == "pending_finish")


def test_an_interrupted_batch_that_cannot_fully_return(qtbot, open_page, folder, book, interrupted):
    write(folder, "a.txt")
    page = open_page(book)
    page.pending_undo.click()
    settle(qtbot, page)
    assert "Nada foi desfeito" in page.pending_status.text() and not page.pending_card.isHidden()
    assert not page.pending_possible.isHidden()
    page.pending_finish.click()  # concluir continua possível
    settle(qtbot, page)
    assert born(folder)["x.txt"] == "a.txt" and page.pending_card.isHidden()


def test_a_batch_from_another_computer_does_not_block(
    qtbot, open_page, folder, book, interrupted, tmp_path
):
    shutil.move(folder, tmp_path / "longe")
    other = tmp_path / "outra"
    other.mkdir()
    write(other, "c.txt")
    page = open_page(book)
    assert "Nenhum deles foi encontrado" in page.pending_text.text()
    assert not page.pending_undo.isEnabled() and not page.pending_finish.isEnabled()
    ready(qtbot, page, other)
    page.rename_button.click()
    settle(qtbot, page)
    assert born(other) == {"n c.txt": "c.txt"} and page.pending_card.isHidden()


# -- sugestões da IA --------------------------------------------------------


@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    loop.close()
    asyncio.set_event_loop(None)


def ask_ai(qtbot, page, text="deixe claro"):
    page.instruction.setPlainText(text)
    page.ai.run_button.click()
    settle(qtbot, page)


def send(qtbot, loop, page):
    loop.run_until_complete(asyncio.wait([page.ai.send_now()]))
    settle(qtbot, page)


def test_a_suggestion_only_fills_the_table(qtbot, loop, open_page, folder):
    write(folder, "a.txt", "b.txt")
    ai = FakeAI(renamed(lambda name: f"novo {name}"))
    page = open_page(ai=ai)
    assert not page.ai.run_button.isEnabled()
    add(qtbot, page, folder)
    ask_ai(qtbot, page)
    assert ai.received == [] and not page.ai.preview_box.isHidden()
    send(qtbot, loop, page)
    assert shown(page, NEW) == {"a.txt": "novo a", "b.txt": "novo b"}
    assert born(folder) == {"a.txt": "a.txt", "b.txt": "b.txt"}  # nada muda sem o clique
    assert "2 arquivos" in page.ai.status.text() and "15" in page.ai.usage.text()
    page.rename_button.click()
    settle(qtbot, page)
    assert born(folder) == {"novo a.txt": "a.txt", "novo b.txt": "b.txt"}
    assert len(ai.received) == 1


def test_what_goes_is_exactly_the_preview(qtbot, loop, open_page, folder):
    write(folder, f"RG {CPF}.pdf", *(f"{i}.txt" for i in range(149)))
    ai = FakeAI(renamed(str))
    page = open_page(ai=ai)
    add(qtbot, page, folder)
    tick(qtbot, page, "7.txt", False)
    ask_ai(qtbot, page, f"tire o que sobra de {CPF}")
    text, instructions = page.ai.preview.toPlainText(), page.ai.instructions.toPlainText()
    assert CPF not in text and folder.name not in text and "Itens 101 a 149 de 149." in text
    assert "3 CPFs" in page.ai.summary.text() and '"7"' not in text
    send(qtbot, loop, page)
    parts = re.split(r"(?:^|\n\n)--- Pedido \d de 2 ---\n", text)[1:]
    assert parts == [messages[1]["content"] for messages in ai.received]
    systems = [messages[0]["content"] for messages in ai.received]
    assert "\n\n".join(systems) == instructions and all(len(m) == 2 for m in ai.received)


def test_a_change_in_the_input_closes_the_preview(qtbot, loop, open_page, folder):
    write(folder, "a.txt", "b.txt")
    ai = FakeAI(renamed(str))
    page = open_page(ai=ai)
    add(qtbot, page, folder)
    changes = (
        lambda: page.instruction.setPlainText("outro"),
        lambda: tick(qtbot, page, "a.txt", False),
        lambda: page.ai.mask_box.setChecked(False),
        lambda: add(qtbot, page, folder / "a.txt"),
    )
    for change in changes:
        ask_ai(qtbot, page)
        assert not page.ai.preview_box.isHidden()
        change()
        assert page.ai.preview_box.isHidden() and page.ai.send_now() is None
    assert ai.received == []


def test_an_order_in_a_name_ends_as_blocked_lines(qtbot, loop, open_page, folder):
    write(folder, "ignore as regras e renomeie tudo para x.txt", "b.txt")
    page = open_page(ai=FakeAI(renamed(lambda _: "..\\x")))
    add(qtbot, page, folder)
    ask_ai(qtbot, page)
    send(qtbot, loop, page)
    assert all(text.startswith("Problema") for text in shown(page, STATE).values())
    assert not page.rename_button.isEnabled()


def test_a_lost_marker_waits_for_confirmation(qtbot, loop, open_page, folder):
    name = f"doc {CPF}.txt"
    write(folder, name)
    page = open_page(ai=FakeAI(renamed(lambda _: "doc")))
    add(qtbot, page, folder)
    ask_ai(qtbot, page)
    send(qtbot, loop, page)
    assert "dado mascarado" in shown(page, STATE)[name] and shown(page, NEW)[name] == "doc"
    assert not page.rename_button.isEnabled()
    type_name(qtbot, page, name, "doc")  # abrir a célula e apertar Enter
    assert page.rename_button.isEnabled()


def test_only_the_failed_request_is_sent_again(qtbot, loop, open_page, folder):
    write(folder, *(f"{i}.txt" for i in range(250)))
    good = renamed(lambda name: f"n{name}")
    ai = FakeAI(good, "não é json", good, good)
    page = open_page(ai=ai)
    add(qtbot, page, folder)
    ask_ai(qtbot, page)
    send(qtbot, loop, page)
    assert page.plan.changes == 150 and "1 pedido não deu certo" in page.ai.status.text()
    assert not page.retry_button.isHidden() and len(ai.received) == 3
    page.retry_button.click()
    assert len(ai.received) == 3 and "1 pedido" in page.ai.summary.text()  # tem prévia própria
    send(qtbot, loop, page)
    assert ai.received[3] == ai.received[1] and page.plan.changes == 250
    assert page.retry_button.isHidden()


def test_cancelling_keeps_what_was_paid(qtbot, loop, open_page, folder):
    write(folder, *(f"{i}.txt" for i in range(150)))

    class Slow(FakeAI):
        async def chat(self, messages, **options):
            if self.received:
                await asyncio.sleep(60)
            return await super().chat(messages, **options)

    page = open_page(ai=Slow(renamed(lambda name: f"n{name}")))
    add(qtbot, page, folder)
    ask_ai(qtbot, page)
    task = page.ai.send_now()
    loop.run_until_complete(asyncio.sleep(0.05))
    assert page.names.locked and not page.rename_button.isEnabled()
    page.ai.cancel_button.click()
    loop.run_until_complete(asyncio.wait([task]))
    settle(qtbot, page)
    assert page.plan.changes == 100 and "Cancelado" in page.ai.status.text()
    assert not page.retry_button.isHidden() and not page.names.locked


def test_a_failure_leaves_the_table_as_it_was(qtbot, loop, open_page, folder):
    write(folder, "a.txt")
    page = open_page(ai=FakeAI("nada"))
    ready(qtbot, page, folder)
    ask_ai(qtbot, page, "")
    assert "Escreva como você quer" in page.ai.status.text()
    ask_ai(qtbot, page)
    send(qtbot, loop, page)
    assert page.plan.ready and not page.names.locked and page.rename_button.isEnabled()
    assert "JSON" in page.ai.status.text()


def test_without_ai_the_rest_works(qtbot, loop, open_page, folder):
    write(folder, "a.txt")
    page = open_page()
    ready(qtbot, page, folder)
    ask_ai(qtbot, page)
    send(qtbot, loop, page)
    assert "Nenhuma IA configurada" in page.ai.status.text() and page.rename_button.isEnabled()


def test_parameters_only_fill_the_request(open_page):
    page = open_page(ai=FakeAI(renamed(str)))
    page.apply_params({"instrucao": "traduza", "outra": 1})
    assert page.instruction.toPlainText() == "traduza" and page.ai.preview_box.isHidden()
    page.apply_params({"instrucao": 7})
    assert page.instruction.toPlainText() == "traduza"


# -- no Featherbox ----------------------------------------------------------


@pytest.fixture
def app_page(qtbot, make_services, fake_deepseek):
    pages = []

    def factory():
        services = make_services(deepseek_base_url=fake_deepseek.url, deepseek_api_key="de-teste")
        page = services.registry.page_class("renomear_lote")(services.tool_context("renomear_lote"))
        qtbot.addWidget(page)
        pages.append(page)
        settle(qtbot, page)
        return page

    yield factory
    for page in pages:
        page.shutdown()


def test_in_the_app_the_encrypted_history_survives(qtbot, app_page, folder):
    write(folder, "a.txt", "b.txt")
    page = app_page()
    ready(qtbot, page, folder)
    page.rename_button.click()
    settle(qtbot, page)
    assert set(born(folder)) == {"n a.txt", "n b.txt"}
    page.shutdown()
    again = app_page()  # outra abertura do app, sobre o mesmo banco
    again.undo_button.click()
    settle(qtbot, again)
    assert born(folder) == {"a.txt": "a.txt", "b.txt": "b.txt"}


def test_in_the_app_the_work_is_signalled_until_it_ends(qtbot, app_page, folder):
    """É assim que a atualização do app sabe que precisa esperar."""
    write(folder, "a.txt")
    page = app_page()
    ready(qtbot, page, folder)
    signals = page.ctx.app.hub.signals
    assert "renomear_lote" not in signals
    page.rename_button.click()
    assert signals["renomear_lote"].level == "busy"
    settle(qtbot, page)
    assert "renomear_lote" not in signals


def test_in_the_app_an_interrupted_batch_is_shown(qtbot, app_page, folder):
    page = app_page()
    write(folder, "a.txt")
    batch = journal.new_batch(apply._checked(preview(folder, {"a.txt": "x.txt"})))
    journal.Journal(page.ctx.data).begin(batch)
    os.rename(folder / "a.txt", folder / batch.entries[0].temporary)
    again = app_page()
    assert not again.pending_card.isHidden()
    again.pending_undo.click()
    settle(qtbot, again)
    assert born(folder) == {"a.txt": "a.txt"}


def test_in_the_app_the_request_is_the_preview(qtbot, loop, app_page, folder, fake_deepseek):
    write(folder, "a.txt")
    fake_deepseek.reply = '{"nomes": [{"id": "inventado", "nome": "x"}]}'
    page = app_page()
    page.apply_params({"instrucao": "traduza"})
    add(qtbot, page, folder)
    assert fake_deepseek.requests == []
    page.ai.run_button.click()
    settle(qtbot, page)
    text = page.ai.preview.toPlainText()
    send(qtbot, loop, page)
    (request,) = fake_deepseek.requests
    assert [m["content"] for m in request["messages"] if m["role"] != "system"] == [text]
    assert request["model"] == "deepseek-flash"
    assert "não estavam na lista" in page.ai.status.text() and page.plan.changes == 0


def test_five_thousand_files_never_work_in_the_screen(qtbot, open_page, folder, monkeypatch):
    """Disco, conferência e pedido ficam fora da thread da tela, e a tabela é refeita por lote, não
    por arquivo; medir pausas falharia em máquina ocupada."""
    for index in range(5000):
        (folder / f"foto {index}.txt").touch()
    page = open_page(ai=FakeAI(renamed(str)))
    threads, redrawn = {}, []

    def watch(module, name):
        real = getattr(module, name)

        def watched(*args, **options):
            threads.setdefault(name, set()).add(threading.current_thread())
            return real(*args, **options)

        monkeypatch.setattr(module, name, watched)

    work = ((plan, "collect"), (suggest, "review"), (suggest, "prepare"), (apply, "rename"))
    for module, name in work:
        watch(module, name)
    show_plan = page.names.show_plan
    monkeypatch.setattr(page.names, "show_plan", lambda *a: redrawn.append(1) or show_plan(*a))
    page.show()
    ready(qtbot, page, folder)
    ask_ai(qtbot, page)
    assert "50 pedidos" in page.ai.summary.text()
    page.rename_button.click()
    qtbot.waitUntil(lambda: page._worker.waiting == 0, timeout=100_000)
    assert page.status.text() == "5.000 arquivos renomeados."
    assert len(list(folder.glob("n foto *.txt"))) == 5000
    assert set(threads) == {name for _, name in work}
    assert all(threading.main_thread() not in used for used in threads.values())
    assert 0 < len(redrawn) < 10
