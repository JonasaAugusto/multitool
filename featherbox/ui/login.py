"""Login simbólico: só uma barreira de fricção. NÃO é controle de segurança.

As credenciais são fixas e públicas; quem tem acesso ao usuário do Windows tem acesso aos dados.
A sessão persiste entre execuções até o usuário clicar em "Sair da sessão".
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from featherbox import APP_NAME
from featherbox.ui.api import Card, StatusLabel, button, heading
from featherbox.ui.branding import app_pixmap

USER = "admin"
PASSWORD = "1234"


class LoginPage(QWidget):
    accepted = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("page")
        outer = QVBoxLayout(self)
        card = Card()
        card.setFixedWidth(340)
        logo = QLabel()
        logo.setPixmap(app_pixmap(64))
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title = heading(APP_NAME)
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.user = QLineEdit()
        self.user.setPlaceholderText("Usuário")
        self.password = QLineEdit()
        self.password.setPlaceholderText("Senha")
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.returnPressed.connect(self.submit)
        self.user.returnPressed.connect(self.password.setFocus)
        enter = button("Entrar", "primary")
        enter.clicked.connect(self.submit)
        self.status = StatusLabel()
        for widget in (logo, title, self.user, self.password, enter, self.status):
            card.body.addWidget(widget)
        line = QHBoxLayout()
        line.addStretch(1)
        line.addWidget(card)
        line.addStretch(1)
        outer.addStretch(1)
        outer.addLayout(line)
        outer.addStretch(1)

    def submit(self) -> None:
        if self.user.text().strip() == USER and self.password.text() == PASSWORD:
            self.password.clear()
            self.status.clear()
            self.accepted.emit()
        else:
            self.status.show_message("Usuário ou senha incorretos.", "error")
