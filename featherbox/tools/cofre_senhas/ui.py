"""Tela do cofre de senhas.

Nenhuma derivação ou gravação roda na thread da interface: as duas podem demorar segundos. Enquanto
uma está em andamento, a tela também não lê os dados nem o cofre, porque a leitura esperaria por
ela. Bloquear não espera: troca o objeto do cofre, limpa a tela e descarta a chave em seguida.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Callable
from typing import Any

from PySide6.QtWidgets import QCheckBox, QFormLayout, QVBoxLayout, QWidget

from featherbox_kit.data import MemoryData
from featherbox_kit.files import FileError
from featherbox_kit.passwords import PasswordError, check_new
from featherbox_kit.qt.password_field import PasswordField
from featherbox_kit.qt.widgets import Card, StatusLabel, ToolPage, button, muted, row

from . import logic
from .dialogs import wipe

_log = logging.getLogger(__name__)
_EXPECTED = (logic.VaultError, PasswordError, FileError)  # a mensagem pode ir para a tela


class VaultPage(ToolPage):
    params = logic.DEFAULT  # custo ao criar e ao trocar a senha-mestra

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.vault = self._new_vault()
        self._session = 0  # muda a cada bloqueio: o que começou antes não chega mais à tela
        self._jobs = 0  # trabalhos em outra thread
        self._closed = False

        if type(ctx.data) is MemoryData:
            temporary = StatusLabel()
            temporary.show_message("Este cofre não é guardado: ele some ao fechar.", "warn")
            self.body.addWidget(temporary)
        self.create_panel = self._build_create()
        self.unlock_panel = self._build_unlock()
        self.damaged_panel = self._build_damaged()
        self.open_panel = self._build_open()
        self._panels = (
            self.create_panel,
            self.unlock_panel,
            self.damaged_panel,
            self.open_panel,
        )
        for panel in self._panels:
            self.body.addWidget(panel, int(panel is self.open_panel))
        self.status = StatusLabel()
        self.body.addWidget(self.status)
        self.body.addStretch()
        self.refresh_state()

    def _new_vault(self) -> logic.Vault:
        return logic.Vault(self.ctx.data, params=self.params)

    # -- montagem -----------------------------------------------------------
    def _build_create(self) -> QWidget:
        card = Card("Criar o cofre")
        card.body.addWidget(
            muted(
                "Tudo o que você guardar aqui, inclusive os títulos, é cifrado com uma "
                "senha-mestra que só você sabe. Escolha uma com 12 caracteres ou mais; várias "
                "palavras soltas são fáceis de lembrar e difíceis de adivinhar."
            )
        )
        warning = StatusLabel()
        warning.show_message(
            "Se esquecer a senha-mestra, ninguém recupera estas senhas: nem o Featherbox, "
            "nem o backup.",
            "warn",
        )
        card.body.addWidget(warning)
        self.new_password, self.new_repeat = PasswordField(), PasswordField()
        form = QFormLayout()
        form.addRow("Senha-mestra", self.new_password)
        form.addRow("Repita a senha-mestra", self.new_repeat)
        card.body.addLayout(form)
        self.understood = QCheckBox("Entendi: sem a senha-mestra, perco o que estiver no cofre")
        card.body.addWidget(self.understood)
        self.create_button = button("Criar cofre", "primary", "shield")
        self.create_button.setEnabled(False)
        self.understood.toggled.connect(self.create_button.setEnabled)
        self.create_button.clicked.connect(self.create_vault)
        self.new_repeat.returnPressed.connect(self.create_vault)
        card.body.addLayout(row(self.create_button))
        return card

    def _build_unlock(self) -> QWidget:
        card = Card("Cofre bloqueado")
        self.password = PasswordField()
        form = QFormLayout()
        form.addRow("Senha-mestra", self.password)
        card.body.addLayout(form)
        self.unlock_button = button("Abrir cofre", "primary", "shield")
        self.unlock_button.clicked.connect(self.unlock)
        self.password.returnPressed.connect(self.unlock)
        card.body.addLayout(row(self.unlock_button))
        return card

    def _build_damaged(self) -> QWidget:
        card = Card("Cofre danificado")
        self.damage = StatusLabel()
        card.body.addWidget(self.damage)
        card.body.addWidget(
            muted(
                "Restaure uma cópia de segurança feita antes do problema. Não é possível criar "
                "outro cofre por cima: isso impediria recuperar o que ainda está guardado."
            )
        )
        retry = button("Verificar de novo", icon="refresh")
        retry.clicked.connect(self.refresh_state)
        card.body.addLayout(row(retry))
        return card

    def _build_open(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self.lock_button = button("Bloquear agora", icon="shield")
        self.lock_button.clicked.connect(lambda: self.lock())
        layout.addLayout(row(self.lock_button))
        return panel

    # -- estados ------------------------------------------------------------
    def on_show(self) -> None:
        if not self.vault.is_open:
            self.refresh_state()
            self._focus()

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.lock()

    def refresh_state(self) -> None:
        """Mostra a parte da tela que vale agora."""
        if self.vault.is_open:
            self._show(self.open_panel)
            return
        if self._jobs:
            return  # ler os dados esperaria pela gravação em curso; ao terminar, volta aqui
        try:
            if self.vault.exists:
                self._show(self.unlock_panel)
            elif self.ctx.data.items(logic.RECORDS):
                self._show_damage("Há itens guardados, mas falta o cabeçalho do cofre.")
            else:
                self._show(self.create_panel)
        except FileError as error:
            self._show_damage(str(error))

    def _show(self, panel: QWidget) -> None:
        for other in self._panels:
            other.setVisible(other is panel)

    def _show_damage(self, text: str) -> None:
        self.status.clear()
        self.damage.show_message(text, "error")
        self._show(self.damaged_panel)

    def _focus(self) -> None:
        for field in (self.password, self.new_password):
            if field.isVisible():
                field.setFocus()

    def lock(self, reason: str = "") -> None:
        """Bloqueia já, mesmo com uma gravação em andamento, que termina sozinha."""
        self._session += 1
        interrupted = self.vault.is_open or self._jobs > 0
        old, self.vault = self.vault, self._new_vault()
        self._clear_screen()
        if self._jobs:
            # Quem grava segura o cofre, e a tela não pode esperar.
            threading.Thread(target=old.lock, daemon=True).start()
        else:
            old.lock()
        if self._closed:
            return
        self._show(self.unlock_panel)
        self.refresh_state()
        if interrupted and not self.damaged_panel.isVisibleTo(self):
            self.status.show_message(reason)

    def _clear_screen(self) -> None:
        """Nada do cofre nem senha digitada fica em campo, lista, mensagem ou janela."""
        wipe(self)
        self.understood.setChecked(False)
        self.status.clear()

    # -- trabalho em outra thread -------------------------------------------
    def _run(
        self,
        text: str,
        action: Callable[[logic.Vault], Any],
        done: Callable[[Any], None],
        failed: Callable[[Exception, str], None],
        *,
        saves: bool = False,
        late: tuple[str, str] = ("", ""),
    ) -> None:
        """Executa ``action(cofre)`` e entrega o resultado, se o cofre não for bloqueado antes.

        ``late`` são os avisos para esse caso: se deu certo e se falhou.
        """
        vault, session = self.vault, self._session

        def work() -> Any:
            try:
                return action(vault)
            finally:
                if session != self._session:
                    vault.lock()  # o bloqueio pode ter vindo antes de a chave existir

        def finish(callback: Callable[[], None], notice: tuple[str, str]) -> None:
            self._jobs -= 1
            if self._closed:
                return
            self._update_busy()
            if session == self._session:
                self.status.clear()
                callback()
                return
            if not self.vault.is_open:
                self.refresh_state()
            if notice[0]:
                self.status.show_message(*notice)

        def on_done(result: Any) -> None:
            if saves and not self._closed:
                self.ctx.confirm_change()
            finish(lambda: done(result), (late[0], "ok"))

        def on_error(error: Exception) -> None:
            if isinstance(error, _EXPECTED):
                message = str(error)
            else:  # o conteúdo do erro poderia ter um segredo
                _log.error("Falha inesperada no cofre: %s", type(error).__name__)
                message = "Algo deu errado. Tente de novo."
            finish(lambda: failed(error, message), (late[1], "warn"))

        self._jobs += 1
        self._update_busy()
        self.status.show_message(text, "busy")
        self.ctx.run_async(asyncio.to_thread(work), on_done, on_error)

    def _update_busy(self) -> None:
        for panel in (self.create_panel, self.unlock_panel):
            panel.setEnabled(not self._jobs)

    # -- criar e abrir ------------------------------------------------------
    def create_vault(self) -> None:
        if self._jobs or not self.understood.isChecked():
            return
        try:
            check_new(self.new_password.text(), self.new_repeat.text())
        except PasswordError as error:
            self.status.show_message(str(error), "error")
            return
        password = self.new_password.take()
        self.new_repeat.wipe()
        self._run(
            "Criando o cofre…",
            lambda vault: vault.create(password),
            lambda _: self._opened(),
            self._not_opened,
            saves=True,
            late=("O cofre foi criado e está bloqueado.", "O cofre não foi criado."),
        )

    def unlock(self) -> None:
        if self._jobs:
            return
        password = self.password.take()
        if not password:
            self.status.show_message("Digite a senha-mestra.", "error")
            return
        self._run(
            "Abrindo o cofre…",
            lambda vault: vault.unlock(password),
            lambda _: self._opened(),
            self._not_opened,
        )

    def _opened(self) -> None:
        self.understood.setChecked(False)
        self._show(self.open_panel)

    def _not_opened(self, error: Exception, message: str) -> None:
        if isinstance(error, logic.VaultDamaged):
            self._show_damage(message)
            return
        self.refresh_state()
        self.status.show_message(message, "error")
        self._focus()
