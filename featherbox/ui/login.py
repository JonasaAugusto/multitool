"""Entrada do app: escolher na primeira abertura se há senha, digitá-la e recuperá-la."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QStackedWidget, QVBoxLayout, QWidget

from featherbox import APP_NAME
from featherbox.core.login import (
    MAX_PASSWORD,
    MIN_PASSWORD,
    Login,
    LoginError,
    check_new_password,
    new_recovery_code,
)
from featherbox.ui.api import Card, StatusLabel, button, heading, muted, subtitle
from featherbox.ui.branding import app_pixmap

LIMITS = (
    "A senha impede que outra pessoa abra o app neste Windows. Ela não protege de um vírus nem de "
    "quem tem controle do seu usuário do Windows."
)


def _password(placeholder: str) -> QLineEdit:
    field = QLineEdit()
    field.setEchoMode(QLineEdit.EchoMode.Password)
    field.setMaxLength(MAX_PASSWORD)
    field.setPlaceholderText(placeholder)
    field.setAccessibleName(placeholder)
    return field


class LoginPage(QWidget):
    accepted = Signal()
    cancelled = Signal()

    def __init__(self, login: Login, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.login = login
        self._code = ""
        self._can_cancel = False
        self._clipboard = None  # criado só ao copiar o código (não pesa na abertura)
        self.setObjectName("page")
        card = Card()
        card.setFixedWidth(420)
        logo = QLabel()
        logo.setPixmap(app_pixmap(64))
        title = heading(APP_NAME)
        for label in (logo, title):
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            card.body.addWidget(label)
        self.steps = QStackedWidget()
        card.body.addWidget(self.steps)
        self.status = StatusLabel()
        card.body.addWidget(self.status)
        self.choice = self._choice_step()
        self.creation = self._creation_step()
        self.code_step = self._code_step()
        self.entry = self._entry_step()
        self.recovery = self._recovery_step()
        line = QHBoxLayout()
        line.addStretch(1)
        line.addWidget(card)
        line.addStretch(1)
        outer = QVBoxLayout(self)
        outer.addStretch(1)
        outer.addLayout(line)
        outer.addStretch(1)

    # -- passos --------------------------------------------------------------
    def _step(self, *widgets: QWidget) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        for widget in widgets:
            layout.addWidget(widget)
        layout.addStretch(1)
        self.steps.addWidget(page)
        return page

    def _choice_step(self) -> QWidget:
        self.with_password = button("Criar uma senha", "primary")
        self.with_password.clicked.connect(lambda: self._go(self.creation, self.new_password))
        self.without_password = button("Usar sem senha")
        self.without_password.clicked.connect(self._skip)
        return self._step(
            subtitle("Quer uma senha para abrir o app?"),
            muted(f"{LIMITS} Dá para mudar depois em Configurações."),
            self.with_password,
            self.without_password,
        )

    def _creation_step(self) -> QWidget:
        self.new_password = _password(f"Nova senha (mín. {MIN_PASSWORD} caracteres)")
        self.new_again = _password("Repita a senha")
        self.new_password.returnPressed.connect(self.new_again.setFocus)
        self.new_again.returnPressed.connect(self._create)
        self.create_button = button("Continuar", "primary")
        self.create_button.clicked.connect(self._create)
        self.back_button = button("Voltar")
        self.back_button.clicked.connect(self._leave_creation)
        return self._step(
            subtitle("Crie a sua senha"),
            self.new_password,
            self.new_again,
            self.create_button,
            self.back_button,
        )

    def _code_step(self) -> QWidget:
        self.code_label = heading("")
        self.code_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.code_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.copy_button = button("Copiar código")
        self.copy_button.clicked.connect(self._copy)
        self.finish_button = button("Já guardei o código", "primary")
        self.finish_button.clicked.connect(self._finish)
        return self._step(
            subtitle("Guarde este código"),
            muted(
                "Se você esquecer a senha, só ele permite criar outra. Ele não aparece de novo. "
                "Guarde fora deste app. A senha passa a valer quando você confirmar."
            ),
            self.code_label,
            self.copy_button,
            self.finish_button,
        )

    def _entry_step(self) -> QWidget:
        self.password = _password("Senha")
        self.password.returnPressed.connect(self.submit)
        self.enter_button = button("Entrar", "primary")
        self.enter_button.clicked.connect(self.submit)
        self.forgot_button = button("Esqueci a senha")
        self.forgot_button.clicked.connect(lambda: self._go(self.recovery, self.recovery_code))
        return self._step(self.password, self.enter_button, self.forgot_button)

    def _recovery_step(self) -> QWidget:
        self.recovery_code = QLineEdit()
        self.recovery_code.setMaxLength(64)
        self.recovery_code.setPlaceholderText("XXXXX-XXXXX-XXXXX-XXXXX")
        self.recovery_code.setAccessibleName("Código de recuperação")
        self.recovery_code.returnPressed.connect(self._recover)
        self.recover_button = button("Criar outra senha", "primary")
        self.recover_button.clicked.connect(self._recover)
        back = button("Voltar")
        back.clicked.connect(lambda: self._go(self.entry, self.password))
        return self._step(
            subtitle("Digite o código de recuperação"),
            muted("É o código mostrado quando a senha foi criada. Seus dados continuam aqui."),
            self.recovery_code,
            self.recover_button,
            back,
        )

    # -- ações ---------------------------------------------------------------
    def start(self) -> None:
        """Mostra o passo que cabe agora: a escolha, se ainda não houve, ou a senha."""
        self._can_cancel = False
        self._clear()
        if self.login.pending:
            self._go(self.choice, self.with_password)
        else:
            self._go(self.entry, self.password)

    def start_creation(self) -> None:
        """Vindo de Configurações, já com a senha atual conferida, se havia uma."""
        self._clear()
        self._can_cancel = True
        self._go(self.creation, self.new_password)

    def submit(self) -> None:
        if self.login.check(self.password.text()):
            self._done()
        else:
            self.password.selectAll()
            self.status.show_message("Senha incorreta.", "error")

    def _go(self, step: QWidget, focus: QWidget) -> None:
        self.status.clear()
        self.status.hide()
        self.steps.setCurrentWidget(step)
        focus.setFocus()

    def _clear(self) -> None:
        self._code = ""
        self.code_label.clear()
        for field in (self.password, self.new_password, self.new_again, self.recovery_code):
            field.clear()

    def _skip(self) -> None:
        self.login.skip()
        self._done()

    def _create(self) -> None:
        try:
            check_new_password(self.new_password.text(), self.new_again.text())
        except LoginError as error:
            self.status.show_message(str(error), "error")
            return
        self._code = new_recovery_code()
        self.code_label.setText(self._code)
        self._go(self.code_step, self.copy_button)

    def _copy(self) -> None:
        if self._clipboard is None:
            from featherbox_kit.qt.clipboard import SecretClipboard

            self._clipboard = SecretClipboard(parent=self)
        self._clipboard.copy(self._code)
        self.status.show_message("Código copiado, fora do histórico do Windows.", "ok")

    def _finish(self) -> None:
        self.login.create(self.new_password.text(), self._code)
        self._done()

    def _leave_creation(self) -> None:
        if self._can_cancel:
            self._clear()
            self.cancelled.emit()
        else:
            self.start()

    def _recover(self) -> None:
        if self.login.check_code(self.recovery_code.text()):
            self.recovery_code.clear()
            self._go(self.creation, self.new_password)
        else:
            self.status.show_message("Código incorreto.", "error")

    def shutdown(self) -> None:
        if self._clipboard is not None:
            self._clipboard.clear_now()

    def _done(self) -> None:
        if self._clipboard is not None:
            self._clipboard.clear_now()
        self._clear()
        self.status.clear()
        self.accepted.emit()
