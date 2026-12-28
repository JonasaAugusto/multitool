"""Janela principal. Só a casca e a Home existem no início; o resto é criado ao abrir."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from loguru import logger
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QMainWindow,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from featherbox import APP_NAME
from featherbox.core.context import AppServices, ToolContext
from featherbox.services.backup import AutoBackup
from featherbox.ui.api import EmptyState, StatusLabel, heading
from featherbox.ui.branding import app_icon
from featherbox.ui.home import HomePage
from featherbox.ui.login import LoginPage
from featherbox.ui.sidebar import Sidebar
from featherbox_kit.handoff import FileOffer, HandoffError

if TYPE_CHECKING:
    from featherbox.ui.update_view import UpdateCenter

_SESSION = "session_active"


def _scroll_area() -> QScrollArea:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    return area


class MainWindow(QMainWindow):
    close_requested = Signal()

    def __init__(self, services: AppServices, auto: AutoBackup) -> None:
        super().__init__()
        self.app = services
        self.auto = auto
        self.allow_close = False
        self.updates: UpdateCenter | None = None  # só no app instalado
        self.pages: dict[str, QWidget] = {}  # chave -> área rolável
        self._contexts: dict[str, ToolContext] = {}  # chave -> contexto da tela de ferramenta
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(app_icon())
        self.resize(1080, 720)
        self.setMinimumSize(760, 520)

        self.root = QStackedWidget()
        self.setCentralWidget(self.root)
        shell = QWidget()
        shell.setObjectName("page")
        layout = QHBoxLayout(shell)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.sidebar = Sidebar(services.registry)
        self.sidebar.navigate.connect(self.navigate)
        self.sidebar.logout.connect(self.logout)
        self.sidebar.set_expanded(services.settings.values.sidebar_expanded)
        self.stack = QStackedWidget()
        layout.addWidget(self.sidebar)
        layout.addWidget(self.stack, 1)
        self.shell = shell
        self.login_page = LoginPage()
        self.login_page.accepted.connect(self._login_accepted)
        self.root.addWidget(shell)
        self.root.addWidget(self.login_page)

        self._unsubscribe = [
            services.trash.changed.subscribe(self.refresh_trash_count),
            services.hub.signals_changed.subscribe(
                lambda: self.sidebar.set_signals(services.hub.signals)
            ),
            services.set_file_delivery(self._deliver_file),
        ]
        self.refresh_trash_count()
        self.open_home()
        self.apply_login()

    # -- login simbólico ----------------------------------------------------
    @property
    def is_locked(self) -> bool:
        return self.root.currentWidget() is self.login_page

    def apply_login(self) -> None:
        enabled = self.app.settings.values.login_enabled
        self.sidebar.set_login_visible(enabled)
        locked = enabled and not self.app.settings.get_state(_SESSION, False)
        self.root.setCurrentWidget(self.login_page if locked else self.shell)

    def _login_accepted(self) -> None:
        self.app.settings.set_state(_SESSION, True)
        self.root.setCurrentWidget(self.shell)

    def logout(self) -> None:
        self.app.settings.set_state(_SESSION, None)
        self.apply_login()

    # -- navegação ----------------------------------------------------------
    def navigate(self, key: str) -> None:
        if key.startswith("tool:"):
            self.open_tool(key[5:])
        else:
            {"home": self.open_home, "trash": self.open_trash, "settings": self.open_settings}[
                key
            ]()

    def _show(self, key: str, factory) -> QWidget:
        if key not in self.pages:
            page = factory()  # pode falhar: nada entra na janela antes de a tela existir
            # A área entra na janela vazia e só depois recebe a tela. Na ordem contrária, a tela
            # inteira trocava de pai duas vezes, e o Qt refaz o estilo de cada peça a cada troca.
            area = _scroll_area()
            self.stack.addWidget(area)
            area.setWidget(page)
            self.pages[key] = area
        area = self.pages[key]
        self.stack.setCurrentWidget(area)
        self.sidebar.set_current(key)
        page = area.widget()
        if hasattr(page, "on_show"):
            page.on_show()
        return page

    def open_home(self) -> HomePage:
        def create() -> HomePage:
            page = HomePage(self.app)
            page.open_tool.connect(self.open_tool)
            page.open_configured.connect(self.open_tool)
            return page

        return self._show("home", create)

    def open_trash(self) -> QWidget:
        def create() -> QWidget:
            from featherbox.ui.trash_page import TrashPage

            return TrashPage(self.app)

        return self._show("trash", create)

    def open_settings(self) -> QWidget:
        def create() -> QWidget:
            from featherbox.ui.settings_page import SettingsPage

            page = SettingsPage(self.app, self.auto, self.updates)
            page.restored.connect(self.reload_pages, Qt.ConnectionType.QueuedConnection)
            return page

        return self._show("settings", create)

    def open_tool(self, tool_id: str, params: dict[str, Any] | None = None) -> QWidget:
        """Importa e cria a ferramenta apenas na primeira abertura."""
        key = f"tool:{tool_id}"
        try:
            page = self._show(key, lambda: self._create_tool(tool_id))
        except Exception as error:
            # A página de erro não é guardada: uma nova tentativa recarrega.
            logger.exception("Falha ao abrir a ferramenta {}", tool_id)
            return self._show_error(tool_id, error)
        if params and hasattr(page, "apply_params"):
            try:
                page.apply_params(params)
            except Exception:
                # A ferramenta já está aberta; só a pré-configuração falhou.
                logger.exception("Falha ao pré-configurar a ferramenta {}", tool_id)
        return page

    def _deliver_file(self, tool_id: str, offer: FileOffer) -> None:
        """Abre a ferramenta e entrega o arquivo. Se não der certo, volta à tela anterior."""
        name = self.app.registry.get(tool_id).name
        previous = self.stack.currentWidget()
        try:
            page = self.open_tool(tool_id)
            area = self.pages.get(f"tool:{tool_id}")
            if area is None or area.widget() is not page:  # veio a página de erro
                raise HandoffError(f"Não foi possível abrir “{name}”.")
            if not hasattr(page, "receive_file"):
                raise HandoffError(f"“{name}” não recebe arquivos.")
            page.receive_file(offer)
        except HandoffError:
            self._go_back(previous)
            raise
        except Exception as error:
            # Só o tipo: a mensagem do erro pode trazer o caminho do arquivo.
            logger.error("A ferramenta {} não recebeu o arquivo: {}", tool_id, type(error).__name__)
            self._go_back(previous)
            raise HandoffError(f"“{name}” não conseguiu receber o arquivo.") from None

    def _go_back(self, previous: QWidget) -> None:
        current = self.stack.currentWidget()
        self.stack.setCurrentWidget(previous)
        if current is not previous and current not in self.pages.values():
            self.stack.removeWidget(current)  # página de erro, que ninguém mais vai ver
            current.deleteLater()
        for key, area in self.pages.items():
            if area is previous:
                self.sidebar.set_current(key)

    def _create_tool(self, tool_id: str) -> QWidget:
        page_class = self.app.registry.page_class(tool_id)
        context = self.app.page_context(tool_id)
        try:
            page = page_class(context)
        except Exception:
            context.release()
            raise
        self._contexts[f"tool:{tool_id}"] = context
        return page

    def _show_error(self, tool_id: str, error: Exception) -> QWidget:
        page = QWidget()
        page.setObjectName("page")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.addWidget(heading(self.app.registry.get(tool_id).name))
        message = StatusLabel()
        if isinstance(error, ImportError):
            text = (
                f"Falta uma dependência: {error.name or error}. Instale com "
                f"featherbox/tools/{tool_id}/requirements.txt."
            )
        else:
            text = "A ferramenta não pôde ser aberta. Veja o log para detalhes."
        message.show_message(text, "error")
        layout.addWidget(message)
        layout.addWidget(EmptyState("tool", "Ferramenta indisponível"), 1)
        area = _scroll_area()
        self.stack.addWidget(area)
        area.setWidget(page)
        self.stack.setCurrentWidget(area)
        self.sidebar.set_current(f"tool:{tool_id}")
        return page

    def _drop(self, key: str) -> None:
        area = self.pages.pop(key, None)
        if area is not None:
            self.stack.removeWidget(area)
            area.deleteLater()

    def rebuild_views(self) -> None:
        """Depois de trocar o tema: telas da casca são recriadas com os ícones novos."""
        current = next(
            (k for k, a in self.pages.items() if a is self.stack.currentWidget()), "home"
        )
        self.sidebar.refresh_icons()
        if "home" in self.pages:
            self.pages["home"].widget().shutdown()
        for key in ("home", "trash"):
            self._drop(key)
        if current in ("home", "trash"):
            self.navigate(current)

    def reload_pages(self) -> None:
        """Depois de restaurar um backup: nenhuma tela pode mostrar dados antigos."""
        self.app.search.release()
        for key in [k for k in self.pages if k != "settings"]:
            self._shutdown_page(key)
            context = self._contexts.pop(key, None)
            if context is not None:
                context.release()
            self._drop(key)
        self.sidebar.set_expanded(self.app.settings.values.sidebar_expanded)

    # -- estado -------------------------------------------------------------
    def refresh_trash_count(self) -> None:
        self.sidebar.set_trash_count(self.app.trash.count_pending())

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.allow_close:
            event.accept()
            return
        event.ignore()
        self.close_requested.emit()

    def shutdown(self) -> None:
        for unsubscribe in self._unsubscribe:
            unsubscribe()
        for key in self.pages:
            self._shutdown_page(key)

    def _shutdown_page(self, key: str) -> None:
        page = self.pages[key].widget()
        if hasattr(page, "shutdown"):
            try:
                page.shutdown()
            except Exception:
                logger.exception("Falha ao encerrar uma tela")
