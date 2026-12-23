"""Kit: campo de senha e área de transferência que se limpa."""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QAccessible
from PySide6.QtWidgets import QLineEdit, QToolButton

from featherbox_kit.qt.password_field import PasswordField

SECRET = "segredo-de-mentira"


@pytest.fixture
def field(qtbot):
    result = PasswordField()
    qtbot.addWidget(result)
    return result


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
