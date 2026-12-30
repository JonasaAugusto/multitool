"""Casca do app com pytest-qt (janela real em modo offscreen)."""

import asyncio
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from featherbox import app as application
from featherbox.services.backup import AutoBackup, BackupManager
from featherbox.ui import close_dialog, dialogs
from featherbox.ui.close_dialog import CloseDialog
from featherbox.ui.main_window import MainWindow
from featherbox.ui.preview import PreviewDialog

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def window(qtbot, services):
    result = MainWindow(services, AutoBackup(BackupManager(services)))
    result.allow_close = True
    qtbot.addWidget(result)
    yield result
    result.shutdown()


@pytest.fixture
def shell(qtbot, services, monkeypatch):
    monkeypatch.setattr(application.QSystemTrayIcon, "isSystemTrayAvailable", lambda: True)
    result = application.Shell(QApplication.instance(), services, asyncio.Event())
    yield result
    result.window.allow_close = True
    if result.tray:
        result.tray.close()
    result.window.close()


def test_startup_does_not_import_tools_or_heavy_libraries(tmp_path):
    code = textwrap.dedent(
        """
        import asyncio, sys
        from featherbox.app import Shell, create_qt_app
        from featherbox.core.context import create_services
        from conftest import FakeProtector, make_env
        app = create_qt_app()
        services = create_services(sys.argv[1], protector=FakeProtector(), env=make_env())
        shell = Shell(app, services, asyncio.Event())
        loaded = [m for m in sys.modules if m.startswith("featherbox.tools.") ]
        from featherbox.selftest import HEAVY_MODULES
        heavy = [m for m in HEAVY_MODULES if m in sys.modules]
        shell.finalize()
        assert not loaded and not heavy, (loaded, heavy)
        """
    )
    result = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert result.returncode == 0, result.stderr


def test_first_open_asks_whether_to_use_a_password(qtbot, services, window):
    # Sem escolha ainda: a tela de entrada aparece, na pergunta.
    assert window.is_locked
    assert window.login_page.steps.currentWidget() is window.login_page.choice
    window.login_page.without_password.click()  # "Usar sem senha"
    assert not window.is_locked
    assert not services.login.enabled and not services.login.pending

    # Reabrir não pergunta de novo nem tranca.
    again = MainWindow(services, window.auto)
    qtbot.addWidget(again)
    again.allow_close = True
    assert not again.is_locked


def test_a_password_is_asked_and_remembered_until_logout(qtbot, services, window):
    page = window.login_page  # cria senha pela própria tela
    page.with_password.click()
    page.new_password.setText("segredo-forte")
    page.new_again.setText("segredo-forte")
    page.create_button.click()
    page.finish_button.click()  # "Já guardei o código"
    assert not window.is_locked
    assert services.login.enabled

    again = MainWindow(services, window.auto)
    qtbot.addWidget(again)
    again.allow_close = True
    assert not again.is_locked  # sessão lembrada
    again.logout()
    assert again.is_locked
    again.login_page.password.setText("errada")
    again.login_page.submit()
    assert again.is_locked
    again.login_page.password.setText("segredo-forte")
    again.login_page.submit()
    assert not again.is_locked


def test_sidebar_home_search_and_tools(window):
    sidebar = window.sidebar
    assert sidebar.expanded and sidebar.buttons["home"].text().strip() == "Início"
    sidebar.set_expanded(False)
    assert sidebar.buttons["home"].text() == "" and sidebar.width() < 80
    assert sidebar.buttons["home"].toolTip() == "Início"

    home = window.open_home()
    home.search.setText("qrcode")
    assert home.visible_ids()[0] == "qr_code"
    home.search.setText("zzzz-nada")
    assert home.visible_ids() == []
    home.search.clear()
    assert {"qr_code", "ping"} <= set(home.visible_ids())

    assert "tool:qr_code" not in window.pages
    page = window.open_tool("qr_code", {"texto": "abc"})
    assert page.text.toPlainText() == "abc"
    assert window.open_tool("qr_code") is page


def test_broken_tool_shows_error_page(window, services, monkeypatch):
    def fail(tool_id):
        raise ModuleNotFoundError("x", name="biblioteca_ausente")

    monkeypatch.setattr(services.registry, "page_class", fail)
    window.open_tool("qr_code")
    assert "tool:qr_code" not in window.pages


def test_a_page_changes_parent_once_when_it_opens(window):
    """Cada troca de pai faz o Qt refazer o estilo de todas as peças da tela."""
    from PySide6.QtCore import QEvent, QObject
    from PySide6.QtWidgets import QWidget

    class Counter(QObject):
        changes = 0

        def eventFilter(self, watched, event):
            if event.type() == QEvent.Type.ParentChange:
                self.changes += 1
            return False

    counter = Counter()

    def create():
        page = QWidget()
        page.installEventFilter(counter)
        return page

    before = window.stack.count()
    page = window._show("teste", create)
    assert counter.changes == 1
    assert window.stack.count() == before + 1
    assert window.stack.currentWidget() is window.pages["teste"]
    assert window.pages["teste"].widget() is page and page.window() is window


def test_a_page_that_fails_to_build_leaves_nothing_in_the_window(window):
    def broken():
        raise RuntimeError("quebrou")

    before = window.stack.count()
    with pytest.raises(RuntimeError):
        window._show("teste", broken)
    assert window.stack.count() == before and "teste" not in window.pages


