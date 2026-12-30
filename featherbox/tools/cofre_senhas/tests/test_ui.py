"""Tela do cofre. Só senhas fictícias; área de transferência e sessão do Windows simuladas."""

import asyncio
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from loguru import logger
from PySide6.QtCore import Qt
from PySide6.QtGui import QHideEvent
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QListWidget, QPlainTextEdit, QWidget

from featherbox.services.backup import AutoBackup, BackupManager
from featherbox.ui.main_window import MainWindow
from featherbox_kit.data import JsonData, MemoryData
from featherbox_kit.files import FileError, exclusive
from featherbox_kit.qt.clipboard import SecretClipboard
from featherbox_kit.qt.host import StandaloneContext

from .. import ui
from ..logic import Entry, KdfParams, Vault
from ..session import AutoLock

MINIMUM = KdfParams(memory_kib=65_536, iterations=3, lanes=4)
MASTER = "mestra-ficticia-123"
OTHER = "outra-ficticia-456"
BANK = Entry(
    "",
    "Banco Inventado",
    "fulana.ficticia",
    "S3nh@-do-banco",
    "https://banco.exemplo.test",
    "código de recuperação 987654",
)
MAIL = Entry("", "Correio Imaginário", "beltrano", "S3nh@-do-correio")
SECRETS = [
    text
    for entry in (BANK, MAIL)
    for text in (entry.title, entry.username, entry.password, entry.url, entry.notes)
    if text
] + [MASTER, OTHER]


class Runner:
    """No lugar de run_async: executa na hora ou, com ``hold``, quando o teste mandar."""

    def __init__(self):
        self.hold = False
        self.pending = []

    def __call__(self, coroutine, on_done=None, on_error=None):
        assert on_error, "sem on_error, o app registraria a exceção inteira"
        self.pending.append((coroutine, on_done, on_error))
        if not self.hold:
            self.finish()
        return SimpleNamespace(set_name=lambda _name: None)  # o app dá nome à tarefa devolvida

    def finish(self):
        while self.pending:
            self._run(*self.pending.pop(0))()

    def start(self):
        """Executa de verdade em paralelo; chame o retorno para entregar o resultado."""
        box = []
        job = self.pending.pop(0)
        thread = threading.Thread(target=lambda: box.append(self._run(*job)))
        thread.start()

        def deliver():
            thread.join(20)
            box[0]()

        return deliver

    @staticmethod
    def _run(coroutine, on_done, on_error):
        try:
            result = asyncio.run(coroutine)
        except Exception as error:
            return lambda error=error: on_error(error)
        return lambda: on_done(result)


class FakeClipboard:
    """No lugar da área de transferência do usuário, que nenhum teste pode ler nem apagar."""

    def __init__(self):
        self.data = None

    def setMimeData(self, data):
        self.data = data

    def mimeData(self):
        return self.data

    def text(self):
        return self.data.text() if self.data else ""

    def clear(self):
        self.data = None


@pytest.fixture(autouse=True)
def clipboard(monkeypatch):
    fake = FakeClipboard()
    monkeypatch.setattr(
        ui, "SecretClipboard", lambda **options: SecretClipboard(clipboard=fake, **options)
    )
    return fake


class Computer:
    """O relógio e a sessão do Windows, simulados."""

    now = 0.0
    locked: bool | None = False


@pytest.fixture(autouse=True)
def computer(monkeypatch):
    fake = Computer()
    monkeypatch.setattr(
        ui, "AutoLock", lambda: AutoLock(clock=lambda: fake.now, session=lambda: fake.locked)
    )
    return fake


@pytest.fixture(autouse=True)
def cheap_vault(monkeypatch):
    monkeypatch.setattr(ui.VaultPage, "params", MINIMUM)


@pytest.fixture
def make_page(qtbot, monkeypatch):
    pages = []

    def factory(data=None):
        context = StandaloneContext("cofre_senhas", data=data)
        context.runner = Runner()
        context.changes = []
        monkeypatch.setattr(context, "run_async", context.runner)
        monkeypatch.setattr(context, "confirm_change", lambda: context.changes.append(1))
        page = ui.VaultPage(context)
        qtbot.addWidget(page)
        page.show()
        pages.append((page, context))
        return page

    yield factory
    for page, context in pages:
        page.shutdown()
        context.close()


def filled(data, *entries):
    vault = Vault(data, params=MINIMUM)
    vault.create(MASTER)
    for entry in entries:
        vault.add(entry)
    return data


