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
from dataclasses import replace
from typing import Any

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QHideEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from featherbox_kit.data import MemoryData
from featherbox_kit.files import FileError
from featherbox_kit.passwords import PasswordError, check_new
from featherbox_kit.qt.clipboard import SecretClipboard
from featherbox_kit.qt.password_field import PasswordField
from featherbox_kit.qt.widgets import Card, StatusLabel, ToolPage, button, muted, row

from . import logic
from .dialogs import (
    ChangePasswordDialog,
    ConfirmDialog,
    GeneratorDialog,
    SecretDialog,
    wipe,
)
from .session import DEFAULT_MINUTES, MINUTES, AutoLock, valid_minutes

_ID_ROLE = Qt.ItemDataRole.UserRole
_COPY_SECONDS = 20
_MINUTES_KEY = "bloqueio_min"
_CHECK_MS = 2000
_WARN_SECONDS = 30
_ACTIVITY = (QEvent.Type.KeyPress, QEvent.Type.MouseButtonPress, QEvent.Type.InputMethod)
_REVEAL_MS = 10_000
_NEW = logic.Entry(id="", title="")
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
        # A cópia tem prazo próprio e sobrevive ao bloqueio, para dar tempo de colar.
        self.clipboard = SecretClipboard(seconds=_COPY_SECONDS, parent=self)
        self.autolock = AutoLock()
        self._check_timer = QTimer(self, interval=_CHECK_MS)  # só anda com o cofre aberto
        self._check_timer.timeout.connect(self.check_autolock)
        self._dialog: SecretDialog | None = None
        self._shown: dict[str, logic.Entry] = {}  # itens na lista, por id
        self._entry = _NEW  # o item no formulário
        self._loaded: dict[str, str] = {}  # os campos dele, como a tela os mostrou

        if type(ctx.data) is MemoryData:
            temporary = StatusLabel()
            temporary.show_message("Este cofre não é guardado: ele some ao fechar.", "warn")
            self.body.addWidget(temporary)
        self.status = StatusLabel()  # no alto: embaixo, sumiria atrás da rolagem
        self.body.addWidget(self.status)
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
        self.body.addStretch()
        self._watch(self)
        self._unsubscribe = ctx.data_restored.subscribe(self._data_restored)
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
        self.change_button = button("Trocar senha-mestra…")
        self.change_button.clicked.connect(self.ask_change)
        self.minutes = QComboBox()
        for value in MINUTES:
            self.minutes.addItem(f"{value} minuto{'s' if value > 1 else ''}", value)
        self.minutes.activated.connect(self._minutes_chosen)
        layout.addLayout(row(self.lock_button, self.change_button))
        layout.addLayout(row(QLabel("Bloquear sem uso depois de"), self.minutes))
        layout.addWidget(
            muted(
                "O cofre se bloqueia sozinho depois de um tempo sem uso, ao sair desta tela, ao "
                "ocultar a janela e quando o Windows é bloqueado. O que não foi salvo se perde."
            )
        )
        self.warning = StatusLabel()
        layout.addWidget(self.warning)
        self.unreadable = StatusLabel()
        layout.addWidget(self.unreadable)
        self.content = QWidget()
        columns = QHBoxLayout(self.content)
        columns.setContentsMargins(0, 0, 0, 0)
        columns.setSpacing(12)
        columns.addWidget(self._build_list(), 1)
        columns.addWidget(self._build_form(), 2)
        layout.addWidget(self.content, 1)
        return panel

    def _build_list(self) -> QWidget:
        card = Card("Itens")
        self.search = QLineEdit()
        self.search.setPlaceholderText("Buscar por título, usuário, endereço ou notas")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _: self.refresh_list())
        card.body.addWidget(self.search)
        self.list = QListWidget()
        self.list.setMinimumHeight(160)
        self.list.currentItemChanged.connect(self._selected)
        card.body.addWidget(self.list, 1)
        self.count = muted("")
        card.body.addWidget(self.count)
        self.new_button = button("Novo item")
        self.new_button.clicked.connect(self.new_entry)
        card.body.addLayout(row(self.new_button))
        return card

    def _build_form(self) -> QWidget:
        card = Card("Item")
        self.title, self.username, self.url = QLineEdit(), QLineEdit(), QLineEdit()
        self.item_password = PasswordField()
        self._reveal = self.item_password.actions()[0]  # o botão de mostrar e ocultar
        self._reveal_timer = QTimer(self, singleShot=True, interval=_REVEAL_MS)
        self._reveal_timer.timeout.connect(self._hide_password)
        self._reveal.toggled.connect(self._password_revealed)
        self.notes = QPlainTextEdit()
        self.notes.setFixedHeight(90)
        self.notes.setTabChangesFocus(True)
        form = QFormLayout()
        form.addRow("Título", self.title)
        form.addRow("Usuário", self.username)
        form.addRow("Senha", self.item_password)
        self.copy_button = button("Copiar senha")
        self.copy_button.clicked.connect(self.copy_password)
        self.generate_button = button("Gerar senha…", icon="refresh")
        self.generate_button.clicked.connect(self.ask_generate)
        form.addRow("", row(self.copy_button, self.generate_button))
        form.addRow("Endereço", self.url)
        form.addRow("Notas", self.notes)
        card.body.addLayout(form)
        self.save_button = button("Salvar item", "primary", "save")
        self.save_button.clicked.connect(self.save_entry)
        self.delete_button = button("Excluir", "danger", "trash")
        self.delete_button.clicked.connect(self.ask_delete)
        card.body.addLayout(row(self.save_button, self.delete_button))
        return card

    # -- estados ------------------------------------------------------------
    def on_show(self) -> None:
        if not self.vault.is_open:
            self.refresh_state()
            self._focus()

    def hideEvent(self, event: QHideEvent) -> None:
        # Trocar de tela e ocultar a janela bloqueiam. Minimizar é um evento do sistema
        # ("espontâneo") e não bloqueia.
        if not event.spontaneous() and not self._closed:
            self.lock("O cofre foi bloqueado porque a tela foi fechada ou ocultada.")
        super().hideEvent(event)

    def _data_restored(self) -> None:
        self.lock("Uma cópia de segurança foi restaurada. Abra com a senha-mestra dela.")

    def _watch(self, root: QWidget) -> None:
        """Teclas e cliques em ``root`` contam como uso do cofre."""
        for widget in (root, *root.findChildren(QWidget)):
            widget.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() in _ACTIVITY:
            self.autolock.touch()
            if self.warning.text():
                self.warning.clear()
        return False

    def check_autolock(self) -> None:
        if self.autolock.should_lock():
            self.lock("O cofre foi bloqueado: ficou sem uso ou o Windows foi bloqueado.")
        elif self.autolock.remaining() <= _WARN_SECONDS and self._edits():
            self.warning.show_message(
                f"O cofre será bloqueado em menos de {_WARN_SECONDS} s, e a edição não salva se "
                "perde. Pressione uma tecla ou clique aqui para continuar.",
                "warn",
            )

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._unsubscribe()
        self.clipboard.clear_now()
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
        interrupted = self._jobs > 0 or not self.open_panel.isHidden()
        old, self.vault = self.vault, self._new_vault()
        self._check_timer.stop()
        self._clear_screen()
        if self._jobs:
            # Quem grava segura o cofre, e a tela não pode esperar.
            threading.Thread(target=old.lock, daemon=True).start()
        else:
            old.lock()
        self._show(self.unlock_panel)
        if self._closed:
            return
        self.refresh_state()
        if interrupted and not self.damaged_panel.isVisibleTo(self):
            self.status.show_message(reason)

    def _clear_screen(self) -> None:
        """Nada do cofre nem senha digitada fica em campo, lista, mensagem ou janela."""
        if self._dialog is not None:
            self._dialog.dismiss()
        self._shown, self._entry, self._loaded = {}, _NEW, {}
        self.list.blockSignals(True)
        self.list.clear()
        self.list.blockSignals(False)
        self._hide_password()
        wipe(self)
        for label in (self.count, self.unreadable, self.warning):
            label.clear()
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
        for widget in (
            self.create_panel,
            self.unlock_panel,
            self.content,
            self.minutes,
            self.change_button,
        ):
            widget.setEnabled(not self._jobs)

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
        if self.vault.unreadable:
            self.unreadable.show_message(
                f"{self.vault.unreadable} item(ns) não puderam ser lidos e não aparecem na lista. "
                "Eles continuam guardados; uma cópia de segurança anterior pode recuperá-los.",
                "warn",
            )
        self._load(_NEW)
        self.refresh_list()
        self._read_minutes()
        self._show(self.open_panel)
        self.autolock.touch()
        self._check_timer.start()

    def _not_opened(self, error: Exception, message: str) -> None:
        if isinstance(error, logic.VaultDamaged):
            self._show_damage(message)
            return
        self.refresh_state()
        self.status.show_message(message, "error")
        self._focus()

    # -- prazo --------------------------------------------------------------
    def _read_minutes(self) -> None:
        try:
            stored = self.ctx.data.get(_MINUTES_KEY)
        except FileError:
            stored = DEFAULT_MINUTES
        self._apply_minutes(valid_minutes(stored))

    def _apply_minutes(self, value: int) -> None:
        self.autolock.minutes = value
        self.minutes.setCurrentIndex(self.minutes.findData(value))

    def _minutes_chosen(self) -> None:
        value = self.minutes.currentData()
        if self._jobs or value == self.autolock.minutes:
            return

        def failed(_error: Exception, message: str) -> None:
            self._apply_minutes(self.autolock.minutes)
            self.status.show_message(message, "error")

        self._run(
            "Guardando o prazo…",
            lambda _vault: self.ctx.data.set(_MINUTES_KEY, value),
            lambda _: self._apply_minutes(value),
            failed,
            saves=True,
        )

    # -- lista e formulário -------------------------------------------------
    def refresh_list(self) -> None:
        if not self.vault.is_open or self._jobs:
            return
        found = self.vault.search(self.search.text())
        self._shown = {entry.id: entry for entry in found}
        self.list.blockSignals(True)
        self.list.clear()
        for entry in found:
            text = f"{entry.title}  ·  {entry.username}" if entry.username else entry.title
            item = QListWidgetItem(text)
            item.setData(_ID_ROLE, entry.id)
            self.list.addItem(item)
            if entry.id == self._entry.id:
                self.list.setCurrentItem(item)
        self.list.blockSignals(False)
        total = len(self.vault.entries())
        if not total:
            self.count.setText("O cofre está vazio. Preencha ao lado e salve.")
        else:
            self.count.setText(f"{len(found)} de {total}" if found else "Nada encontrado.")

    def _widgets(self) -> dict[str, QLineEdit | QPlainTextEdit]:
        return {
            "title": self.title,
            "username": self.username,
            "password": self.item_password,
            "url": self.url,
            "notes": self.notes,
        }

    def _values(self) -> dict[str, str]:
        return {
            name: field.toPlainText() if isinstance(field, QPlainTextEdit) else field.text()
            for name, field in self._widgets().items()
        }

    def _edits(self) -> dict[str, str]:
        """Só o que a pessoa mudou: a tela pode mostrar um texto de forma diferente da guardada."""
        return {k: text for k, text in self._values().items() if text != self._loaded.get(k, "")}

    def _fill(self, name: str, text: str) -> None:
        field = self._widgets()[name]
        if isinstance(field, QPlainTextEdit):
            field.setPlainText(text)
        else:
            field.setText(text)
            field.setCursorPosition(0)

    def _load(self, entry: logic.Entry) -> None:
        self._entry = entry
        self._hide_password()
        for name in self._widgets():
            self._fill(name, getattr(entry, name))
        self._loaded = self._values()
        self.delete_button.setEnabled(bool(entry.id))
        self.status.clear()

    def _selected(self, item: QListWidgetItem | None, _previous: Any = None) -> None:
        if item is None or item.data(_ID_ROLE) == self._entry.id:
            return
        entry = self._shown[item.data(_ID_ROLE)]
        if self._edits():
            # A lista ainda está processando o clique: a seleção volta depois.
            QTimer.singleShot(0, self, self.refresh_list)
        self._leave_form(entry)

    def new_entry(self) -> None:
        self._leave_form(_NEW)

    def _leave_form(self, entry: logic.Entry) -> None:
        """Troca o item do formulário, perguntando antes se há algo não salvo."""

        def leave() -> None:
            self._load(entry)
            self.refresh_list()
            if entry is _NEW:
                self.title.setFocus()

        if self._edits():
            self._open_dialog(
                ConfirmDialog(
                    "Alterações não salvas",
                    "Descartar o que você editou?",
                    "Descartar",
                    leave,
                    self,
                )
            )
        else:
            leave()

    def _open_dialog(self, dialog: SecretDialog) -> None:
        if self._dialog is not None:
            self._dialog.dismiss()
        self._dialog = dialog
        self._watch(dialog)
        dialog.finished.connect(self._dialog_closed)
        dialog.open()

    def _dialog_closed(self) -> None:
        self._dialog = None

    def save_entry(self) -> None:
        if self._jobs or not self.vault.is_open:
            return
        edits = self._edits()
        if self._entry.id and not edits:
            self.status.show_message("Nada mudou neste item.")
            return
        entry = replace(self._entry, **edits)
        self._run(
            "Salvando…",
            lambda vault: vault.update(entry) if entry.id else vault.add(entry),
            self._saved,
            self._not_saved,
            saves=True,
            late=("O item foi salvo antes do bloqueio.", "A última alteração não foi salva."),
        )

    def _saved(self, entry: logic.Entry) -> None:
        self._load(entry)
        self.refresh_list()
        self.status.show_message("Item salvo.", "ok")

    def _not_saved(self, error: Exception, message: str) -> None:
        if isinstance(error, logic.VaultLocked):
            self.lock(message)
            return
        # Outra janela pode ter mudado ou excluído o item: mostra o que está guardado, com o que a
        # pessoa editou por cima.
        edits = self._edits()
        current = {entry.id: entry for entry in self.vault.entries()}.get(self._entry.id, _NEW)
        if current != self._entry:
            if current is _NEW:
                edits = self._values()
            self._load(current)
            for name, text in edits.items():
                self._fill(name, text)
        self.refresh_list()
        self.status.show_message(message, "error")

    def ask_delete(self) -> None:
        if self._jobs or not self._entry.id:
            return
        entry_id = self._entry.id
        self._open_dialog(
            ConfirmDialog(
                "Excluir item",
                f"Excluir “{self._entry.title}” de vez? Cópias de segurança feitas antes "
                "continuam com ele.",
                "Excluir",
                lambda: self._delete(entry_id),
                self,
            )
        )

    def _delete(self, entry_id: str) -> None:
        self._run(
            "Excluindo…",
            lambda vault: vault.remove(entry_id),
            lambda _: self._deleted(),
            self._not_saved,
            saves=True,
            late=("O item foi excluído antes do bloqueio.", "O item não foi excluído."),
        )

    def _deleted(self) -> None:
        self._load(_NEW)
        self.refresh_list()
        self.status.show_message("Item excluído.", "ok")

    # -- senha do item ------------------------------------------------------
    def copy_password(self) -> None:
        password = self.item_password.text()
        if not password:
            self.status.show_message("Este item não tem senha.", "warn")
            return
        self.clipboard.copy(password)
        self.status.show_message(
            f"Senha copiada, fora do histórico do Windows. Será apagada em {_COPY_SECONDS} s.", "ok"
        )

    def _hide_password(self) -> None:
        # Pela lista do campo: se o programa termina com a tela aberta, o botão some antes dele.
        for action in self.item_password.actions():
            action.setChecked(False)

    def _password_revealed(self, visible: bool) -> None:
        if visible:
            self._reveal_timer.start()
        else:
            self._reveal_timer.stop()

    def ask_generate(self) -> None:
        if not self._jobs and self.vault.is_open:
            self._open_dialog(GeneratorDialog(self._use_generated, self))

    def _use_generated(self, password: str) -> None:
        self._fill("password", password)
        self.status.show_message("Senha preenchida. Falta salvar o item.", "warn")

    # -- senha-mestra -------------------------------------------------------
    def ask_change(self) -> None:
        if not self._jobs and self.vault.is_open:
            self._open_dialog(ChangePasswordDialog(self._change, self))

    def _change(self, current: str, new: str) -> None:
        self._run(
            "Trocando a senha-mestra…",
            lambda vault: vault.change_password(current, new),
            lambda _: self._changed(),
            self._not_changed,
            saves=True,
            late=(
                "A senha-mestra foi trocada antes do bloqueio. Use a nova.",
                "A senha-mestra não foi trocada. Use a de antes.",
            ),
        )

    def _changed(self) -> None:
        if self._dialog is not None:
            self._dialog.dismiss()
        self.status.show_message("Senha-mestra trocada.", "ok")

    def _not_changed(self, error: Exception, message: str) -> None:
        if isinstance(error, logic.VaultLocked):
            self.lock(message)
        elif isinstance(self._dialog, ChangePasswordDialog):
            self._dialog.fail(message)


if __name__ == "__main__":
    import argparse
    import sys

    from featherbox_kit.data import JsonData
    from featherbox_kit.qt.host import StandaloneContext, run_page

    parser = argparse.ArgumentParser(description="Abre o cofre de senhas em uma janela própria.")
    parser.add_argument(
        "--dados",
        metavar="ARQUIVO.json",
        help="guarda o cofre neste arquivo, com o conteúdo cifrado; sem ele, some ao fechar",
    )
    path = parser.parse_args().dados
    if not path:
        print("Aviso: sem --dados, o cofre some ao fechar a janela.", file=sys.stderr)
    context = StandaloneContext("cofre_senhas", data=JsonData(path) if path else None)
    raise SystemExit(run_page(VaultPage, context, title="Cofre de senhas"))
