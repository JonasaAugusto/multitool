"""Janelas do cofre. Como a tela, elas não podem guardar nada depois de um bloqueio."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from featherbox_kit.passwords import MAX_LENGTH, MIN_LENGTH, PasswordError, generate
from featherbox_kit.qt.password_field import PasswordField
from featherbox_kit.qt.widgets import StatusLabel, button, muted, row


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


class GeneratorDialog(SecretDialog):
    """Sorteia uma senha e a entrega a ``use``."""

    def __init__(self, use: Callable[[str], None], parent: QWidget) -> None:
        super().__init__("Gerar senha", parent)
        self._use = use
        self.password = PasswordField()
        self.password.setReadOnly(True)
        self.length = QSpinBox()
        self.length.setRange(MIN_LENGTH, MAX_LENGTH)
        self.length.setValue(20)
        form = QFormLayout()
        form.addRow("Senha", self.password)
        form.addRow("Tamanho", self.length)
        self.body.addLayout(form)
        self.options = {
            "lower": QCheckBox("Letras minúsculas"),
            "upper": QCheckBox("Letras maiúsculas"),
            "digits": QCheckBox("Números"),
            "symbols": QCheckBox("Símbolos"),
            "avoid_ambiguous": QCheckBox("Evitar caracteres parecidos, como 0 e O"),
        }
        for name, option in self.options.items():
            option.setChecked(name != "avoid_ambiguous")
            option.toggled.connect(self.refresh)
            self.body.addWidget(option)
        self.length.valueChanged.connect(self.refresh)
        self.status = StatusLabel()
        self.body.addWidget(self.status)
        self.use_button = button("Usar esta senha", "primary")
        self.use_button.clicked.connect(self._accept)
        self.again_button = button("Sortear outra", icon="refresh")
        self.again_button.setAutoDefault(False)
        self.again_button.clicked.connect(self.refresh)
        cancel = button("Cancelar")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        self.body.addLayout(row(self.use_button, self.again_button, cancel))
        self.refresh()

    def refresh(self) -> None:
        self.password.wipe()
        self.status.clear()
        try:
            self.password.setText(
                generate(self.length.value(), **{k: o.isChecked() for k, o in self.options.items()})
            )
        except PasswordError as error:
            self.status.show_message(str(error), "error")
        self.password.setCursorPosition(0)
        self.use_button.setEnabled(bool(self.password.text()))

    def _accept(self) -> None:
        password = self.password.take()
        self.accept()
        self._use(password)