def open_vault(page, password=MASTER):
    page.password.setText(password)
    page.unlock()


def everything(root):
    """Todo texto guardado nos widgets, visíveis ou não, e nas janelas que ainda existem."""
    roots = {root, *QApplication.topLevelWidgets()}
    widgets = {w for top in roots for w in (top, *top.findChildren(QWidget))}
    found = []
    for widget in widgets:
        found += [widget.toolTip(), widget.windowTitle(), widget.accessibleName()]
        if isinstance(widget, QLineEdit | QLabel):
            found.append(widget.text())
        if isinstance(widget, QLineEdit):
            assert not widget.isUndoAvailable() or widget.text()
        elif isinstance(widget, QPlainTextEdit):
            found.append(widget.toPlainText())
            assert not widget.document().isUndoAvailable() or widget.toPlainText()
        elif isinstance(widget, QListWidget):
            for index in range(widget.count()):
                item = widget.item(index)
                found += [item.text(), item.toolTip(), str(item.data(256))]
    return "\n".join(found)


def assert_locked(page):
    assert not page.vault.is_open and page.open_panel.isHidden()
    text = everything(page)
    assert [secret for secret in SECRETS if secret in text] == []


# -- criar e abrir ------------------------------------------------------------------
def test_create_requires_understanding_and_warns_first(make_page):
    page = make_page()
    assert page.create_panel.isVisible() and page.unlock_panel.isHidden()
    text = everything(page)
    assert "ninguém recupera estas senhas: nem o Featherbox, nem o backup." in text
    assert "some ao fechar" in text
    page.new_password.setText(MASTER)
    page.new_repeat.setText(MASTER)
    assert not page.create_button.isEnabled()
    page.create_vault()
    page.new_repeat.returnPressed.emit()
    assert not page.vault.exists

    page.understood.setChecked(True)
    page.create_button.click()
    assert page.vault.is_open and page.open_panel.isVisible() and page.create_panel.isHidden()
    assert page.ctx.changes == [1]
    assert MASTER not in everything(page)


@pytest.mark.parametrize("password,repeat", [("curta", "curta"), (MASTER, OTHER), ("", "")])
def test_weak_or_mistyped_master_password_creates_nothing(make_page, password, repeat):
    page = make_page()
    page.understood.setChecked(True)
    page.new_password.setText(password)
    page.new_repeat.setText(repeat)
    page.create_vault()
    assert not page.vault.exists and page.status.property("level") == "error"


def test_open_with_the_right_password_only(make_page):
    page = make_page(filled(MemoryData(), BANK))
    assert page.unlock_panel.isVisible() and page.create_panel.isHidden()
    page.unlock()
    assert page.status.text() == "Digite a senha-mestra."
    open_vault(page, OTHER)
    assert not page.vault.is_open and "incorreta" in page.status.text()
    assert page.password.text() == ""
    open_vault(page)
    assert page.vault.is_open and page.open_panel.isVisible() and page.status.text() == ""


def test_lock_button(make_page):
    page = make_page(filled(MemoryData(), BANK))
    open_vault(page)
    page.lock_button.click()
    assert_locked(page)
    assert page.unlock_panel.isVisible()


def test_buttons_wait_for_the_derivation(make_page):
    page = make_page(filled(MemoryData()))
    page.ctx.runner.hold = True
    open_vault(page)
    assert not page.unlock_panel.isEnabled() and page.status.text() == "Abrindo o cofre…"
    page.unlock()
    assert len(page.ctx.runner.pending) == 1
    page.ctx.runner.finish()
    assert page.vault.is_open and page.unlock_panel.isEnabled()


def test_lock_during_the_derivation_wins(make_page):
    page = make_page(filled(MemoryData(), BANK))
    page.ctx.runner.hold = True
    open_vault(page)
    vault = page.vault
    page.lock()
    page.ctx.runner.finish()
    assert_locked(page)
    assert not vault.is_open and page.unlock_panel.isEnabled()


def test_lock_while_creating_says_what_happened(make_page):
    page = make_page()
    page.ctx.runner.hold = True
    page.understood.setChecked(True)
    page.new_password.setText(MASTER)
    page.new_repeat.setText(MASTER)
    page.create_vault()
    page.lock()
    page.ctx.runner.finish()
    assert_locked(page)
    assert page.unlock_panel.isVisible() and "foi criado e está bloqueado" in page.status.text()
    open_vault(page)
    page.ctx.runner.finish()
    assert page.vault.is_open


