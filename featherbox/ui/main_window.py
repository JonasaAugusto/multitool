"""Janela principal. Só a casca e a Home existem no início; o resto é criado ao abrir."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from loguru import logger
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QCloseEvent, QKeySequence, QShortcut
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
from featherbox.ui import icons, theme
from featherbox.ui.api import EmptyState, StatusLabel, button, heading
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
        self._current = ""  # chave da tela aberta
        self._history: list[str] = []  # telas por onde passou desde a Home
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
        content = QVBoxLayout()
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(0)
        content.addWidget(self._create_back_bar())
        content.addWidget(self.stack, 1)
        layout.addLayout(content, 1)
        self.shell = shell
        self.login_page = LoginPage(services.login)
        self.login_page.accepted.connect(self._login_accepted)
        self.login_page.cancelled.connect(lambda: self.root.setCurrentWidget(self.shell))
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

    # -- entrada do app -----------------------------------------------------
    @property
    def is_locked(self) -> bool:
        return self.root.currentWidget() is self.login_page

    def apply_login(self) -> None:
        """Decide a primeira tela: escolher, pedir a senha ou ir direto ao app."""
        login = self.app.login
        self.sidebar.set_login_visible(login.enabled)
        locked = login.enabled and not self.app.settings.get_state(_SESSION, False)
        if locked or login.pending:
            self.login_page.start()  # a própria tela mostra a escolha ou a senha
            self.root.setCurrentWidget(self.login_page)
        else:
            self.root.setCurrentWidget(self.shell)

    def start_password_creation(self) -> None:
        """Vindo de Configurações: criar ou trocar a senha, com a atual já conferida."""
        self.login_page.start_creation()
        self.root.setCurrentWidget(self.login_page)

    def login_changed(self) -> None:
        """A senha foi criada ou tirada em Configurações: refaz a barra lateral."""
        self.sidebar.set_login_visible(self.app.login.enabled)

    def _login_accepted(self) -> None:
        self.app.settings.set_state(_SESSION, True)
        self.sidebar.set_login_visible(self.app.login.enabled)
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

    def _create_back_bar(self) -> QWidget:
        """Faixa fixa acima da ferramenta: não rola com ela nem cobre os botões dela."""
        self.back_button = button("Voltar", icon="back")
        self.back_button.setToolTip("Voltar à tela anterior (Alt+seta para a esquerda)")
        self.back_button.clicked.connect(self.go_back)
        self.back_bar = QWidget()
        line = QHBoxLayout(self.back_bar)
        line.setContentsMargins(28, 12, 28, 0)
        line.addStretch(1)
        line.addWidget(self.back_button)
        self.back_bar.hide()
        # Preso à faixa: fora das ferramentas ela some, e o atalho fica sem efeito.
        shortcut = QShortcut(QKeySequence("Alt+Left"), self.back_bar)
        shortcut.activated.connect(self.go_back)
        return self.back_bar

    def go_back(self) -> None:
        """Volta à tela anterior ou, se não houver, à Home."""
        left = self.stack.currentWidget()
        target = self._history.pop() if self._history else "home"
        self._current = ""  # a tela que ficou para trás não entra no histórico
        self.navigate(target)
        self._discard_error(left)

    def _mark_current(self, key: str) -> None:
        if key != self._current:
            self._history = [k for k in self._history if k != key]
            if self._current:
                self._history.append(self._current)
            self._current = key
        if key == "home":
            self._history.clear()
        self.back_bar.setVisible(key.startswith("tool:"))
        self.sidebar.set_current(key)

    def _discard_error(self, area: QWidget) -> None:
        """A página de erro não é guardada: ninguém mais vai vê-la."""
        if area is not self.stack.currentWidget() and area not in self.pages.values():
            self.stack.removeWidget(area)
            area.deleteLater()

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
        self._mark_current(key)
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
            page.password_creation_requested.connect(self.start_password_creation)
            page.login_changed.connect(self.login_changed)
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
        previous = self.stack.currentWidget(), self._current, list(self._history)
        try:
            page = self.open_tool(tool_id)
            area = self.pages.get(f"tool:{tool_id}")
            if area is None or area.widget() is not page:  # veio a página de erro
                raise HandoffError(f"Não foi possível abrir “{name}”.")
            if not hasattr(page, "receive_file"):
                raise HandoffError(f"“{name}” não recebe arquivos.")
            page.receive_file(offer)
        except HandoffError:
            self._restore(previous)
            raise
        except Exception as error:
            # Só o tipo: a mensagem do erro pode trazer o caminho do arquivo.
            logger.error("A ferramenta {} não recebeu o arquivo: {}", tool_id, type(error).__name__)
            self._restore(previous)
            raise HandoffError(f"“{name}” não conseguiu receber o arquivo.") from None

    def _restore(self, previous: tuple[QWidget, str, list[str]]) -> None:
        left = self.stack.currentWidget()
        area, self._current, self._history = previous
        self.stack.setCurrentWidget(area)
        self._discard_error(left)
        self._mark_current(self._current)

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
        self._mark_current(f"tool:{tool_id}")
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
        palette = theme.current()
        self.back_button.setIcon(icons.icon("back", palette.text, disabled=palette.muted))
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
        self.login_page.shutdown()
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
