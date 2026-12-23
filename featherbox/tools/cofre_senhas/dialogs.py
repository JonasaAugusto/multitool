"""Janelas do cofre. Como a tela, elas não podem guardar nada depois de um bloqueio."""

from __future__ import annotations

from PySide6.QtWidgets import QLineEdit, QPlainTextEdit, QWidget


def wipe(root: QWidget) -> None:
    """Esvazia os campos, sem deixar o conteúdo no desfazer, ao contrário de ``clear()``."""
    for field in root.findChildren(QLineEdit):
        field.setText("")
    for field in root.findChildren(QPlainTextEdit):
        field.setPlainText("")