def test_damaged_vault_never_offers_to_create(make_page):
    data = filled(MemoryData(), BANK)
    header = data.get("cofre")
    data.delete("cofre")
    page = make_page(data)
    assert page.damaged_panel.isVisible() and page.create_panel.isHidden()
    data.set("cofre", header | {"id": "x"})
    page.refresh_state()
    open_vault(page)
    assert page.damaged_panel.isVisible() and page.unlock_panel.isHidden()
    data.set("cofre", header)
    page.refresh_state()
    open_vault(page)
    assert page.vault.is_open


def test_unreadable_file_is_damage(make_page, tmp_path):
    path = tmp_path / "cofre.json"
    path.write_text("{quebrado", "utf-8")
    page = make_page(JsonData(path))
    assert page.damaged_panel.isVisible() and "ilegível" in page.damage.text()


def test_unexpected_error_logs_only_the_type(make_page, monkeypatch, caplog):
    page = make_page(filled(MemoryData()))

    def broken(self, password):
        raise RuntimeError(f"falhou com {password}")

    monkeypatch.setattr(Vault, "unlock", broken)
    open_vault(page)
    assert "Algo deu errado" in page.status.text()
    assert "RuntimeError" in caplog.text and MASTER not in caplog.text


def test_screen_locks_at_once_while_a_write_waits(make_page, tmp_path):
    data = JsonData(tmp_path / "cofre.json", timeout=3)
    page = make_page(data)
    page.ctx.runner.hold = True
    page.understood.setChecked(True)
    page.new_password.setText(MASTER)
    page.new_repeat.setText(MASTER)
    page.create_vault()
    with exclusive(data.path):  # outro programa está gravando
        deliver = page.ctx.runner.start()
        time.sleep(1.5)  # já derivou e agora espera o arquivo
        started = time.monotonic()
        page.lock()
        assert time.monotonic() - started < 0.3
        assert_locked(page)
    deliver()
    assert_locked(page)
    assert page.vault.exists


# -- itens --------------------------------------------------------------------------
def fill(page, entry):
    page.title.setText(entry.title)
    page.username.setText(entry.username)
    page.item_password.setText(entry.password)
    page.url.setText(entry.url)
    page.notes.setPlainText(entry.notes)


def titles(page):
    return [page.list.item(i).text().split("  ·  ")[0] for i in range(page.list.count())]


def stored(page):
    """O que outra pessoa com a senha-mestra leria dos dados."""
    vault = Vault(page.ctx.data, params=MINIMUM)
    vault.unlock(MASTER)
    return {entry.title: entry for entry in vault.entries()}


@pytest.fixture
def page(make_page):
    page = make_page(filled(MemoryData(), BANK, MAIL))
    open_vault(page)
    return page


def test_add_search_and_edit(make_page):
    page = make_page(filled(MemoryData()))
    open_vault(page)
    assert "vazio" in page.count.text()
    for entry in (MAIL, BANK):
        page.new_entry()
        fill(page, entry)
        page.save_button.click()
        assert page.status.text() == "Item salvo."
    assert titles(page) == [BANK.title, MAIL.title] and page.ctx.changes == [1, 1]
    saved = stored(page)[BANK.title]
    assert (saved.username, saved.password, saved.url, saved.notes) == (
        BANK.username,
        BANK.password,
        BANK.url,
        BANK.notes,
    )

    page.search.setText("imaginario")  # sem acento
    assert titles(page) == [MAIL.title] and page.count.text() == "1 de 2"
    page.search.setText(BANK.password)
    assert titles(page) == [] and page.count.text() == "Nada encontrado."
    page.search.setText("")

    page.list.setCurrentRow(0)
    assert page.item_password.text() == BANK.password
    assert page.item_password.echoMode() == QLineEdit.EchoMode.Password
    page.username.setText("outra.pessoa")
    page.save_entry()
    assert stored(page)[BANK.title].username == "outra.pessoa" and len(stored(page)) == 2


def test_item_needs_a_title_and_keeps_what_was_typed(page):
    page.item_password.setText("digitada")
    page.save_entry()
    assert "título" in page.status.text() and page.item_password.text() == "digitada"
    assert len(stored(page)) == 2


