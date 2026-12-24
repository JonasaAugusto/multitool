"""Tela do gerador de diagrama de projeto."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable, Coroutine, Sequence
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFontDatabase, QPainter, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGraphicsView,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from featherbox_kit.qt import dialogs
from featherbox_kit.qt.ai_panel import AIPanel
from featherbox_kit.qt.widgets import Card, SaveButton, StatusLabel, ToolPage, button, muted, row

from . import arrange, logic, render, scan

_FORMATS = (
    ("md", "Markdown com Mermaid (.md)"),
    ("mmd", "Mermaid (.mmd)"),
    ("svg", "Imagem SVG"),
    ("png", "Imagem PNG"),
)
_TAB_TITLES = ("De uma pasta", "De uma pasta (IA)", "De uma descrição (IA)")
_TABS = {"pasta": 0, "pasta-ia": 1, "texto": 2}
_NAMES_PRIVACY = (
    "Vão à DeepSeek só os nomes marcados na lista, depois da prévia e do seu clique em “Enviar "
    "agora”. O conteúdo dos arquivos, o nome da pasta escolhida e o caminho dela neste computador "
    "não são enviados."
)
_TEXT_PRIVACY = (
    "Vai à DeepSeek só o texto desta caixa, depois da prévia e do seu clique em “Enviar agora”. "
    "Nada das abas de pastas é enviado."
)
SLOW_MS = 5000
_WAITING = "Aguardando a DeepSeek…"


_DIRECTIONS = (
    ("Orientação automática", ""),
    ("De cima para baixo", "TD"),
    ("Da esquerda para a direita", "LR"),
)


def _reason(error: Exception) -> str:
    known = isinstance(error, logic.DiagramError)
    return str(error) if known else "Falha ao ler a pasta."


class _Reading:
    """Leitura de pasta fora da tela: um botão que cancela e um aviso quando demora."""

    def __init__(self, ctx: Any, start: QPushButton, status: StatusLabel) -> None:
        self.ctx, self.start_button, self.status = ctx, start, status
        self.cancel_button = button("Cancelar leitura")
        self.cancel_button.clicked.connect(self._cancel_clicked)
        self.cancel_button.hide()
        self.slow = QTimer(self.cancel_button)
        self.slow.setSingleShot(True)
        self.slow.setInterval(SLOW_MS)
        self.slow.timeout.connect(self._tell_slow)
        self._stop: threading.Event | None = None  # da leitura atual; as outras são ignoradas

    def run(
        self, read: Callable[[Callable[[], bool]], scan.ScanResult], done: Callable[[Any], None]
    ) -> asyncio.Task:
        self.cancel()
        self._stop = stop = threading.Event()
        self.start_button.setEnabled(False)
        self.cancel_button.show()
        self.slow.start()
        self.status.show_message("Lendo os nomes…", "busy")

        def finished(result: scan.ScanResult) -> None:
            if self._stop is stop:
                self.cancel()
                done(result)

        def failed(error: Exception) -> None:
            if self._stop is stop:
                self.cancel()
                self.status.show_message(_reason(error), "error")

        return self.ctx.run_async(asyncio.to_thread(read, stop.is_set), finished, failed)

    def cancel(self) -> None:
        """Volta ao normal na hora, mesmo que o disco ainda não tenha respondido."""
        if self._stop is None:
            return
        self._stop.set()
        self._stop = None
        self.slow.stop()
        self.cancel_button.hide()
        self.start_button.setEnabled(True)
        self.status.clear()

    def _cancel_clicked(self) -> None:
        self.cancel()
        self.status.show_message("Leitura cancelada.")

    def _tell_slow(self) -> None:
        self.status.show_message(
            "A leitura está demorando. Pasta muito grande, de rede ou na nuvem leva mais tempo; "
            "você pode esperar ou cancelar.",
            "busy",
        )


class _View(QGraphicsView):
    """Arraste para mover; Ctrl + roda do mouse para ampliar."""

    def wheelEvent(self, event: Any) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
            self.scale(factor, factor)
            event.accept()
        else:
            super().wheelEvent(event)


class DiagramPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.task: asyncio.Task | None = None
        self.graph: logic.Graph | None = None
        self.folder: Path | None = None
        self.names: scan.ScanResult | None = None  # o que foi lido na aba com IA
        self.notes = ""

        # QTabWidget ignora a altura dos textos com quebra de linha e corta a prévia do envio.
        self.status = StatusLabel()
        self.tabs = QTabBar()
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        self.body.addWidget(self.tabs)
        self.pages = [self._build_folder(), self._build_names(), self._build_text()]
        for title, tab in zip(_TAB_TITLES, self.pages, strict=True):
            self.tabs.addTab(title)
            self.body.addWidget(tab)
        self.tabs.currentChanged.connect(self._show_tab)
        self._show_tab(0)
        self.body.addWidget(self.status)

        result = Card("Diagrama")
        self.notice = StatusLabel()
        result.body.addWidget(self.notice)
        self.view = _View()
        self.view.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.view.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.view.setMinimumHeight(380)
        result.body.addWidget(self.view)
        self.fit = button("Ajustar à janela")
        self.fit.clicked.connect(self.fit_view)
        self.real = button("Tamanho real")
        self.real.clicked.connect(self.view.resetTransform)
        result.body.addLayout(row(self.fit, self.real, muted("Ctrl + roda do mouse amplia.")))
        self.report = QPlainTextEdit()
        self.report.setReadOnly(True)
        self.report.setTabChangesFocus(True)
        self.report.setAccessibleName("Conferência do diagrama")
        self.report.setMinimumHeight(160)
        result.body.addWidget(self.report)
        self.code = QPlainTextEdit()
        self.code.setReadOnly(True)
        self.code.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.code.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.code.setPlaceholderText("O código Mermaid aparece aqui.")
        self.code.setMinimumHeight(160)
        result.body.addWidget(self.code)
        self.copy = button("Copiar Mermaid")
        self.copy.clicked.connect(self.copy_code)
        self.format = QComboBox()
        for value, label in _FORMATS:
            self.format.addItem(label, value)
        self.export_button = button("Gerar arquivo")
        self.export_button.clicked.connect(self.export)
        self.save = SaveButton(ctx)
        self.save.saved.connect(lambda path: self.status.show_message(f"Salvo em {path}", "ok"))
        result.body.addLayout(row(self.copy, self.format, self.export_button, self.save))
        self.body.addWidget(result)
        self.body.addStretch(1)
        self._show(None)

    def apply_params(self, params: dict[str, Any]) -> None:
        mode = params.get("modo")
        if isinstance(mode, str) and mode in _TABS:
            self.tabs.setCurrentIndex(_TABS[mode])
        if isinstance(params.get("descricao"), str):
            # Só preenche: o envio continua dependendo do clique.
            self.description.setPlainText(params["descricao"])
            self.tabs.setCurrentIndex(_TABS["texto"])

    def _show_tab(self, index: int) -> None:
        for position, tab in enumerate(self.pages):
            tab.setVisible(position == index)

    def shutdown(self) -> None:
        for panel in (self.names_ai, self.text_ai):
            panel.shutdown()
        for reading in (self.folder_reading, self.names_reading):
            reading.cancel()

    # -- pasta --------------------------------------------------------------
    def _build_folder(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        choose = button("Escolher pasta…", icon="folder")
        choose.clicked.connect(self.choose_folder)
        self.folder_label = muted("Nenhuma pasta escolhida.")
        layout.addLayout(row(choose))
        layout.addWidget(self.folder_label)
        form = QFormLayout()
        self.depth = QSpinBox()
        self.depth.setRange(1, 10)
        self.depth.setValue(3)
        self.limit = QSpinBox()
        self.limit.setRange(10, 500)
        self.limit.setValue(120)
        self.folder_direction = QComboBox()
        self.folder_direction.addItem("Da esquerda para a direita", "LR")
        self.folder_direction.addItem("De cima para baixo", "TD")
        self.extra = QLineEdit()
        self.extra.setPlaceholderText("Ex.: docs/, *.png, testes")
        form.addRow("Profundidade", self.depth)
        form.addRow("Máximo de itens", self.limit)
        form.addRow("Orientação", self.folder_direction)
        form.addRow("Ignorar também", self.extra)
        layout.addLayout(form)
        self.include_files = QCheckBox("Incluir arquivos")
        self.include_files.setChecked(True)
        self.use_gitignore = QCheckBox("Respeitar .gitignore")
        self.use_gitignore.setChecked(True)
        layout.addLayout(row(self.include_files, self.use_gitignore))
        self.scan_button = button("Gerar diagrama", "primary")
        self.scan_button.clicked.connect(self.generate_from_folder)
        self.folder_reading = _Reading(self.ctx, self.scan_button, self.status)
        layout.addLayout(row(self.scan_button, self.folder_reading.cancel_button))
        layout.addWidget(
            muted(
                "Processado só neste computador. Apenas nomes são lidos (e o conteúdo dos "
                ".gitignore); arquivos .env e de chaves ficam fora do diagrama. Pastas como .git, "
                "node_modules, .venv e build são sempre ignoradas."
            )
        )
        return tab

    def choose_folder(self) -> None:
        chosen = dialogs.ask_directory(self)
        if chosen:
            self.set_folder(Path(chosen))

    def set_folder(self, folder: Path) -> None:
        self.folder = folder
        for label in (self.folder_label, self.names_folder):
            label.setText(str(folder))
        self._forget_names()
        self.status.clear()

    def generate_from_folder(self) -> None:
        if self.folder is None:
            self.status.show_message("Escolha uma pasta primeiro.", "error")
            return
        folder = self.folder
        options = {
            "max_depth": self.depth.value(),
            "max_nodes": self.limit.value(),
            "include_files": self.include_files.isChecked(),
            "use_gitignore": self.use_gitignore.isChecked(),
            "extra": self.extra.text(),
            "direction": self.folder_direction.currentData(),
        }
        self.task = self.folder_reading.run(
            lambda stop: scan.scan(folder, stop=stop, **options), self._scanned
        )

    def _scanned(self, result: scan.ScanResult) -> None:
        self._show(result.graph)
        text = f"{result.folders} pasta(s) e {result.files} arquivo(s)."
        warnings = list(result.warnings)
        if result.truncated:
            warnings.append("Limite de itens atingido: o diagrama está incompleto.")
        if warnings:
            self.status.show_message("\n".join((text, *warnings)), "warn")
        else:
            self.status.show_message(text, "ok")

    # -- pasta com IA --------------------------------------------------------
    def _build_names(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        choose = button("Escolher pasta…", icon="folder")
        choose.clicked.connect(self.choose_folder)
        self.names_folder = muted("Nenhuma pasta escolhida.")
        layout.addLayout(row(choose))
        layout.addWidget(self.names_folder)
        form = QFormLayout()
        self.names_depth = QSpinBox()
        self.names_depth.setRange(1, 10)
        self.names_depth.setValue(3)
        self.names_extra = QLineEdit()
        self.names_extra.setPlaceholderText("Ex.: clientes/, *.pdf")
        self.names_direction = QComboBox()
        for label, value in _DIRECTIONS:
            self.names_direction.addItem(label, value)
        form.addRow("Profundidade", self.names_depth)
        form.addRow("Ignorar também", self.names_extra)
        form.addRow("Orientação", self.names_direction)
        layout.addLayout(form)
        self.names_files = QCheckBox("Incluir arquivos")
        self.names_files.setChecked(True)
        self.read_button = button("Ler nomes")
        self.read_button.clicked.connect(self.read_names)
        self.names_status = StatusLabel()
        self.names_reading = _Reading(self.ctx, self.read_button, self.names_status)
        layout.addLayout(row(self.names_files, self.read_button, self.names_reading.cancel_button))
        layout.addWidget(self.names_status)
        self.names_list = QListWidget()
        self.names_list.setAccessibleName("Nomes que podem ser enviados")
        self.names_list.setMinimumHeight(200)
        self.names_list.itemChanged.connect(self._name_toggled)
        self.all_names = button("Marcar todos")
        self.all_names.clicked.connect(lambda: self._mark_all(True))
        self.no_names = button("Desmarcar todos")
        self.no_names.clicked.connect(lambda: self._mark_all(False))
        layout.addWidget(self.names_list)
        layout.addLayout(row(self.all_names, self.no_names))
        self.names_ai = AIPanel(self.ctx, _NAMES_PRIVACY, "Gerar com DeepSeek", maskable=True)
        self.names_ai.run_button.clicked.connect(self.generate_from_names)
        layout.addWidget(self.names_ai)
        # A lista e a prévia nunca podem ser de outras opções.
        self.names_depth.valueChanged.connect(self._forget_names)
        self.names_extra.textChanged.connect(self._forget_names)
        self.names_files.toggled.connect(self._forget_names)
        self.names_direction.currentIndexChanged.connect(self.names_ai.withdraw)
        self._forget_names()
        return tab

    def _forget_names(self) -> None:
        self.names = None
        self.names_reading.cancel()  # uma leitura em andamento era das opções antigas
        self.names_ai.withdraw()
        self.names_list.clear()
        self.names_status.clear()
        for widget in (self.names_list, self.all_names, self.no_names):
            widget.hide()

    def read_names(self) -> None:
        """Só lê e mostra a lista; nada é enviado."""
        if self.folder is None:
            self.names_status.show_message("Escolha uma pasta primeiro.", "error")
            return
        self._forget_names()
        folder = self.folder
        options = {
            "depth": self.names_depth.value(),
            "files": self.names_files.isChecked(),
            "extra": self.names_extra.text(),
        }

        self.task = self.names_reading.run(
            lambda stop: arrange.read(folder, stop=stop, **options), self._list_names
        )

    def _list_names(self, result: scan.ScanResult) -> None:
        listing = arrange.listing(result)
        if not listing.names:
            self.names_status.show_message("Nenhum nome para enviar nesta pasta.", "warn")
            return
        self.names = result
        self.names_list.blockSignals(True)
        for name in listing.names:
            item = QListWidgetItem(name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            self.names_list.addItem(item)
        self.names_list.blockSignals(False)
        for widget in (self.names_list, self.all_names, self.no_names):
            widget.show()
        text = (
            f"{logic.amount(len(listing.names), 'nome lido', 'nomes lidos')}; nada foi enviado. "
            "Desmarque o que não deve sair; desmarcar uma pasta tira o que há dentro."
        )
        self.names_status.show_message(
            "\n".join((text, *listing.warnings)), "warn" if listing.warnings else ""
        )

    def _items(self) -> list[QListWidgetItem]:
        return [self.names_list.item(index) for index in range(self.names_list.count())]

    def _name_toggled(self, changed: QListWidgetItem) -> None:
        self.names_ai.withdraw()
        folder = changed.text()
        if not folder.endswith("/"):
            return
        self.names_list.blockSignals(True)
        checked = changed.checkState() == Qt.CheckState.Checked
        for item in self._items():
            if item is not changed and item.text().startswith(folder):
                self._mark(item, checked, enabled=checked)
        self.names_list.blockSignals(False)
        self.names_list.viewport().update()

    def _mark(self, item: QListWidgetItem, checked: bool, *, enabled: bool) -> None:
        item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        flag = Qt.ItemFlag.ItemIsEnabled
        item.setFlags(item.flags() | flag if enabled else item.flags() & ~flag)

    def _mark_all(self, checked: bool) -> None:
        self.names_ai.withdraw()
        self.names_list.blockSignals(True)
        for item in self._items():
            inside = "/" in item.text().rstrip("/")
            self._mark(item, checked, enabled=checked or not inside)
        self.names_list.blockSignals(False)
        self.names_list.viewport().update()

    def generate_from_names(self) -> None:
        """Mostra o pedido; quem envia é o botão da prévia."""
        if self.names is None:
            self.names_ai.status.show_message("Escolha uma pasta e leia os nomes antes.", "error")
            return
        excluded = [i.text() for i in self._items() if i.checkState() != Qt.CheckState.Checked]
        try:
            request = arrange.prepare(
                arrange.listing(self.names, excluded), personal=self.names_ai.mask_personal
            )
        except logic.DiagramError as error:
            self.names_ai.status.show_message(str(error), "error")
            return
        direction = self.names_direction.currentData()
        self._propose(
            self.names_ai,
            request,
            lambda: arrange.arrange(self.ctx.ai, self.ctx.ai_model, request, direction),
            self._arranged,
        )

    def _arranged(self, result: arrange.Arranged) -> None:
        self.names_ai.show_usage(result.usage, result.model)
        self._show(result.graph, result.warnings, arrange.report(result))
        self._tell(result.graph, result.warnings)

    # -- descrição ----------------------------------------------------------
    def _build_text(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        self.description = QPlainTextEdit()
        self.description.setPlaceholderText(
            "Ex.: um app web em React chama uma API em FastAPI, que grava no PostgreSQL e "
            "publica tarefas numa fila consumida por um worker."
        )
        self.description.setTabChangesFocus(True)
        self.description.setFixedHeight(130)
        layout.addWidget(self.description)
        self.text_direction = QComboBox()
        for label, value in _DIRECTIONS:
            self.text_direction.addItem(label, value)
        layout.addLayout(row(self.text_direction))
        self.text_ai = AIPanel(self.ctx, _TEXT_PRIVACY, "Gerar com DeepSeek", maskable=True)
        self.text_ai.run_button.clicked.connect(self.generate_from_text)
        self.description.textChanged.connect(self.text_ai.withdraw)
        self.text_direction.currentIndexChanged.connect(self.text_ai.withdraw)
        layout.addWidget(self.text_ai)
        return tab

    def generate_from_text(self) -> None:
        """Mostra o pedido; quem envia é o botão da prévia."""
        try:
            request = logic.prepare(
                self.description.toPlainText(), personal=self.text_ai.mask_personal
            )
        except logic.DiagramError as error:
            self.text_ai.status.show_message(str(error), "error")
            return
        direction = self.text_direction.currentData()
        self._propose(
            self.text_ai,
            request,
            lambda: logic.describe(self.ctx.ai, self.ctx.ai_model, request, direction),
            self._answered,
        )

    def _answered(self, answer: logic.Answer) -> None:
        self.text_ai.show_usage(answer.usage, answer.model)
        self._show(answer.graph, answer.warnings)
        self._tell(answer.graph, answer.warnings)

    # -- IA -----------------------------------------------------------------
    def _propose(
        self,
        panel: AIPanel,
        request: logic.Request,
        factory: Callable[[], Coroutine[Any, Any, Any]],
        done: Callable[[Any], None],
    ) -> None:
        other = self.text_ai if panel is self.names_ai else self.names_ai
        if not other.cancel_button.isHidden():  # duas respostas pagas disputariam o desenho
            panel.status.show_message("Espere o pedido da outra aba terminar.", "warn")
            return
        other.withdraw()
        self.status.clear()
        panel.propose(
            request.sending(),
            factory,
            done,
            lambda error: None,  # o painel já mostra o motivo
            model=self.ctx.ai_model,
            waiting=_WAITING,
        )

    def _tell(self, graph: logic.Graph, warnings: Sequence[str]) -> None:
        text = f"{logic.amount(len(graph.nodes), 'componente', 'componentes')}."
        if warnings:
            self.status.show_message(f"{text} Leia os avisos junto do diagrama.", "warn")
        else:
            self.status.show_message(f"{text} Revise: a IA pode errar.", "ok")

    # -- resultado ----------------------------------------------------------
    def _show(
        self, graph: logic.Graph | None, warnings: Sequence[str] = (), details: str = ""
    ) -> None:
        self.graph = graph
        self.notes = logic.notes_text(warnings, details)
        self.notice.show_message("\n".join(warnings), "warn")
        self.report.setPlainText(details)
        self.report.setVisible(bool(details))
        self.save.set_artifact(None)
        for widget in (self.copy, self.export_button, self.fit, self.real):
            widget.setEnabled(graph is not None)
        if graph is None:
            self.code.clear()
            return
        self.code.setPlainText(logic.to_mermaid(graph))
        palette = self.palette()
        scene = render.build_scene(
            graph,
            palette.color(QPalette.ColorRole.Text),
            palette.color(QPalette.ColorRole.Base),
            palette.color(QPalette.ColorRole.Highlight),
        )
        scene.setParent(self.view)
        previous = self.view.scene()
        self.view.setScene(scene)
        if previous is not None:
            previous.deleteLater()
        self.view.resetTransform()
        self.view.centerOn(scene.sceneRect().topLeft())

    def fit_view(self) -> None:
        if self.view.scene() is not None:
            self.view.fitInView(self.view.scene().sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def copy_code(self) -> None:
        if self.graph:
            QApplication.clipboard().setText(self.code.toPlainText())
            self.status.show_message("Código Mermaid copiado.", "ok")

    def export(self) -> None:
        if self.graph is None:
            return
        fmt = self.format.currentData()
        if fmt == "md":
            data = logic.to_markdown(self.graph, notes=self.notes).encode("utf-8")
        elif fmt == "mmd":
            data = logic.to_mermaid(self.graph).encode("utf-8")
        elif fmt == "svg":
            data = render.to_svg(self.graph)
        else:
            data = render.to_png(self.graph)
        name = f"diagrama-{time.strftime('%Y%m%d-%H%M%S')}.{fmt}"
        self.save.set_artifact(self.ctx.files.create(name, data))
        text = "Arquivo gerado (ainda não salvo)."
        if self.notes and fmt != "md":
            text += " Os avisos da conferência só vão no Markdown."
        self.status.show_message(text)


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    from .cli import deepseek_client

    context = StandaloneContext("project_diagram", ai=deepseek_client())
    raise SystemExit(run_page(DiagramPage, context, title="Diagrama de projeto"))
