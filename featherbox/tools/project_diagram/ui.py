"""Tela do gerador de diagrama de projeto."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase, QPainter, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGraphicsView,
    QLineEdit,
    QPlainTextEdit,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from featherbox_kit.ai import AIError
from featherbox_kit.qt import dialogs
from featherbox_kit.qt.widgets import Card, SaveButton, StatusLabel, ToolPage, button, muted, row

from . import logic, render, scan

_FORMATS = (
    ("md", "Markdown com Mermaid (.md)"),
    ("mmd", "Mermaid (.mmd)"),
    ("svg", "Imagem SVG"),
    ("png", "Imagem PNG"),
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

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_folder(), "De uma pasta")
        self.tabs.addTab(self._build_text(), "De uma descrição (IA)")
        self.body.addWidget(self.tabs)
        self.status = StatusLabel()
        self.body.addWidget(self.status)

        result = Card("Diagrama")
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
        index = {"pasta": 0, "texto": 1}.get(params.get("modo"))
        if index is not None:
            self.tabs.setCurrentIndex(index)
        if isinstance(params.get("descricao"), str):
            # Só preenche: o envio continua dependendo do clique.
            self.description.setPlainText(params["descricao"])
            self.tabs.setCurrentIndex(1)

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
        layout.addLayout(row(self.scan_button))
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
        self.folder_label.setText(str(folder))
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
        self._busy("Lendo a pasta…")
        self.task = self.ctx.run_async(
            asyncio.to_thread(scan.scan, folder, **options), self._scanned, self._failed
        )

    def _scanned(self, result: scan.ScanResult) -> None:
        self._idle()
        self._show(result.graph)
        text = f"{result.folders} pasta(s) e {result.files} arquivo(s)."
        if result.truncated:
            self.status.show_message(
                f"{text} Limite de itens atingido: o diagrama está incompleto.", "warn"
            )
        else:
            self.status.show_message(text, "ok")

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
        self.text_direction.addItem("Orientação automática", "")
        self.text_direction.addItem("De cima para baixo", "TD")
        self.text_direction.addItem("Da esquerda para a direita", "LR")
        self.ai_button = button("Gerar com DeepSeek", "primary", "sparkles")
        self.ai_button.clicked.connect(self.generate_from_text)
        layout.addLayout(row(self.text_direction, self.ai_button))
        layout.addWidget(
            muted(
                "Ao clicar, o texto desta caixa é enviado à DeepSeek. Não inclua senhas nem "
                "dados confidenciais. Nada da aba de pastas é enviado."
            )
        )
        layout.addStretch(1)
        return tab

    def generate_from_text(self) -> None:
        try:
            messages = logic.build_messages(self.description.toPlainText())
        except logic.DiagramError as error:
            self.status.show_message(str(error), "error")
            return
        direction = self.text_direction.currentData()

        async def call() -> logic.Answer:  # sem IA configurada, o erro chega a _failed
            return await logic.describe(self.ctx.ai, self.ctx.ai_model, messages, direction)

        self._busy("Aguardando a DeepSeek…")
        self.task = self.ctx.run_async(call(), self._answered, self._failed)

    def _answered(self, answer: logic.Answer) -> None:
        self._idle()
        self._show(answer.graph)
        self.status.show_message(
            f"{len(answer.graph.nodes)} componente(s). Revise: a IA pode errar.", "ok"
        )

    # -- resultado ----------------------------------------------------------
    def _busy(self, message: str) -> None:
        self.scan_button.setEnabled(False)
        self.ai_button.setEnabled(False)
        self.status.show_message(message, "busy")

    def _idle(self) -> None:
        self.scan_button.setEnabled(True)
        self.ai_button.setEnabled(True)

    def _failed(self, error: Exception) -> None:
        self._idle()
        known = isinstance(error, logic.DiagramError | AIError)
        self.status.show_message(str(error) if known else "Falha ao gerar o diagrama.", "error")

    def _show(self, graph: logic.Graph | None) -> None:
        self.graph = graph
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
            data = logic.to_markdown(self.graph).encode("utf-8")
        elif fmt == "mmd":
            data = logic.to_mermaid(self.graph).encode("utf-8")
        elif fmt == "svg":
            data = render.to_svg(self.graph)
        else:
            data = render.to_png(self.graph)
        name = f"diagrama-{time.strftime('%Y%m%d-%H%M%S')}.{fmt}"
        self.save.set_artifact(self.ctx.files.create(name, data))
        self.status.show_message("Arquivo gerado (ainda não salvo).")


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    from .cli import deepseek_client

    context = StandaloneContext("project_diagram", ai=deepseek_client())
    raise SystemExit(run_page(DiagramPage, context, title="Diagrama de projeto"))