def test_saving_without_changes_writes_nothing(page):
    page.list.setCurrentRow(0)
    page.save_entry()
    assert page.status.text() == "Nada mudou neste item." and page.ctx.changes == []


def test_fields_the_screen_shows_differently_are_not_changed(make_page):
    notes = "linha\r\ncom espaço\u00a0fixo"
    page = make_page(filled(MemoryData(), Entry("", "Exemplo", notes=notes)))
    open_vault(page)
    page.list.setCurrentRow(0)
    page.username.setText("novo")
    page.save_entry()
    assert stored(page)["Exemplo"].notes == notes


def test_unsaved_edits_ask_before_leaving(page, qtbot):
    page.list.setCurrentRow(0)
    page.title.setText("Editado")
    page.list.setCurrentRow(1)
    assert page._dialog is not None and page.title.text() == "Editado"
    qtbot.waitUntil(lambda: page.list.currentRow() == 0)
    page._dialog.reject()
    assert page.title.text() == "Editado" and page._dialog is None
    page.new_entry()
    page._dialog.confirm_button.click()
    assert page.title.text() == "" and page.list.currentRow() == -1
    assert set(stored(page)) == {BANK.title, MAIL.title}


def test_change_in_another_window_is_merged_not_lost(page):
    page.list.setCurrentRow(0)
    other = Vault(page.ctx.data, params=MINIMUM)
    other.unlock(MASTER)
    entry = next(e for e in other.entries() if e.title == BANK.title)
    other.update(ui.replace(entry, password="mais-nova"))
    page.username.setText("meu.usuario")
    page.save_entry()
    assert "outra janela" in page.status.text()
    assert page.item_password.text() == "mais-nova" and page.username.text() == "meu.usuario"
    page.save_entry()
    saved = stored(page)[BANK.title]
    assert (saved.username, saved.password) == ("meu.usuario", "mais-nova")


def test_unreadable_items_are_counted(make_page):
    data = filled(MemoryData(), BANK, MAIL)
    item_id, record = data.items("registros")[0]
    data.put("registros", item_id, record | {"c": record["n"]})
    page = make_page(data)
    open_vault(page)
    assert page.list.count() == 1 and page.unreadable.text().startswith("1 item(ns)")


def test_locking_with_everything_on_screen_leaves_nothing(page):
    page.search.setText("banco")
    page.list.setCurrentRow(0)
    page.notes.setPlainText(BANK.notes + " editado")
    page.new_entry()  # abre a pergunta
    assert BANK.password in everything(page)
    page.lock()
    assert_locked(page)
    assert page.search.text() == "" and page._dialog is None


def test_header_changed_elsewhere_locks_the_screen(page):
    header = page.ctx.data.get("cofre")
    page.list.setCurrentRow(0)
    page.username.setText("x")
    page.ctx.data.set("cofre", header | {"id": "0" * 32})
    page.save_entry()
    assert_locked(page)
    assert "mudou" in page.status.text()


def test_lock_during_a_save_says_if_it_was_saved(page):
    page.ctx.runner.hold = True
    fill(page, Entry("", "Terceiro"))
    page.save_entry()
    assert not page.content.isEnabled() and page.lock_button.isEnabled()
    deliver = page.ctx.runner.start()
    time.sleep(0.5)  # a gravação terminou, mas a tela ainda não soube
    page.lock()
    deliver()
    assert_locked(page)
    assert "salvo antes do bloqueio" in page.status.text() and page.ctx.changes == [1]
    assert "Terceiro" in stored(page) and "Terceiro" not in everything(page)


# -- excluir ------------------------------------------------------------------------
def test_delete_asks_first(page):
    assert not page.delete_button.isEnabled()
    page.list.setCurrentRow(0)
    page.delete_button.click()
    assert BANK.title in everything(page._dialog)
    page._dialog.reject()
    assert len(stored(page)) == 2
    page.delete_button.click()
    page._dialog.confirm_button.click()
    assert list(stored(page)) == [MAIL.title] and titles(page) == [MAIL.title]
    assert page.title.text() == "" and page.ctx.changes == [1]


def test_locking_closes_the_question_with_the_title(page):
    page.list.setCurrentRow(0)
    page.ask_delete()
    page.lock()
    assert_locked(page)
    assert len(stored(page)) == 2


