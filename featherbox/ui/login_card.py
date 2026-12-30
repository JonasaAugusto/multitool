"""Cartão "Senha do app" das Configurações: criar, trocar ou tirar."""

from __future__ import annotations

from PySide6.QtCore import Signal

from featherbox.core.login import Login
from featherbox.ui import dialogs
from featherbox.ui.api import Card, StatusLabel, button, muted, row
from featherbox.ui.login import LIMITS


class LoginCard(Card):
    creation_requested = Signal()  # a janela mostra a tela de criar senha
    changed = Signal()

    def __init__(self, login: Login) -> None:
        super().__init__("Senha do app")
        self.login = login
        self.state = StatusLabel()
        self.create_button = button("Criar senha")
        self.create_button.clicked.connect(self.create_password)
        self.remove_button = button("Tirar a senha")
        self.remove_button.clicked.connect(self.remove_password)
        self.status = StatusLabel()
        self.body.addWidget(muted(LIMITS))
        self.body.addWidget(self.state)
        self.body.addLayout(row(self.create_button, self.remove_button))
        self.body.addWidget(self.status)
        self.refresh()

    def refresh(self) -> None:
        enabled = self.login.enabled
        self.state.show_message(
            "O app pede a senha ao abrir." if enabled else "O app abre sem senha.",
            "ok" if enabled else "",
        )
        self.create_button.setText("Trocar a senha" if enabled else "Criar senha")
        self.remove_button.setVisible(enabled)
        self.status.show_message("")

    def create_password(self) -> None:
        if self._confirmed("Trocar a senha"):
            self.creation_requested.emit()

    def remove_password(self) -> None:
        if self._confirmed("Tirar a senha"):
            self.login.skip()
            self.refresh()
            self.changed.emit()

    def _confirmed(self, title: str) -> bool:
        """Quem encontra o app aberto não troca nem tira a senha sem saber a atual."""
        if not self.login.enabled:
            return True
        password = dialogs.ask_password(self, title, "Senha atual do app:")
        if not password:
            return False
        if self.login.check(password):
            return True
        self.status.show_message("Senha incorreta.", "error")
        return False
