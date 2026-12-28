"""Inicialização e ciclo de vida do app."""

from __future__ import annotations

import asyncio
import hashlib
import multiprocessing
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from loguru import logger
from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QProgressDialog, QSystemTrayIcon

from featherbox import APP_NAME, __version__
from featherbox.core import update_source
from featherbox.core.context import (
    TOOL_TASK,
    AppServices,
    CredentialsUnreadableError,
    create_services,
    start_over_credentials,
)
from featherbox.core.crypto import KeyUnavailableError
from featherbox.core.events import set_dispatcher
from featherbox.core.log import setup_logging
from featherbox.core.paths import AppPaths, default_data_dir
from featherbox.core.threads import run_in_daemon
from featherbox.core.version_copy import (
    VersionCopyError,
    copy_before,
    mark_opened,
    remove_previous,
)
from featherbox.services.backup import AutoBackup, BackupManager
from featherbox.ui import dialogs, theme
from featherbox.ui.branding import app_icon
from featherbox.ui.close_dialog import HIDE, QUIT, CloseDialog
from featherbox.ui.main_window import MainWindow
from featherbox.ui.tray import Tray

if TYPE_CHECKING:
    from featherbox.ui.update_view import UpdateCenter

CLEANUP_INTERVAL_MS = 60 * 60 * 1000
CLOSE_BACKUP_TIMEOUT = 45
REMOVE_PREVIOUS_AFTER = 30  # segundos: até lá, a versão nova já mostrou que abre


class SingleInstance(QObject):
    """O banco só admite um processo: a segunda execução apenas traz a janela à frente."""

    activated = Signal()

    def __init__(self, key: str) -> None:
        super().__init__()
        self.name = "featherbox-" + hashlib.sha256(key.lower().encode()).hexdigest()[:16]
        self.server: QLocalServer | None = None

    def acquire(self) -> bool:
        socket = QLocalSocket()
        socket.connectToServer(self.name)
        if socket.waitForConnected(500):
            socket.write(b"show")
            socket.waitForBytesWritten(500)
            socket.disconnectFromServer()
            return False
        QLocalServer.removeServer(self.name)
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.server.newConnection.connect(self._connection)
        self.server.listen(self.name)
        return True

    def _connection(self) -> None:
        connection = self.server.nextPendingConnection()
        if connection:
            connection.disconnected.connect(connection.deleteLater)
        self.activated.emit()


