"""Tela do cofre. Só senhas fictícias; área de transferência e sessão do Windows simuladas."""

import asyncio
import threading
import time

import pytest
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QListWidget, QPlainTextEdit, QWidget

from featherbox_kit.data import JsonData, MemoryData
from featherbox_kit.files import exclusive
from featherbox_kit.qt.host import StandaloneContext

from .. import ui
from ..logic import Entry, KdfParams, Vault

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