def test_trash_page_actions(window, services, tmp_path, monkeypatch):
    first = services.trash.create("qr_code", "a.txt", b"conteudo")
    second = services.trash.create("qr_code", "b.txt", b"x")
    assert window.sidebar.buttons["trash"].badge == 2
    page = window.open_trash()
    assert page.table.rowCount() == 2

    preview = PreviewDialog(services.trash, first)
    assert preview.content.toPlainText() == "conteudo"
    target = tmp_path / "preview.txt"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    preview.save()
    assert target.read_bytes() == b"conteudo"
    assert window.sidebar.buttons["trash"].badge == 1

    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: "")
    page.restore(second)  # usuário cancelou: continua pendente
    assert services.trash.count_pending() == 1
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(tmp_path / "b.txt"))
    page.restore(second)
    assert (tmp_path / "b.txt").is_file() and page.table.rowCount() == 0

    third = services.trash.create("qr_code", "c.txt", b"x")
    monkeypatch.setattr(dialogs, "confirm", lambda *a, **k: False)
    page.delete(third)
    assert services.trash.count_pending() == 1
    monkeypatch.setattr(dialogs, "confirm", lambda *a, **k: True)
    page.empty()
    assert services.trash.count_pending() == 0


def test_settings_page_saves_and_exports(window, services, tmp_path, monkeypatch):
    page = window.open_settings()
    page.interval.setValue(4)
    page.retention.setValue(30)
    page.theme_mode.setCurrentIndex(page.theme_mode.findData("light"))
    page.save()
    assert services.settings.values.ping_interval_minutes == 4
    assert services.settings.values.theme_mode == "light"

    key = page.credentials.rows["deepseek_api_key"]
    key.edit()
    key.inputs[0].setText("chave-de-teste")
    key.save()
    assert services.settings.get_secret("deepseek_api_key") == "chave-de-teste"

    page.password.setText("senha bem longa")
    page.password_again.setText("diferente")
    page.set_password()
    assert not page.backup.has_password
    page.password_again.setText("senha bem longa")
    page.set_password()
    assert page.backup.has_password

    target = tmp_path / "copia.fbbackup.zip"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    page.export_file()
    services.settings.update(ping_interval_minutes=99)
    monkeypatch.setattr(dialogs, "ask_open_paths", lambda *a, **k: [target])
    monkeypatch.setattr(dialogs, "ask_password", lambda *a, **k: "senha bem longa")
    monkeypatch.setattr(dialogs, "confirm", lambda *a, **k: True)
    page.import_file()
    assert services.settings.values.ping_interval_minutes == 4
    assert page.interval.value() == 4


def test_huge_file_is_not_read_as_a_backup(window, tmp_path, monkeypatch):
    from featherbox.ui import settings_page

    page = window.open_settings()
    huge = tmp_path / "filme.zip"
    huge.write_bytes(bytes(2000))
    monkeypatch.setattr(settings_page, "MAX_FILE_SIZE", 1999)
    monkeypatch.setattr(dialogs, "ask_open_paths", lambda *a, **k: [huge])
    monkeypatch.setattr(type(huge), "read_bytes", lambda self: pytest.fail("o arquivo foi lido"))
    monkeypatch.setattr(dialogs, "ask_password", lambda *a, **k: pytest.fail("pediu a senha"))
    page.import_file()
    assert page.backup_status.text() == "Backup grande demais."


@pytest.mark.parametrize("choice", [close_dialog.HIDE, close_dialog.QUIT, None])
def test_close_button_asks(shell, monkeypatch, choice):
    asked, quits = [], []

    def ask(self):
        asked.append(self)
        return choice

    monkeypatch.setattr(CloseDialog, "ask", ask)
    monkeypatch.setattr(shell, "request_quit", lambda: quits.append(1))
    shell.window.show()
    shell.window.close()
    assert asked
    assert shell.window.isVisible() == (choice != close_dialog.HIDE)
    assert bool(quits) == (choice == close_dialog.QUIT)


def test_real_quit_sends_final_backup(shell, services, monkeypatch):
    sent = []
    monkeypatch.setattr(BackupManager, "drive_ready", property(lambda self: True))
    monkeypatch.setattr(
        BackupManager, "backup_to_drive", lambda self, only_linked: sent.append(only_linked)
    )
    asyncio.run(shell.quit())
    # O envio ao sair é automático: não substitui um backup de outro computador.
    assert sent == [True] and shell.done.is_set() and shell.window.allow_close
    shell.tray = None


def test_confirmed_change_requests_backup(shell, services, monkeypatch):
    monkeypatch.setattr(BackupManager, "drive_ready", property(lambda self: True))

    def reset() -> None:
        shell.auto._timer.cancel()
        shell.auto._timer = None

    async def scenario():
        services.tool_context("ping").confirm_change()
        assert shell.auto.pending
        reset()
        services.settings.update(trash_retention_days=3)
        assert shell.auto.pending
        reset()

    asyncio.run(scenario())


def test_tray_toggle_and_signal(shell, services):
    tray = shell.tray
    assert tray.toggles["ping"].text() == "Ping: desligado"
    assert services.loaded_service("ping") is None
    tray.toggle("ping", True)  # sem endereços: continua desligado
    assert tray.toggles["ping"].text() == "Ping: desligado"
    services.tool_context("qr_code").set_signal("ok", "rodando")
    assert tray.dot and "rodando" in tray.icon.toolTip()
    services.tool_context("qr_code").clear_signal()
    assert tray.dot is None


def test_single_instance(qtbot, tmp_path):
    first = application.SingleInstance(str(tmp_path))
    assert first.acquire()
    second = application.SingleInstance(str(tmp_path))
    with qtbot.waitSignal(first.activated, timeout=3000):
        assert not second.acquire()
    first.server.close()