class Shell(QObject):
    """Liga núcleo, janela, bandeja e backup."""

    def __init__(self, app: QApplication, services: AppServices, done: asyncio.Event) -> None:
        super().__init__()
        self.qt = app
        self.services = services
        self.done = done
        self.quitting = False
        self.updates: UpdateCenter | None = None
        self.auto = AutoBackup(BackupManager(services))
        values = services.settings.values
        theme.apply_theme(app, values.theme_style, values.theme_mode, services.paths.theme_cache)
        self.window = MainWindow(services, self.auto)
        self.window.close_requested.connect(self.on_close_requested)
        self.tray: Tray | None = None
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = Tray(services, self.show_window, self.request_quit)
        self.timer = QTimer(self)
        self.timer.setInterval(CLEANUP_INTERVAL_MS)
        self.timer.timeout.connect(self.cleanup)
        services.settings.changed.subscribe(self.on_settings_changed)
        services.hub.config_confirmed.subscribe(self.auto.request)
        self.auto.finished.subscribe(self.on_backup_finished)
        app.commitDataRequest.connect(self._session_ending)

    def start(self) -> None:
        self.services.trash.purge_temp()
        self.cleanup()
        self.timer.start()
        self.window.show()

    def attach_updates(self, root: Path) -> None:
        """Só ``main`` chama, e só no app instalado: testes e capturas não procuram nada."""
        from featherbox.services.updater import Updater
        from featherbox.ui.update_view import UpdateCenter

        updater = Updater(root, __version__, True, self.request_quit, self.current_work)
        self.updates = UpdateCenter(
            self.services, updater, self.window, self.tray, self.show_window
        )
        self.window.updates = self.updates
        self.updates.start(updater.clean_leftovers())

    def current_work(self) -> str:
        """O que não pode ser interrompido agora, para a tela; vazio se nada."""
        modal = QApplication.activeModalWidget()
        if modal is not None:
            title = modal.windowTitle()
            return f"a caixa “{title}”, que está aberta" if title else "uma caixa que está aberta"
        if self.auto.running:
            return "o backup no Google Drive"
        busy = [s.text for s in self.services.hub.signals.values() if s.level == "busy"]
        if busy:
            return "; ".join(busy)
        names = [task.get_name() for task in self.services.running_tasks()]
        tools = {name.removeprefix(TOOL_TASK) for name in names if name.startswith(TOOL_TASK)}
        if tools:
            return ", ".join(sorted(tools))
        return "uma tarefa do app" if names else ""

    def cleanup(self) -> None:
        try:
            self.services.trash.cleanup(self.services.settings.values.trash_retention_days)
        except Exception:
            logger.exception("Falha na limpeza da Lixeira")

    def show_window(self) -> None:
        if self.window.isMinimized():
            self.window.showNormal()
        self.window.show()
        self.window.raise_()
        self.window.activateWindow()

    def on_settings_changed(self, keys: set[str]) -> None:
        values = self.services.settings.values
        if keys & {"theme_style", "theme_mode"}:
            theme.apply_theme(
                self.qt, values.theme_style, values.theme_mode, self.services.paths.theme_cache
            )
            self.window.rebuild_views()
            if self.tray:
                self.tray.refresh()
        if "sidebar_expanded" in keys:
            self.window.sidebar.set_expanded(values.sidebar_expanded)
        if "login_enabled" in keys:
            # Quem está usando o app e ativa o login continua na sessão.
            if values.login_enabled:
                self.services.settings.set_state("session_active", True)
            self.window.apply_login()
        if "trash_retention_days" in keys:
            self.cleanup()
            if "trash" in self.window.pages:
                self.window.pages["trash"].widget().refresh()
        self.auto.request()

    def on_backup_finished(self, ok: bool, message: str) -> None:
        if not ok and self.tray and not self.quitting:
            self.tray.notify("Backup não enviado", message)

    # -- fechar e sair ------------------------------------------------------
    def on_close_requested(self) -> None:
        if self.quitting:
            return
        tray_available = self.tray is not None
        active = [s.text for s in self.services.hub.signals.values()]
        choice = CloseDialog(active, tray_available, self.window).ask()
        if choice == HIDE:
            self.window.hide()
        elif choice == QUIT:
            self.request_quit()

    def request_quit(self) -> None:
        if not self.quitting:
            self.quitting = True
            asyncio.get_event_loop().create_task(self.quit())

    async def quit(self) -> None:
        """Saída real: último backup (com prazo), encerra serviços e fecha o banco."""
        self.quitting = True
        try:
            if self.updates:
                await self.updates.stop()
            if self.auto.manager.drive_ready:
                await self._final_backup()
        finally:
            self.finalize()
            self.done.set()

    async def _final_backup(self) -> None:
        progress = QProgressDialog("Enviando backup antes de sair…", "Sair sem esperar", 0, 0)
        progress.setWindowTitle(APP_NAME)
        progress.setMinimumDuration(0)
        progress.show()
        task = asyncio.get_event_loop().create_task(self.auto.run())
        cancelled = asyncio.Event()
        progress.canceled.connect(cancelled.set)
        waiter = asyncio.get_event_loop().create_task(cancelled.wait())
        done, _ = await asyncio.wait(
            {task, waiter}, timeout=CLOSE_BACKUP_TIMEOUT, return_when=asyncio.FIRST_COMPLETED
        )
        if task not in done:
            logger.warning("Saída sem concluir o backup")
            task.cancel()
        waiter.cancel()
        progress.canceled.disconnect()
        progress.close()

    def finalize(self) -> None:
        self.timer.stop()
        if self.updates:
            self.updates.close()
        self.window.allow_close = True
        self.window.shutdown()
        self.window.hide()
        if self.tray:
            self.tray.close()
        self.services.shutdown()

    def _session_ending(self, *_) -> None:
        """Windows desligando: não segurar o encerramento com o modal."""
        self.window.allow_close = True


def _log_unhandled(kind, value, trace) -> None:
    logger.opt(exception=(kind, value, trace)).error("Erro não tratado")


