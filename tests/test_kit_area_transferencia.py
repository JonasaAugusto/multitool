"""Kit: campo de senha e área de transferência que se limpa."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import QMimeData, Qt
from PySide6.QtGui import QAccessible, QGuiApplication
from PySide6.QtWidgets import QLineEdit, QToolButton

from featherbox_kit.qt import clipboard as clipboard_module
from featherbox_kit.qt.clipboard import SecretClipboard
from featherbox_kit.qt.password_field import PasswordField

SECRET = "segredo-de-mentira"


@pytest.fixture
def field(qtbot):
    result = PasswordField()
    qtbot.addWidget(result)
    return result


def test_program_that_ends_with_the_field_visible_has_no_error():
    script = """
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget
from featherbox_kit.qt.password_field import PasswordField

app = QApplication([])
page = QWidget()
field = PasswordField()
QVBoxLayout(page).addWidget(field)
page.show()
app.processEvents()
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0 and result.stderr == ""


def test_field_starts_hidden_and_button_toggles(field):
    button = field.findChild(QToolButton)
    assert field.echoMode() == QLineEdit.EchoMode.Password
    for name, mode in (
        ("Mostrar senha", QLineEdit.EchoMode.Normal),
        ("Ocultar senha", QLineEdit.EchoMode.Password),
    ):
        accessible = QAccessible.queryAccessibleInterface(button)
        assert accessible.text(QAccessible.Text.Name) == name
        button.click()
        assert field.echoMode() == mode


def test_keyboard_never_learns_the_password(field):
    for _ in range(3):
        hints = field.inputMethodHints()
        assert hints & Qt.InputMethodHint.ImhHiddenText
        assert hints & Qt.InputMethodHint.ImhSensitiveData
        assert hints & Qt.InputMethodHint.ImhNoPredictiveText
        field.findChild(QToolButton).click()


def test_hiding_the_screen_hides_the_password(field):
    field.show()
    field.findChild(QToolButton).click()
    field.hide()
    assert field.echoMode() == QLineEdit.EchoMode.Password


@pytest.mark.parametrize("visible", [False, True])
def test_take_returns_and_leaves_nothing_to_undo(field, qtbot, visible):
    if visible:
        field.findChild(QToolButton).click()
    qtbot.keyClicks(field, SECRET)
    assert field.take() == SECRET
    assert field.text() == ""
    assert not field.isUndoAvailable()
    field.undo()
    assert field.text() == ""


def test_wipe_leaves_nothing_to_undo(field, qtbot):
    field.findChild(QToolButton).click()
    qtbot.keyClicks(field, SECRET)
    field.wipe()
    field.undo()
    assert field.text() == ""


def test_field_does_not_reveal_the_password_in_repr(field):
    field.setText(SECRET)
    assert SECRET not in repr(field)


class FakeClipboard:
    """Faz o papel da área de transferência do sistema. locked imita outro programa usando-a."""

    def __init__(self) -> None:
        self.data = QMimeData()
        self.locked = False

    def mimeData(self) -> QMimeData:
        return self.data

    def setMimeData(self, data: QMimeData) -> None:
        self.data = data

    def text(self) -> str:
        return self.data.text()

    def clear(self) -> None:
        if not self.locked:
            self.data = QMimeData()

    def user_copies(self, text: str) -> None:
        self.data = QMimeData()
        self.data.setText(text)


@pytest.fixture
def system():
    return FakeClipboard()


def test_copy_marks_the_secret_as_private_for_windows(qtbot, system):
    SecretClipboard(clipboard=system).copy(SECRET)
    assert system.text() == SECRET
    for name in (
        "ExcludeClipboardContentFromMonitorProcessing",
        "CanIncludeInClipboardHistory",
        "CanUploadToCloudClipboard",
    ):
        mime = f'application/x-qt-windows-mime;value="{name}"'
        assert system.data.hasFormat(mime)
        assert system.data.data(mime).data() == b"\0\0\0\0"


def test_secret_disappears_after_the_deadline(qtbot, system):
    secret = SecretClipboard(seconds=1, clipboard=system)
    with qtbot.waitSignal(secret.cleared, timeout=5000):
        secret.copy(SECRET)
        assert system.text() == SECRET
    assert not system.data.formats()


def test_default_deadline_is_twenty_seconds(qtbot, system):
    secret = SecretClipboard(clipboard=system)
    secret.copy(SECRET)
    assert 19_000 < secret._timer.remainingTime() <= 21_000


def test_what_the_user_copied_later_stays(qtbot, system):
    secret = SecretClipboard(seconds=0, clipboard=system)
    secret.copy(SECRET)
    system.user_copies("lista de compras")
    qtbot.waitUntil(lambda: not secret._timer.isActive())
    assert system.text() == "lista de compras"
    assert secret.clear_now() is False
    assert system.text() == "lista de compras"


def test_second_copy_restarts_the_deadline(qtbot, system):
    secret = SecretClipboard(seconds=2, clipboard=system)
    secret.copy("primeiro")
    qtbot.wait(1200)
    secret.copy("segundo")
    qtbot.wait(1200)
    assert system.text() == "segundo"
    qtbot.waitSignal(secret.cleared, timeout=5000).wait()
    assert system.text() == ""


def test_clear_now(qtbot, system):
    secret = SecretClipboard(clipboard=system)
    assert secret.clear_now() is False
    secret.copy(SECRET)
    with qtbot.waitSignal(secret.cleared):
        assert secret.clear_now() is True
    assert system.text() == ""
    assert not secret._timer.isActive()
    assert secret.clear_now() is False


def test_empty_text_changes_nothing(qtbot, system):
    system.user_copies("lista de compras")
    secret = SecretClipboard(clipboard=system)
    secret.copy("")
    assert system.text() == "lista de compras"
    assert secret.clear_now() is False


def test_line_breaks_changed_by_windows_do_not_prevent_clearing(qtbot, system):
    secret = SecretClipboard(clipboard=system)
    secret.copy("linha 1\r\nlinha 2")
    system.user_copies("linha 1\nlinha 2")
    assert secret.clear_now() is True


def test_busy_clipboard_is_tried_again(qtbot, system, monkeypatch):
    monkeypatch.setattr(clipboard_module, "_RETRY_MS", 20)
    secret = SecretClipboard(seconds=0, clipboard=system)
    system.locked = True
    secret.copy(SECRET)
    assert secret.clear_now() is False
    qtbot.waitUntil(lambda: secret._retries < 5)
    assert system.text() == SECRET
    system.locked = False
    qtbot.waitSignal(secret.cleared, timeout=5000).wait()
    assert system.text() == ""


def test_retries_end(qtbot, system, monkeypatch):
    monkeypatch.setattr(clipboard_module, "_RETRY_MS", 1)
    secret = SecretClipboard(seconds=0, clipboard=system)
    secret.copy(SECRET)
    system.data = QMimeData()
    qtbot.waitUntil(lambda: not secret._timer.isActive())
    assert secret.clear_now() is False


def test_object_keeps_only_a_salted_digest(qtbot, system):
    first, second = (SecretClipboard(clipboard=system) for _ in range(2))
    first.copy(SECRET)
    second.copy(SECRET)
    assert first._digest != second._digest
    assert SECRET not in repr(vars(first)) + repr(first)


def test_works_with_the_qt_clipboard(qtbot):
    if QGuiApplication.platformName() != "offscreen":
        pytest.skip("usaria a área de transferência real")
    secret = SecretClipboard()
    secret.copy(SECRET)
    assert QGuiApplication.clipboard().text() == SECRET
    assert secret.clear_now() is True
    assert QGuiApplication.clipboard().text() == ""
