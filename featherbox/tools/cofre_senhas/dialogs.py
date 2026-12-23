"""Janelas do cofre. Como a tela, elas não podem guardar nada depois de um bloqueio."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtWidgets import QDialog, QLabel, QLineEdit, QPlainTextEdit, QVBoxLayout, QWidget

from featherbox_kit.qt.widgets import button, muted, row


def wipe(root: QWidget) -> None:
    """Esvazia os campos, sem deixar o conteúdo no desfazer, ao contrário de ``clear()``."""
    for field in root.findChildren(QLineEdit):
        field.setText("")
    for field in root.findChildren(QPlainTextEdit):
        field.setPlainText("")


class SecretDialog(QDialog):
    """Janela que pode mostrar dados do cofre: ao fechar, por qualquer caminho, esquece tudo.

    Abra com ``open()``, que não prende a tela: o cofre precisa poder fechá-la.
    """

    def __init__(self, title: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(420)
        self.body = QVBoxLayout(self)
        self.body.setSpacing(12)
        self.finished.connect(self._forget)

    def dismiss(self) -> None:
        """Fecha sem perguntar, para bloquear o cofre."""
        self.done(QDialog.DialogCode.Rejected)

    def _forget(self) -> None:
        wipe(self)
        for label in self.findChildren(QLabel):
            label.setText("")
        self.deleteLater()


class ConfirmDialog(SecretDialog):
    """Pergunta e chama ``accepted_action`` se a pessoa confirmar. Enter e Esc cancelam."""

    def __init__(
        self,
        title: str,
        text: str,
        action: str,
        accepted_action: Callable[[], None],
        parent: QWidget,
    ) -> None:
        super().__init__(title, parent)
        self.body.addWidget(muted(text))
        self._action = accepted_action
        self.confirm_button = button(action, "danger")
        self.confirm_button.setAutoDefault(False)
        self.confirm_button.clicked.connect(self._confirm)
        cancel = button("Cancelar")
        cancel.setDefault(True)
        cancel.clicked.connect(self.reject)
        self.body.addLayout(row(self.confirm_button, cancel))
        cancel.setFocus()

    def _confirm(self) -> None:
        self.accept()
        self._action()