# -- senha do item ------------------------------------------------------------------
def test_copy_is_private_and_outlives_the_lock_but_not_the_screen(page, clipboard):
    page.copy_password()
    assert clipboard.data is None and "não tem senha" in page.status.text()
    page.list.setCurrentRow(0)
    page.copy_button.click()
    assert clipboard.text() == BANK.password and "20 s" in page.status.text()
    assert any("ExcludeClipboardContent" in name for name in clipboard.data.formats())
    page.lock()
    assert_locked(page)
    assert clipboard.text() == BANK.password  # ainda dá para colar em outro programa
    page.shutdown()
    assert clipboard.data is None


def test_closing_keeps_what_the_user_copied_later(page, clipboard):
    page.list.setCurrentRow(0)
    page.copy_password()
    clipboard.data.setText("outra coisa")
    page.shutdown()
    assert clipboard.text() == "outra coisa"


def test_shown_password_hides_again(page, qtbot):
    normal, hidden = QLineEdit.EchoMode.Normal, QLineEdit.EchoMode.Password
    page.list.setCurrentRow(0)
    page._reveal.trigger()
    assert page.item_password.echoMode() == normal
    assert page._reveal_timer.isActive() and page._reveal_timer.interval() == 10_000
    page._reveal_timer.start(1)
    qtbot.waitUntil(lambda: page.item_password.echoMode() == hidden)

    page._reveal.trigger()
    page.list.setCurrentRow(1)  # a senha de outro item nunca aparece por herança
    assert page.item_password.echoMode() == hidden and not page._reveal_timer.isActive()
    page._reveal.trigger()
    page.lock()
    assert page.item_password.echoMode() == hidden


def test_generate_fills_the_field_and_saves_only_when_asked(page):
    page.list.setCurrentRow(0)
    page.generate_button.click()
    dialog = page._dialog
    first = dialog.password.text()
    assert len(first) == 20 and dialog.password.echoMode() == QLineEdit.EchoMode.Password
    dialog.again_button.click()
    assert dialog.password.text() != first
    dialog.length.setValue(32)
    for name in ("lower", "upper", "symbols"):
        dialog.options[name].setChecked(False)
    chosen = dialog.password.text()
    assert len(chosen) == 32 and chosen.isdigit()
    dialog.options["digits"].setChecked(False)
    assert dialog.password.text() == "" and not dialog.use_button.isEnabled()
    dialog.options["digits"].setChecked(True)
    chosen = dialog.password.text()
    dialog.use_button.click()
    assert page.item_password.text() == chosen and dialog.password.text() == ""
    assert stored(page)[BANK.title].password == BANK.password
    page.save_entry()
    assert stored(page)[BANK.title].password == chosen


def test_locking_closes_the_generator(page):
    page.ask_generate()
    generated = page._dialog.password.text()
    page.lock()
    assert_locked(page)
    assert generated not in everything(page)


# -- bloqueio automático ------------------------------------------------------------
def test_hiding_locks(page):
    page.list.setCurrentRow(0)
    page.hide()
    assert_locked(page)
    page.show()
    page.on_show()
    assert page.unlock_panel.isVisible() and "ocultada" in page.status.text()


def test_leaving_erases_a_half_typed_master_password(make_page):
    page = make_page()
    page.new_password.setText(MASTER)
    page.understood.setChecked(True)
    page.hide()
    assert_locked(page)
    assert not page.understood.isChecked() and page.status.text() == ""


def test_minimizing_does_not_lock_at_once(page):
    page.list.setCurrentRow(0)

    class Minimized(QHideEvent):
        def spontaneous(self):
            return True

    page.hideEvent(Minimized())
    assert page.vault.is_open and page.item_password.text() == BANK.password


def test_restored_backup_locks_and_reads_again(page):
    page.list.setCurrentRow(0)
    page.ctx.data.delete("cofre")
    for item_id, _ in page.ctx.data.items("registros"):
        page.ctx.data.remove("registros", item_id)
    page.ctx.data_restored.emit()
    assert_locked(page)
    assert page.create_panel.isVisible()  # a cópia não tinha cofre
    page.shutdown()
    page.ctx.data_restored.emit()  # sem assinatura, nada acontece


def test_time_without_use_locks_and_use_postpones(page, computer, qtbot):
    assert page._check_timer.isActive() and page._check_timer.interval() == 2000
    page.list.setCurrentRow(0)
    computer.now += 240
    page.check_autolock()
    qtbot.keyClick(page.title, Qt.Key.Key_End)
    computer.now += 240
    page.check_autolock()
    qtbot.mouseClick(page.list.viewport(), Qt.MouseButton.LeftButton)
    computer.now += 299
    page.check_autolock()
    assert page.vault.is_open
    computer.now += 1
    page._check_timer.timeout.emit()
    assert_locked(page)
    assert "sem uso" in page.status.text() and not page._check_timer.isActive()


