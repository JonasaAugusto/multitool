"""Home: visão geral das ferramentas e busca inteligente."""

from __future__ import annotations

import asyncio

import shiboken6
from loguru import logger
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from featherbox.core.context import AppServices
from featherbox.core.manifest import ToolManifest
from featherbox.core.smart_search import SNIPPETS_TOOL, Analysis, SnippetHit
from featherbox.core.threads import run_in_daemon
from featherbox.ui import icons, theme
from featherbox.ui.api import EmptyState, StatusLabel, button, heading, muted, subtitle
from featherbox.ui.search_panel import ModelBar, SearchPanel

CARD_WIDTH = 290
SEMANTIC_DELAY_MS = 350
MIN_SEMANTIC_CHARS = 3
MAX_QUERY = 2000


class ToolCard(QPushButton):
    def __init__(self, manifest: ToolManifest, title: str = "", text: str = "") -> None:
        super().__init__()
        self.manifest = manifest
        title = title or manifest.name
        text = text or manifest.description
        self.setObjectName("toolCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(title)
        self.setAccessibleDescription(text)
        self.setFixedHeight(104)
        self.setMinimumWidth(220)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(12)
        picture = QLabel()
        picture.setPixmap(icons.pixmap(manifest.icon, theme.current().accent, 30, manifest.path))
        layout.addWidget(picture, 0, Qt.AlignmentFlag.AlignTop)
        texts = QVBoxLayout()
        texts.setSpacing(4)
        name = subtitle(title)
        description = muted(text)
        texts.addWidget(name)
        texts.addWidget(description, 1)
        description.setAlignment(Qt.AlignmentFlag.AlignTop)
        layout.addLayout(texts, 1)
        for child in (picture, name, description):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setToolTip(text)


class HomePage(QWidget):
    open_tool = Signal(str)
    open_configured = Signal(str, object)  # (id, parâmetros ou None)

    def __init__(self, services: AppServices, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.app = services
        self.registry = services.registry
        self.smart = services.search
        self.setObjectName("page")
        self.cards: list[ToolCard] = []
        self.snippet_cards: list[ToolCard] = []
        self.analysis: Analysis | None = None
        self._columns = 0
        self._sequence = 0
        self._query = ""
        self._submitting = False  # Enter aguardando a busca local terminar
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(10)
        layout.addWidget(heading("Início"))
        line = QHBoxLayout()
        line.setSpacing(8)
        self.search = QLineEdit()
        self.search.setPlaceholderText(
            "O que você quer fazer? (ex.: transcrever áudio, mp4 pra mp3, qr)"
        )
        self.search.setMaxLength(MAX_QUERY)
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("Buscar ferramenta")
        self.search.textChanged.connect(lambda _: self._query_changed())
        self.search.returnPressed.connect(self.submit)
        self.search_button = button("Buscar", "primary")
        self.search_button.clicked.connect(self.submit)
        line.addWidget(self.search, 1)
        line.addWidget(self.search_button)
        layout.addLayout(line)
        self.hint = muted(
            "Digitar só filtra, no seu computador. Enter ou Buscar abre direto quando a busca "
            "local tem certeza; se não tiver, ou se a frase pedir configuração, a frase é enviada "
            "à DeepSeek (nunca os seus snippets ou arquivos)."
        )
        layout.addWidget(self.hint)
        self.panel = SearchPanel(services)
        self.panel.open_requested.connect(self.open_configured)
        layout.addWidget(self.panel)
        self.model_bar = ModelBar(services)
        self.model_bar.changed.connect(self.refresh)
        layout.addWidget(self.model_bar)
        if self.registry.errors:
            warning = StatusLabel()
            warning.show_message(
                f"Ferramentas ignoradas por erro no manifesto: {', '.join(self.registry.errors)}",
                "warn",
            )
            layout.addWidget(warning)
        self.content = QVBoxLayout()
        layout.addLayout(self.content)
        layout.addStretch(1)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(SEMANTIC_DELAY_MS)
        self._debounce.timeout.connect(self.run_semantic)
        self.rebuild()

    def visible_ids(self) -> list[str]:
        return [card.manifest.id for card in self.cards]

    def on_show(self) -> None:
        self.model_bar.refresh()
        if self.search.text().strip():  # snippets podem ter mudado
            self.refresh()

    def shutdown(self) -> None:
        self._sequence += 1
        self._debounce.stop()
        self.panel.cancel()

    def hideEvent(self, event) -> None:
        if not event.spontaneous():
            self._sequence += 1  # um resultado atrasado não abre nada
            self._debounce.stop()
            if self._submitting:
                self._submitting = False
                self.panel.status.clear()
        super().hideEvent(event)

    # -- busca --------------------------------------------------------------
    def _query_changed(self) -> None:
        query = self.search.text().strip()
        if query == self._query:
            return
        self._query = query
        self._sequence += 1
        self._submitting = False
        self.panel.set_query(query)
        self.refresh()

    def refresh(self) -> None:
        """Resultado textual na hora; o do modelo chega em seguida."""
        query = self.search.text().strip()
        self.analysis = self.smart.analyze(query) if query else None
        self.model_bar.setVisible(not query or self.smart.downloading)
        self.rebuild()
        if len(query) >= MIN_SEMANTIC_CHARS and self.smart.semantic_ready:
            self._debounce.start()
        else:
            self._debounce.stop()

    def run_semantic(self, then=None) -> asyncio.Task | None:
        query = self.search.text().strip()
        if not query:
            return None
        sequence = self._sequence

        def done(result: Analysis) -> None:
            if not shiboken6.isValid(self) or sequence != self._sequence:
                return
            self.analysis = result
            self.rebuild()
            if then:
                self._submitting = False
                self.panel.status.clear()
                then(result)
            if result.warning and not self.panel.busy:
                self.panel.status.show_message(result.warning, "warn")

        def failed(error: Exception) -> None:
            logger.warning("Busca local falhou: {}", type(error).__name__)
            if shiboken6.isValid(self) and sequence == self._sequence and then:
                self._submitting = False
                self.panel.status.clear()
                then(self.smart.analyze(query))

        return self.app.run_async(run_in_daemon(self.smart.analyze, query, True), done, failed)

    def submit(self) -> asyncio.Task | None:
        query = self.search.text().strip()
        if not query or self.panel.busy:
            return None
        self._debounce.stop()
        if self.smart.semantic_ready:
            self._sequence += 1
            self._submitting = True
            self.panel.status.show_message("Buscando no seu computador…", "busy")
            return self.run_semantic(then=self.panel.decide)
        self.panel.decide(self.smart.analyze(query))
        return None

    # -- grade --------------------------------------------------------------
    def _column_count(self) -> int:
        return max(1, min(4, (self.width() - 56) // CARD_WIDTH))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._column_count() != self._columns:
            self.rebuild()

    def rebuild(self) -> None:
        self._columns = self._column_count()
        while self.content.count():
            widget = self.content.takeAt(0).widget()
            if widget:
                widget.hide()
                widget.deleteLater()
        self.cards = []
        self.snippet_cards = []
        analysis = self.analysis
        if analysis is None:
            for title, manifests in self.registry.by_category():
                self.cards += self._section(title, [self._tool_card(m) for m in manifests])
            self.panel.set_nothing_local(False)
            return
        tools = [self.registry.get(i) for i in analysis.tools]
        if tools:
            self.cards = self._section("Resultados", [self._tool_card(m) for m in tools])
        if analysis.snippets:
            self.snippet_cards = self._section(
                "Snippets (abrir não executa nada)",
                [self._snippet_card(hit) for hit in analysis.snippets],
            )
        nothing = not tools and not analysis.snippets
        self.panel.set_nothing_local(nothing)
        if nothing:
            self.content.addWidget(
                EmptyState(
                    "search",
                    "Nenhuma ferramenta encontrada",
                    "Pressione Enter para a busca inteligente ou use Planejar ferramenta.",
                )
            )

    def _tool_card(self, manifest: ToolManifest) -> ToolCard:
        card = ToolCard(manifest)
        card.clicked.connect(lambda _=False, i=manifest.id: self.open_tool.emit(i))
        return card

    def _snippet_card(self, hit: SnippetHit) -> ToolCard:
        manifest = self.registry.get(SNIPPETS_TOOL)
        card = ToolCard(manifest, hit.title, hit.detail or "Snippet salvo")
        card.clicked.connect(
            lambda _=False, t=hit.title: self.open_configured.emit(SNIPPETS_TOOL, {"busca": t})
        )
        return card

    def _section(self, title: str, cards: list[ToolCard]) -> list[ToolCard]:
        section = QWidget()
        grid = QGridLayout(section)
        grid.setContentsMargins(0, 8, 0, 0)
        grid.setSpacing(10)
        grid.addWidget(subtitle(title), 0, 0, 1, self._columns)
        for index, card in enumerate(cards):
            grid.addWidget(card, 1 + index // self._columns, index % self._columns)
        for column in range(self._columns):
            grid.setColumnStretch(column, 1)
        self.content.addWidget(section)
        return cards
