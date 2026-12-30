"""Botão Voltar, no canto superior direito das ferramentas."""

import pytest
from PySide6.QtCore import QPoint, Qt

from featherbox.services.backup import AutoBackup, BackupManager
from featherbox.ui.main_window import MainWindow


@pytest.fixture
def window(qtbot, services):
    result = MainWindow(services, AutoBackup(BackupManager(services)))
    result.allow_close = True
    qtbot.addWidget(result)
    result.root.setCurrentWidget(result.shell)
    result.show()
    yield result
    result.shutdown()


def shown(window):
    return next(k for k, a in window.pages.items() if a is window.stack.currentWidget())


def test_the_button_is_at_the_top_right_and_only_in_tools(window, qtbot):
    assert not window.back_button.isVisible()
    window.open_tool("ping")
    qtbot.waitUntil(window.back_button.isVisible)
    corner = window.back_button.mapTo(window, QPoint(window.back_button.width(), 0))
    assert corner.x() > window.width() - 60 and corner.y() < 40
    for key in ("home", "trash", "settings"):
        window.navigate(key)
        assert not window.back_button.isVisible()


def test_it_returns_home(window, qtbot):
    window.open_tool("ping")
    qtbot.mouseClick(window.back_button, Qt.MouseButton.LeftButton)
    assert shown(window) == "home"
    assert not window.back_button.isVisible()


def test_it_returns_to_the_previous_tool_and_then_home(window):
    for tool in ("ping", "qr_code", "ping", "qr_code"):  # ir e vir não acumula passos
        window.open_tool(tool)
    window.back_button.click()
    assert shown(window) == "tool:ping"
    window.back_button.click()
    assert shown(window) == "home"


def test_going_through_home_forgets_the_path(window):
    window.open_tool("ping")
    window.navigate("home")
    window.open_tool("qr_code")
    window.back_button.click()
    assert shown(window) == "home"


def test_the_tool_keeps_what_was_typed(window):
    page = window.open_tool("ping")
    window.back_button.click()
    assert window.open_tool("ping") is page


def test_the_shortcut_works_only_in_tools(window, qtbot):
    window.navigate("trash")
    qtbot.keyClick(window, Qt.Key.Key_Left, Qt.KeyboardModifier.AltModifier)
    assert shown(window) == "trash"
    window.open_tool("ping")
    qtbot.keyClick(window, Qt.Key.Key_Left, Qt.KeyboardModifier.AltModifier)
    assert shown(window) == "trash"


def test_it_leaves_the_error_page(window, monkeypatch):
    def broken(_tool_id):
        raise RuntimeError("quebrou")

    monkeypatch.setattr(window, "_create_tool", broken)
    window.open_tool("ping")
    assert window.back_button.isVisible()
    count = window.stack.count()
    window.back_button.click()
    assert shown(window) == "home"
    assert window.stack.count() == count - 1
