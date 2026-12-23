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

from featherbox_kit.passwords import MAX_LENGTH, MIN_LENGTH, PasswordError, check_new, generate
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


class ChangePasswordDialog(SecretDialog):
    """Pede a senha atual e a nova e as entrega a ``submit``; quem abriu fecha ao dar certo."""

    def __init__(self, submit: Callable[[str, str], None], parent: QWidget) -> None:
        super().__init__("Trocar a senha-mestra", parent)
        self._submit = submit
        self._busy = False
        self.body.addWidget(
            muted(
                "Cópias de segurança feitas antes da troca continuam abrindo com a senha antiga. "
                "E excluir um item daqui não o apaga dessas cópias."
            )
        )
        warning = StatusLabel()
        warning.show_message("Se esquecer a senha nova, ninguém recupera o cofre.", "warn")
        self.body.addWidget(warning)
        self.current, self.new, self.repeat = PasswordField(), PasswordField(), PasswordField()
        form = QFormLayout()
        form.addRow("Senha-mestra atual", self.current)
        form.addRow("Senha-mestra nova", self.new)
        form.addRow("Repita a nova", self.repeat)
        self.body.addLayout(form)
        self.status = StatusLabel()
        self.body.addWidget(self.status)
        self.change_button = button("Trocar", "primary")
        self.change_button.setDefault(True)
        self.change_button.clicked.connect(self.submit)
        self.cancel_button = button("Cancelar")
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.clicked.connect(self.reject)
        self.body.addLayout(row(self.change_button, self.cancel_button))

    def submit(self) -> None:
        if self._busy:
            return
        try:
            if not self.current.text():
                raise PasswordError("Digite a senha-mestra atual.")
            check_new(self.new.text(), self.repeat.text())
        except PasswordError as error:
            self.status.show_message(str(error), "error")
            return
        self.repeat.wipe()
        self._set_busy(True)
        self.status.show_message("Trocando a senha-mestra…", "busy")
        self._submit(self.current.take(), self.new.take())

    def fail(self, message: str) -> None:
        self._set_busy(False)
        self.status.show_message(message, "error")
        self.current.setFocus()

    def reject(self) -> None:
        if not self._busy:  # a troca já começou e não tem volta; só o bloqueio fecha a janela
            super().reject()

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        for widget in (
            self.current,
            self.new,
            self.repeat,
            self.change_button,
            self.cancel_button,
        ):
            widget.setEnabled(not busy)