@pytest.mark.parametrize("answer,opened", [(True, False), (None, True)])
def test_locked_windows_locks_the_vault(page, computer, answer, opened):
    computer.locked = answer
    page.check_autolock()
    assert page.vault.is_open is opened


def test_opening_restarts_the_time(make_page, computer):
    page = make_page(filled(MemoryData()))
    computer.now += 10_000
    open_vault(page)
    page.check_autolock()
    assert page.vault.is_open


def test_unsaved_edit_is_warned_and_then_dropped(page, computer, qtbot):
    computer.now += 280
    page.check_autolock()
    assert page.warning.text() == ""  # nada a perder
    page.list.setCurrentRow(0)
    page.title.setText("Editado")
    page.check_autolock()
    assert "edição não salva" in page.warning.text()
    qtbot.keyClick(page.title, Qt.Key.Key_End)
    assert page.warning.text() == "" and page.autolock.remaining() == 300
    computer.now += 271
    page.check_autolock()
    assert page.warning.isVisible()
    computer.now += 30
    page.check_autolock()
    assert_locked(page)
    assert "Editado" not in stored(page)


def test_typing_in_a_dialog_counts_as_use(page, computer, qtbot):
    page.ask_generate()
    computer.now += 200
    qtbot.keyClick(page._dialog.length, Qt.Key.Key_Up)
    assert page.autolock.remaining() == 300
    computer.now += 300
    page.check_autolock()
    assert_locked(page)


def choose_minutes(page, value):
    page.minutes.setCurrentIndex(page.minutes.findData(value))
    page.minutes.activated.emit(page.minutes.currentIndex())


def test_time_is_chosen_and_remembered(page, make_page, computer):
    assert page.minutes.currentText() == "5 minutos"
    assert [page.minutes.itemData(i) for i in range(6)] == [1, 2, 5, 10, 15, 30]
    choose_minutes(page, 1)
    assert page.ctx.data.get("bloqueio_min") == 1 and page.ctx.changes == [1]
    computer.now += 60
    page.check_autolock()
    assert_locked(page)

    again = make_page(page.ctx.data)
    open_vault(again)
    assert again.autolock.minutes == 1 and again.minutes.currentText() == "1 minuto"


@pytest.mark.parametrize("value", [0, 9999, "10", None, True])
def test_invalid_stored_time_returns_to_five(make_page, value):
    data = filled(MemoryData())
    data.set("bloqueio_min", value)
    page = make_page(data)
    open_vault(page)
    assert page.autolock.minutes == 5 and page.minutes.currentText() == "5 minutos"


def test_time_that_could_not_be_saved_does_not_change(page, monkeypatch):
    def busy(key, value):
        raise FileError("Outro programa está usando o arquivo")

    monkeypatch.setattr(page.ctx.data, "set", busy)
    choose_minutes(page, 30)
    assert page.autolock.minutes == 5 and page.minutes.currentText() == "5 minutos"
    assert "Outro programa" in page.status.text() and page.ctx.changes == []


# -- senha-mestra -------------------------------------------------------------------
def type_change(page, current=MASTER, new=OTHER, repeat=OTHER):
    dialog = page._dialog
    dialog.current.setText(current)
    dialog.new.setText(new)
    dialog.repeat.setText(repeat)
    dialog.change_button.click()
    return dialog


def test_change_master_password(page):
    page.change_button.click()
    assert "senha antiga" in everything(page._dialog)
    dialog = type_change(page, repeat=OTHER + "x")
    assert "diferentes" in dialog.status.text()
    type_change(page, current="")
    assert "atual" in dialog.status.text()
    type_change(page, current="mestra-errada-999")
    assert "incorreta" in dialog.status.text() and dialog.change_button.isEnabled()
    assert page.ctx.changes == []
    type_change(page)
    assert page._dialog is None and page.status.text() == "Senha-mestra trocada."
    assert page.vault.is_open and page.ctx.changes == [1]
    page.lock()
    open_vault(page)
    assert not page.vault.is_open
    open_vault(page, OTHER)
    assert titles(page) == [BANK.title, MAIL.title]