def create_qt_app() -> QApplication:
    os.environ.setdefault("QT_API", "pyside6")
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setWindowIcon(app_icon())
    app.setQuitOnLastWindowClosed(False)
    return app


def copy_data(paths: AppPaths) -> bool:
    """Cópia antes de uma versão nova abrir os dados. Falso se a pessoa preferiu sair."""
    try:
        copy_before(paths, __version__)
    except VersionCopyError as error:
        return dialogs.confirm(
            None,
            APP_NAME,
            f"Antes de abrir seus dados nesta versão ({__version__}), o app faz uma cópia deles, e "
            f"não conseguiu: {error}\n\nNada foi alterado. Você pode abrir sem a cópia ou sair, "
            "resolver e abrir de novo.",
            "Abrir sem a cópia",
            "Sair",
        )
    return True


def open_data(data_dir: Path) -> AppServices | None:
    """Abre os dados. Se só as chaves e tokens não abrem, a pessoa escolhe recomeçar ou sair."""
    try:
        return create_services(data_dir, warm=False)
    except CredentialsUnreadableError:
        paths = AppPaths(data_dir)
        if not dialogs.confirm(
            None,
            APP_NAME,
            "As chaves e os tokens guardados não podem ser lidos neste computador. Nada foi "
            f"apagado.\n\nSe você tem uma cópia de {data_dir} com o arquivo "
            f"{paths.key_file.name} original, saia e devolva esse arquivo.\n\nSe não, comece um "
            f"arquivo novo: o atual ({paths.credentials.name}) fica guardado na mesma pasta, com "
            "outro nome, e você digita as chaves de novo em Configurações.",
            "Começar um arquivo novo",
            "Sair",
        ):
            return None
    kept = start_over_credentials(data_dir)
    logger.info("Arquivo de chaves e tokens recomeçado; o anterior é {}", kept.name)
    return create_services(data_dir, warm=False)


def _remove_previous(loop: asyncio.AbstractEventLoop, root: Path) -> None:
    task = loop.create_task(run_in_daemon(remove_previous, root))
    task.add_done_callback(lambda done: done.cancelled() or done.exception())


def main(argv: list[str] | None = None) -> int:
    multiprocessing.freeze_support()
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["--autoteste"]:
        from featherbox import selftest

        return selftest.run(args[1] if len(args) > 1 else "")

    app = create_qt_app()
    data_dir = default_data_dir()
    guard = SingleInstance(str(data_dir))
    if not guard.acquire():
        return 0
    setup_logging(AppPaths(data_dir).logs)
    sys.excepthook = _log_unhandled
    paths = AppPaths(data_dir)
    if not copy_data(paths):
        return 1
    try:
        services = open_data(data_dir)
        if services is None:
            return 1
        mark_opened(paths, __version__)
    except KeyUnavailableError as error:
        dialogs.error(
            None,
            APP_NAME,
            f"{error}\nNada foi alterado em {data_dir}. Se você tem uma cópia dessa pasta, devolva "
            "o arquivo da chave original. Se não, mova a pasta e restaure um backup.",
        )
        return 1
    except Exception:
        logger.exception("Falha ao abrir os dados")
        dialogs.error(None, APP_NAME, f"Não foi possível abrir os dados em {data_dir}.")
        return 1

    import qasync

    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)
    set_dispatcher(loop.call_soon_threadsafe)
    done = asyncio.Event()
    shell = Shell(app, services, done)
    guard.activated.connect(shell.show_window)
    app.aboutToQuit.connect(done.set)
    logger.info("{} {} iniciado", APP_NAME, __version__)
    try:
        with loop:
            shell.start()
            loop.call_soon(services.warm_up)  # antes de qualquer clique ou tarefa
            from featherbox.services.updater import installed_root  # a janela já apareceu

            root = installed_root()
            if root:
                loop.call_later(REMOVE_PREVIOUS_AFTER, _remove_previous, loop, root)
                if update_source.PUBLIC_KEYS:
                    shell.attach_updates(root)
            loop.run_until_complete(done.wait())
            if not shell.quitting:
                shell.finalize()
    finally:
        set_dispatcher(None)
    return 0
