"""Configurações: preferências (gravadas no DuckDB), DeepSeek e backup."""

from __future__ import annotations

import time

from pydantic import ValidationError
from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QLineEdit,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from featherbox.core.context import AppServices
from featherbox.core.threads import run_in_daemon
from featherbox.services.backup import MAX_FILE_SIZE, MIN_PASSWORD, AutoBackup, BackupError
from featherbox.services.gdrive import DriveError
from featherbox.ui import dialogs
from featherbox.ui.api import Card, StatusLabel, button, heading, muted, row

BACKUP_FILTER_NAME = "featherbox.fbbackup.zip"


def _combo(options: list[tuple[str, object]]) -> QComboBox:
    combo = QComboBox()
    for label, value in options:
        combo.addItem(label, value)
    return combo


class SettingsPage(QWidget):
    restored = Signal()  # dados substituídos por um backup

    def __init__(self, services: AppServices, auto: AutoBackup, parent: QWidget | None = None):
        super().__init__(parent)
        self.app = services
        self.auto = auto
        self.backup = auto.manager
        self.setObjectName("page")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(12)
        layout.addWidget(heading("Configurações"))
        layout.addWidget(self._preferences_card())
        layout.addWidget(self._deepseek_card())
        layout.addWidget(self._backup_card())
        layout.addWidget(muted(f"Dados do app: {services.paths.root}"))
        layout.addStretch(1)
        unsubscribe = auto.finished.subscribe(self._backup_finished)
        self.destroyed.connect(lambda *_: unsubscribe())
        self.load()

    def on_show(self) -> None:
        self.refresh_status()

    # -- preferências -------------------------------------------------------
    def _preferences_card(self) -> Card:
        card = Card("Preferências")
        form = QFormLayout()
        self.theme_style = _combo([("Fluent", "fluent"), ("Material", "material")])
        self.theme_mode = _combo([("Escuro", "dark"), ("Claro", "light")])
        self.sidebar = _combo([("Expandida", True), ("Recolhida", False)])
        self.login = QCheckBox("Pedir login simbólico (não é uma proteção de segurança)")
        self.retention = QSpinBox()
        self.retention.setRange(1, 365)
        self.retention.setSuffix(" dia(s)")
        self.interval = QSpinBox()
        self.interval.setRange(1, 1440)
        self.interval.setSuffix(" min")
        form.addRow("Estilo", self.theme_style)
        form.addRow("Modo", self.theme_mode)
        form.addRow("Barra lateral ao abrir", self.sidebar)
        form.addRow("Login", self.login)
        form.addRow("Retenção da Lixeira", self.retention)
        form.addRow("Intervalo do Ping", self.interval)
        card.body.addLayout(form)
        self.save_button = button("Salvar configurações", "primary", "save")
        self.save_button.clicked.connect(self.save)
        card.body.addLayout(row(self.save_button))
        self.status = StatusLabel()
        card.body.addWidget(self.status)
        return card

    def load(self) -> None:
        values = self.app.settings.values
        self.theme_style.setCurrentIndex(self.theme_style.findData(values.theme_style))
        self.theme_mode.setCurrentIndex(self.theme_mode.findData(values.theme_mode))
        self.sidebar.setCurrentIndex(0 if values.sidebar_expanded else 1)
        self.login.setChecked(values.login_enabled)
        self.retention.setValue(values.trash_retention_days)
        self.interval.setValue(values.ping_interval_minutes)
        self.refresh_status()

    def save(self) -> None:
        retention = self.retention.value()
        if retention < self.app.settings.values.trash_retention_days and (
            self.app.trash.count_pending()
            and not dialogs.confirm(
                self,
                "Reduzir retenção",
                "Itens da Lixeira mais antigos que o novo prazo serão excluídos agora.",
                "Reduzir",
            )
        ):
            return
        try:
            changed = self.app.settings.update(
                theme_style=self.theme_style.currentData(),
                theme_mode=self.theme_mode.currentData(),
                sidebar_expanded=self.sidebar.currentData(),
                login_enabled=self.login.isChecked(),
                trash_retention_days=retention,
                ping_interval_minutes=self.interval.value(),
            )
        except ValidationError:
            self.status.show_message("Algum valor é inválido.", "error")
            return
        self.status.show_message(
            "Configurações salvas." if changed else "Nada mudou.", "ok" if changed else ""
        )

    # -- DeepSeek -----------------------------------------------------------
    def _deepseek_card(self) -> Card:
        card = Card("DeepSeek (IA)")
        card.body.addWidget(
            muted(
                "A chave é sua, fica cifrada neste computador e não entra no backup. Nada é "
                "enviado sem uma ação sua."
            )
        )
        self.key_state = StatusLabel()
        card.body.addWidget(self.key_state)
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setPlaceholderText("Cole a nova chave")
        card.body.addWidget(self.key)
        save = button("Salvar chave")
        save.clicked.connect(self.save_key)
        remove = button("Remover chave", "danger")
        remove.clicked.connect(self.remove_key)
        self.test_key_button = button("Testar chave (envia uma mensagem curta)")
        self.test_key_button.clicked.connect(self.test_key)
        card.body.addLayout(row(save, remove, self.test_key_button))
        self.key_result = StatusLabel()
        card.body.addWidget(self.key_result)
        return card

    def save_key(self) -> None:
        value = self.key.text().strip()
        if not value:
            self.key_result.show_message("Cole a chave antes de salvar.", "warn")
            return
        self.app.settings.set_secret("deepseek_api_key", value)
        self.key.clear()
        self.key_result.show_message("Chave salva.", "ok")
        self.refresh_status()

    def remove_key(self) -> None:
        self.app.settings.set_secret("deepseek_api_key", None)
        self.key_result.show_message("Chave removida do app.", "ok")
        self.refresh_status()

    def test_key(self) -> None:
        self.test_key_button.setEnabled(False)
        self.key_result.show_message("Testando…", "busy")

        async def ping():
            return await self.app.deepseek.chat(
                [{"role": "user", "content": "Responda apenas: ok"}],
                reasoning_effort="none",
                max_tokens=5,
            )

        def done(result) -> None:
            self.test_key_button.setEnabled(True)
            self.key_result.show_message(f"Funcionando (modelo {result.model}).", "ok")

        def failed(error: Exception) -> None:
            self.test_key_button.setEnabled(True)
            self.key_result.show_message(str(error), "error")

        self.app.run_async(ping(), done, failed)

    # -- backup -------------------------------------------------------------
    def _backup_card(self) -> Card:
        card = Card("Backup")
        card.body.addWidget(
            muted(
                "O backup é cifrado com a sua senha de recuperação. Sem ela não há como "
                "restaurar. Chaves e tokens nunca entram no arquivo."
            )
        )
        self.password_state = StatusLabel()
        card.body.addWidget(self.password_state)
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText(f"Nova senha de recuperação (mín. {MIN_PASSWORD})")
        self.password_again = QLineEdit()
        self.password_again.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_again.setPlaceholderText("Repita a senha")
        card.body.addWidget(self.password)
        card.body.addWidget(self.password_again)
        define = button("Definir senha de recuperação")
        define.clicked.connect(self.set_password)
        card.body.addLayout(row(define))

        self.drive_state = StatusLabel()
        card.body.addWidget(self.drive_state)
        self.connect_button = button("Conectar conta Google", icon="cloud")
        self.connect_button.clicked.connect(self.connect_google)
        self.disconnect_button = button("Desconectar")
        self.disconnect_button.clicked.connect(self.disconnect_google)
        self.backup_button = button("Fazer backup agora")
        self.backup_button.clicked.connect(self.backup_now)
        self.restore_button = button("Restaurar do Google Drive")
        self.restore_button.clicked.connect(self.restore_from_drive)
        card.body.addLayout(
            row(
                self.connect_button, self.disconnect_button, self.backup_button, self.restore_button
            )
        )
        export = button("Exportar backup para arquivo")
        export.clicked.connect(self.export_file)
        load = button("Importar backup de arquivo")
        load.clicked.connect(self.import_file)
        card.body.addLayout(row(export, load))
        self.backup_status = StatusLabel()
        card.body.addWidget(self.backup_status)
        return card

    def refresh_status(self) -> None:
        stored = self.app.settings.get_secret("deepseek_api_key")
        if stored:
            self.key_state.show_message("Chave configurada no app.", "ok")
        elif self.app.env.deepseek_api_key.get_secret_value():
            self.key_state.show_message("Usando DEEPSEEK_API_KEY do ambiente/.env.", "ok")
        else:
            self.key_state.show_message("Nenhuma chave configurada.")
        has_password = self.backup.has_password
        self.password_state.show_message(
            "Senha de recuperação definida."
            if has_password
            else "Defina uma senha de recuperação para habilitar o backup.",
            "ok" if has_password else "warn",
        )
        drive = self.backup.drive
        configured, connected = drive.is_configured, drive.is_connected
        if not configured:
            text, level = "Google Drive não configurado (veja docs/BACKUP-GOOGLE.md).", ""
        elif not connected:
            text, level = "Conta Google desconectada.", ""
        else:
            last = self.app.settings.get_state("backup.last_ok")
            when = time.strftime("%d/%m/%Y %H:%M", time.localtime(last)) if last else "nunca"
            text, level = f"Conta Google conectada. Último backup: {when}.", "ok"
        self.drive_state.show_message(text, level)
        self.connect_button.setEnabled(configured and not connected)
        self.disconnect_button.setEnabled(connected)
        self.backup_button.setEnabled(configured and connected and has_password)
        self.restore_button.setEnabled(configured and connected)

    def set_password(self) -> None:
        if self.password.text() != self.password_again.text():
            self.backup_status.show_message("As senhas não conferem.", "error")
            return
        try:
            self.backup.set_password(self.password.text())
        except BackupError as error:
            self.backup_status.show_message(str(error), "error")
            return
        self.password.clear()
        self.password_again.clear()
        self.backup_status.show_message("Senha definida. Guarde-a em local seguro.", "ok")
        self.refresh_status()
        self.auto.request()

    def _run_blocking(self, message: str, work, done) -> None:
        self.backup_status.show_message(message, "busy")
        self.setEnabled(False)

        def finished(result) -> None:
            self.setEnabled(True)
            done(result)
            self.refresh_status()

        def failed(error: Exception) -> None:
            self.setEnabled(True)
            expected = isinstance(error, (BackupError, DriveError, OSError))
            self.backup_status.show_message(
                str(error) if expected else "Falha inesperada. Veja o log.", "error"
            )
            self.refresh_status()

        self.app.run_async(run_in_daemon(work), finished, failed)

    def connect_google(self) -> None:
        def done(_) -> None:
            self.backup_status.show_message("Conta conectada.", "ok")
            self.auto.request()

        self._run_blocking(
            "Autorize o acesso no navegador (até 5 minutos)…", self.backup.drive.connect, done
        )

    def disconnect_google(self) -> None:
        if not dialogs.confirm(
            self, "Desconectar", "Revogar o acesso e parar o backup automático?", "Desconectar"
        ):
            return
        self._run_blocking(
            "Desconectando…",
            self.backup.drive.disconnect,
            lambda _: self.backup_status.show_message("Conta desconectada.", "ok"),
        )

    def backup_now(self) -> None:
        self.backup_status.show_message("Enviando backup…", "busy")
        self.app.run_async(self.auto.run(replace=True))

    def _backup_finished(self, ok: bool, message: str) -> None:
        self.backup_status.show_message(message, "ok" if ok else "error")
        self.refresh_status()

    def export_file(self) -> None:
        if not self.backup.has_password:
            self.backup_status.show_message("Defina a senha de recuperação primeiro.", "warn")
            return
        target = dialogs.ask_save_path(self, BACKUP_FILTER_NAME, "Exportar backup")
        if not target:
            return
        try:
            self.backup.export_to(target)
        except (BackupError, OSError) as error:
            self.backup_status.show_message(str(error), "error")
            return
        self.backup_status.show_message(f"Backup exportado para {target}", "ok")

    def import_file(self) -> None:
        chosen = dialogs.ask_open_paths(self, filters="Backup do Featherbox (*.zip)")
        if not chosen:
            return
        try:
            # Conferido antes de ler: um arquivo enorme escolhido por engano não vai para a memória.
            if chosen[0].stat().st_size > MAX_FILE_SIZE:
                self.backup_status.show_message("Backup grande demais.", "error")
                return
            data = chosen[0].read_bytes()
        except OSError as error:
            self.backup_status.show_message(str(error), "error")
            return
        self.restore_data(data)

    def restore_from_drive(self) -> None:
        self._run_blocking("Baixando backup…", self.backup.download_from_drive, self.restore_data)

    def restore_data(self, data: bytes) -> None:
        password = dialogs.ask_password(self, "Restaurar backup", "Senha de recuperação do backup:")
        if not password:
            self.backup_status.show_message("Restauração cancelada.")
            return
        if not dialogs.confirm(
            self,
            "Restaurar backup",
            "As configurações e os dados das ferramentas deste computador serão substituídos.",
            "Restaurar",
        ):
            return
        try:
            count = self.backup.restore(data, password)
        except BackupError as error:
            self.backup_status.show_message(str(error), "error")
            return
        self.load()
        self.backup_status.show_message(f"Backup restaurado ({count} registro(s)).", "ok")
        self.restored.emit()