def test_change_cannot_be_cancelled_halfway_but_can_be_locked(page):
    page.ctx.runner.hold = True
    page.ask_change()
    dialog = type_change(page)
    dialog.reject()
    assert page._dialog is dialog and not dialog.cancel_button.isEnabled()
    page.lock()
    assert_locked(page)
    page.ctx.runner.finish()
    assert_locked(page)
    assert "foi trocada antes do bloqueio" in page.status.text()
    open_vault(page, OTHER)
    page.ctx.runner.finish()
    assert page.vault.is_open


def test_locking_closes_the_change_dialog(page):
    page.ask_change()
    page._dialog.current.setText(MASTER)
    page._dialog.new.setText(OTHER)
    page.lock()
    assert_locked(page)


def test_program_that_ends_with_the_screen_open_has_no_error():
    script = """
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget
from featherbox.tools.cofre_senhas.ui import VaultPage
from featherbox_kit.qt.host import StandaloneContext

app = QApplication([])
window = QWidget()
page = VaultPage(StandaloneContext("cofre_senhas"))
QVBoxLayout(window).addWidget(page)
window.show()
page.vault.create("mestra-ficticia-123")
page._opened()
app.processEvents()
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=Path(__file__).resolve().parents[4],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0 and result.stderr == ""


# -- dentro do app ------------------------------------------------------------------
@pytest.fixture
def window(qtbot, services, monkeypatch):
    monkeypatch.setattr(services, "run_async", Runner())
    services.login.create("senha-ficticia-do-app", "AAAAA-BBBBB-CCCCC-DDDDD")
    result = MainWindow(services, AutoBackup(BackupManager(services)))
    result.allow_close = True
    qtbot.addWidget(result)
    result.login_page.accepted.emit()
    result.show()
    yield result
    result.shutdown()


@pytest.fixture
def in_app(window, services):
    filled(services.tool_context("cofre_senhas").data, BANK, MAIL)
    page = window.open_tool("cofre_senhas")
    open_vault(page)
    page.list.setCurrentRow(0)
    assert BANK.password in everything(page)
    return page


def test_other_tool_logout_and_tray_lock(in_app, window):
    def leave_tool():
        window.open_tool("qr_code")

    for leave in (leave_tool, window.open_home, window.logout, window.hide):
        leave()
        assert_locked(in_app)
        window.login_page.accepted.emit()
        window.show()
        assert window.open_tool("cofre_senhas") is in_app
        open_vault(in_app)
        in_app.list.setCurrentRow(0)
        assert in_app.vault.is_open and in_app.item_password.text() == BANK.password


def test_minimized_window_keeps_the_vault_open(in_app, window):
    window.showMinimized()
    QApplication.processEvents()
    assert in_app.vault.is_open


def test_backup_restored_in_the_app_leaves_nothing_open(in_app, window, services):
    manager = BackupManager(services)
    manager.set_password("recuperacao ficticia", n=2**12)
    vault = in_app.vault
    manager.restore(manager.export(), "recuperacao ficticia")
    assert not vault.is_open
    assert_locked(in_app)


def test_closing_the_app_clears_the_copy(in_app, window, clipboard):
    in_app.copy_password()
    window.shutdown()
    assert clipboard.data is None
    assert_locked(in_app)


def test_whole_use_leaves_nothing_in_the_log_or_the_trash(window, services, caplog):
    lines = []
    sink = logger.add(lines.append, level=0, backtrace=True, diagnose=True)
    caplog.set_level(0)
    try:
        page = window.open_tool("cofre_senhas")
        page.understood.setChecked(True)
        page.new_password.setText(MASTER)
        page.new_repeat.setText(MASTER)
        page.create_vault()
        fill(page, BANK)
        page.save_entry()
        page.copy_password()
        page.title.setText("")
        page.save_entry()  # recusado
        page.title.setText(BANK.title)
        page.ask_delete()
        page._dialog.reject()
        page.ask_change()
        type_change(page, current=OTHER)  # recusada
        type_change(page)
        page.lock()
        open_vault(page)  # senha antiga
        open_vault(page, OTHER)
        page.list.setCurrentRow(0)
        page.ask_delete()
        page._dialog.confirm_button.click()
        assert page.list.count() == 0
    finally:
        logger.remove(sink)
    text = "".join(map(str, lines)) + caplog.text
    assert [secret for secret in SECRETS if secret in text] == []
    assert page.ctx.files.pending() == []
