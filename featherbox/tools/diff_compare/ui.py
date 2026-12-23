"""Tela do comparador de diff."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFontDatabase, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from featherbox_kit.qt import dialogs
from featherbox_kit.qt.widgets import (
    Card,
    FileDropArea,
    SaveButton,
    StatusLabel,
    ToolPage,
    button,
    muted,
    row,
)

from . import logic

MAX_TABLE_ROWS = 3000
PREVIEW_SIDE = 260
IMAGE_TYPES = ("png", "jpg", "jpeg", "webp", "bmp", "gif", "tif", "tiff")
# Fundos translúcidos: legíveis em tema claro e escuro. O sinal na coluna não depende de cor.
_TINTS = {
    "added": QColor(46, 160, 67, 60),
    "removed": QColor(248, 81, 73, 60),
    "changed": QColor(210, 153, 34, 60),
}
_MARKS = {"added": "+", "removed": "-", "changed": "~", "equal": ""}
_KINDS = {"added": "Adicionado", "removed": "Removido", "changed": "Alterado"}


def _table(headers: tuple[str, ...], stretch: tuple[int, ...]) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.verticalHeader().hide()
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setWordWrap(False)
    header = table.horizontalHeader()
    for column in range(len(headers)):
        mode = (
            QHeaderView.ResizeMode.Stretch
            if column in stretch
            else QHeaderView.ResizeMode.ResizeToContents
        )
        header.setSectionResizeMode(column, mode)
    table.setMinimumHeight(320)
    return table


class _Inputs(QWidget):
    """Duas caixas de texto lado a lado, cada uma com "Abrir arquivo"."""

    def __init__(self, status: StatusLabel, filters: str) -> None:
        super().__init__()
        self.status = status
        self.filters = filters
        self.names = ["A", "B"]
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.editors: list[QPlainTextEdit] = []
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        for index, label in enumerate(("Original (A)", "Novo (B)")):
            column = QVBoxLayout()
            open_button = button("Abrir arquivo…", icon="folder")
            open_button.clicked.connect(lambda _=False, i=index: self.open(i))
            column.addLayout(row(muted(label), open_button))
            editor = QPlainTextEdit()
            editor.setFont(font)
            editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
            editor.setPlaceholderText("Cole aqui ou abra um arquivo")
            editor.setMinimumHeight(180)
            column.addWidget(editor)
            self.editors.append(editor)
            layout.addLayout(column, 1)

    def open(self, index: int) -> None:
        chosen = dialogs.ask_open_paths(self, filters=self.filters)
        if chosen:
            self.load(index, chosen[0])

    def load(self, index: int, path: Path) -> None:
        try:
            text = logic.read_text(path)
        except logic.DiffError as error:
            self.status.show_message(str(error), "error")
            return
        self.names[index] = path.name
        self.editors[index].setPlainText(text)
        self.status.clear()

    def texts(self) -> tuple[str, str]:
        return self.editors[0].toPlainText(), self.editors[1].toPlainText()


class DiffPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.task: asyncio.Task | None = None
        self.text_result: logic.TextDiff | None = None
        self._text_source: tuple[str, str, str, str] | None = None
        self.json_result: list[logic.Change] | None = None
        self.image_result: logic.ImageDiff | None = None
        self.image_paths: list[Path | None] = [None, None]

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_text(), "Texto")
        self.tabs.addTab(self._build_json(), "JSON")
        self.tabs.addTab(self._build_images(), "Imagens")
        self.body.addWidget(self.tabs, 1)

    def apply_params(self, params: dict[str, Any]) -> None:
        index = {"texto": 0, "json": 1, "imagem": 2}.get(params.get("modo"))
        if index is not None:
            self.tabs.setCurrentIndex(index)

    # -- texto --------------------------------------------------------------
    def _build_text(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        card = Card("Textos")
        self.text_status = StatusLabel()
        self.text_inputs = _Inputs(self.text_status, "Todos os arquivos (*)")
        card.body.addWidget(self.text_inputs)
        self.ignore_space = QCheckBox("Ignorar espaços extras")
        self.ignore_case = QCheckBox("Ignorar maiúsculas/minúsculas")
        card.body.addLayout(row(self.ignore_space, self.ignore_case))
        self.text_button = button("Comparar", "primary")
        self.text_button.clicked.connect(self.compare_text)
        card.body.addLayout(row(self.text_button))
        card.body.addWidget(self.text_status)
        layout.addWidget(card)

        result = Card("Diferenças")
        self.only_changes = QCheckBox("Mostrar somente as diferenças (com contexto)")
        self.only_changes.setChecked(True)
        self.only_changes.toggled.connect(self._fill_text_table)
        result.body.addWidget(self.only_changes)
        self.text_table = _table(("Linha", "Original (A)", "Linha", "Novo (B)"), (1, 3))
        self.text_table.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        result.body.addWidget(self.text_table)
        self.text_export = button("Gerar arquivo .diff")
        self.text_export.setEnabled(False)
        self.text_export.clicked.connect(self.export_text)
        self.text_save = SaveButton(self.ctx)
        self._connect_saved(self.text_save, self.text_status)
        result.body.addLayout(row(self.text_export, self.text_save))
        layout.addWidget(result)
        return tab

    def compare_text(self) -> None:
        left, right = self.text_inputs.texts()
        names = tuple(self.text_inputs.names)
        ignore_space = self.ignore_space.isChecked()
        ignore_case = self.ignore_case.isChecked()
        self._start(
            self.text_button,
            self.text_status,
            lambda: logic.text_diff(
                left,
                right,
                ignore_space=ignore_space,
                ignore_case=ignore_case,
            ),
            lambda result: self._show_text(result, (left, right, *names)),
        )

    def _show_text(self, result: logic.TextDiff, source: tuple[str, str, str, str]) -> None:
        self.text_result = result
        self._text_source = source
        self.text_save.set_artifact(None)
        self.text_export.setEnabled(source[0] != source[1])
        self._fill_text_table()
        if result.only_line_endings:
            self.text_status.show_message(
                "Os textos diferem apenas nas quebras de linha (CRLF/LF ou linha final).", "warn"
            )
        elif result.equal:
            self.text_status.show_message("Os textos são iguais.", "ok")
        else:
            self.text_status.show_message(
                f"{result.changed} linha(s) alterada(s), {result.added} adicionada(s), "
                f"{result.removed} removida(s)."
            )

    def _fill_text_table(self, *_: Any) -> None:
        if self.text_result is None:
            return
        rows: list[logic.Row | None] = list(self.text_result.rows)
        if self.only_changes.isChecked():
            rows = logic.context_rows(self.text_result.rows)
        truncated = len(rows) > MAX_TABLE_ROWS
        rows = rows[:MAX_TABLE_ROWS]
        table = self.text_table
        table.clearSpans()
        table.setRowCount(len(rows) + truncated)
        for index, item in enumerate(rows):
            if item is None:
                self._note_row(table, index, "⋯ linhas iguais omitidas")
                continue
            mark = _MARKS[item.kind]
            values = (
                "" if item.left_no is None else f"{item.left_no} {mark}".strip(),
                item.left,
                "" if item.right_no is None else f"{item.right_no} {mark}".strip(),
                item.right,
            )
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value.replace("\t", "    "))
                cell.setToolTip(value[:1000] if column in (1, 3) else "")
                if item.kind in _TINTS:
                    cell.setBackground(_TINTS[item.kind])
                table.setItem(index, column, cell)
        if truncated:
            self._note_row(
                table, len(rows), f"Exibindo só as primeiras {MAX_TABLE_ROWS} linhas da tabela."
            )

    @staticmethod
    def _note_row(table: QTableWidget, index: int, text: str) -> None:
        for column in range(table.columnCount()):
            table.setItem(index, column, QTableWidgetItem(""))
        item = QTableWidgetItem(text)
        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        table.setItem(index, 0, item)
        table.setSpan(index, 0, 1, table.columnCount())

    def export_text(self) -> None:
        if self._text_source is None:
            return
        content = logic.unified(*self._text_source)
        artifact = self.ctx.files.create(f"comparacao-{_stamp()}.diff", content.encode("utf-8"))
        self.text_save.set_artifact(artifact)
        self.text_status.show_message(
            "Arquivo .diff gerado a partir do texto original (ainda não salvo)."
        )

    # -- JSON ---------------------------------------------------------------
    def _build_json(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        card = Card("Documentos JSON")
        self.json_status = StatusLabel()
        self.json_inputs = _Inputs(self.json_status, "JSON (*.json);;Todos os arquivos (*)")
        card.body.addWidget(self.json_inputs)
        self.ignore_order = QCheckBox("Ignorar a ordem dos itens em listas")
        card.body.addWidget(self.ignore_order)
        self.json_button = button("Comparar", "primary")
        self.json_button.clicked.connect(self.compare_json)
        card.body.addLayout(row(self.json_button))
        card.body.addWidget(self.json_status)
        layout.addWidget(card)

        result = Card("Mudanças")
        result.body.addWidget(muted("A ordem das chaves de um objeto nunca conta como mudança."))
        self.json_table = _table(("Caminho", "Mudança", "Antes (A)", "Depois (B)"), (2, 3))
        result.body.addWidget(self.json_table)
        self.json_export = button("Gerar relatório JSON")
        self.json_export.setEnabled(False)
        self.json_export.clicked.connect(self.export_json)
        self.json_save = SaveButton(self.ctx)
        self._connect_saved(self.json_save, self.json_status)
        result.body.addLayout(row(self.json_export, self.json_save))
        layout.addWidget(result)
        return tab

    def compare_json(self) -> None:
        left, right = self.json_inputs.texts()
        ignore = self.ignore_order.isChecked()
        self._start(
            self.json_button,
            self.json_status,
            lambda: logic.json_diff(left, right, ignore_order=ignore),
            self._show_json,
            self._reset_json,
        )

    def _reset_json(self) -> None:
        self.json_result = None
        self.json_table.setRowCount(0)
        self.json_export.setEnabled(False)
        self.json_save.set_artifact(None)

    def _show_json(self, changes: list[logic.Change]) -> None:
        self._reset_json()
        self.json_result = changes
        shown = changes[:MAX_TABLE_ROWS]
        self.json_table.setRowCount(len(shown))
        for index, change in enumerate(shown):
            values = (
                change.path,
                _KINDS[change.kind],
                "" if change.kind == "added" else logic.short_value(change.left),
                "" if change.kind == "removed" else logic.short_value(change.right),
            )
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                cell.setToolTip(value)
                cell.setBackground(_TINTS[change.kind])
                self.json_table.setItem(index, column, cell)
        self.json_export.setEnabled(bool(changes))
        if changes:
            extra = f" Exibindo {MAX_TABLE_ROWS}." if len(changes) > MAX_TABLE_ROWS else ""
            self.json_status.show_message(f"{len(changes)} mudança(s).{extra}")
        else:
            self.json_status.show_message("Os documentos JSON são equivalentes.", "ok")

    def export_json(self) -> None:
        if not self.json_result:
            return
        content = logic.json_report(self.json_result)
        artifact = self.ctx.files.create(f"diff-json-{_stamp()}.json", content.encode("utf-8"))
        self.json_save.set_artifact(artifact)
        self.json_status.show_message("Relatório gerado (ainda não salvo).")

    # -- imagens ------------------------------------------------------------
    def _build_images(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        card = Card("Imagens")
        drops = QHBoxLayout()
        self.image_names: list[QLabel] = []
        for index, label in enumerate(("Imagem A", "Imagem B")):
            column = QVBoxLayout()
            area = FileDropArea(f"{label}: arraste ou clique", extensions=IMAGE_TYPES)
            area.files_selected.connect(lambda paths, i=index: self.set_image(i, paths[0]))
            column.addWidget(area)
            name = muted(f"{label}: nenhuma")
            column.addWidget(name)
            self.image_names.append(name)
            drops.addLayout(column, 1)
        card.body.addLayout(drops)
        self.tolerance = QSpinBox()
        self.tolerance.setRange(0, 254)
        self.tolerance.setToolTip("Diferença por canal (0-255) que ainda conta como igual.")
        card.body.addLayout(row(muted("Tolerância"), self.tolerance))
        self.image_button = button("Comparar", "primary")
        self.image_button.clicked.connect(self.compare_images)
        card.body.addLayout(row(self.image_button))
        self.image_status = StatusLabel()
        card.body.addWidget(self.image_status)
        layout.addWidget(card)

        result = Card("Lado a lado")
        views = QHBoxLayout()
        self.previews: list[QLabel] = []
        for label in ("A", "B", "Diferenças (em rosa)"):
            column = QVBoxLayout()
            column.addWidget(muted(label))
            view = QLabel()
            view.setAlignment(Qt.AlignmentFlag.AlignCenter)
            view.setMinimumSize(120, PREVIEW_SIDE)
            column.addWidget(view)
            self.previews.append(view)
            views.addLayout(column, 1)
        result.body.addLayout(views)
        self.image_export = button("Gerar imagem das diferenças")
        self.image_export.setEnabled(False)
        self.image_export.clicked.connect(self.export_image)
        self.image_save = SaveButton(self.ctx)
        self._connect_saved(self.image_save, self.image_status)
        result.body.addLayout(row(self.image_export, self.image_save))
        layout.addWidget(result)
        layout.addStretch(1)
        return tab

    def set_image(self, index: int, path: Path) -> None:
        self.image_paths[index] = Path(path)
        self.image_names[index].setText(f"Imagem {'AB'[index]}: {Path(path).name}")
        self._reset_images()
        self.image_status.clear()

    def _reset_images(self) -> None:
        self.image_result = None
        for view in self.previews:
            view.clear()
        self.image_export.setEnabled(False)
        self.image_save.set_artifact(None)

    def compare_images(self) -> None:
        left, right = self.image_paths
        if left is None or right is None:
            self.image_status.show_message("Escolha as duas imagens.", "error")
            return
        tolerance = self.tolerance.value()
        self._start(
            self.image_button,
            self.image_status,
            lambda: logic.image_diff(left, right, tolerance=tolerance),
            self._show_images,
            self._reset_images,
        )

    def _show_images(self, result: logic.ImageDiff) -> None:
        self.image_result = result
        for view, data in zip(
            self.previews,
            (result.preview_left, result.preview_right, result.preview_diff),
            strict=True,
        ):
            pixmap = QPixmap()
            pixmap.loadFromData(data, "PNG")
            view.setPixmap(
                pixmap.scaled(
                    PREVIEW_SIDE,
                    PREVIEW_SIDE,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        self.image_export.setEnabled(not result.equal)
        sizes = "x".join(map(str, result.size_left)), "x".join(map(str, result.size_right))
        if result.equal:
            self.image_status.show_message(
                f"As imagens são iguais ({sizes[0]}) dentro da tolerância.", "ok"
            )
            return
        text = f"{result.changed} pixel(s) diferentes ({result.percent:.2f}%)."
        if result.size_left != result.size_right:
            text += f" Tamanhos diferentes: {sizes[0]} e {sizes[1]}."
        if result.box:
            x0, y0, x1, y1 = result.box
            text += f" Região afetada: ({x0}, {y0}) até ({x1}, {y1})."
        self.image_status.show_message(text, "warn")

    def export_image(self) -> None:
        if self.image_result is None:
            return
        artifact = self.ctx.files.create(f"diff-imagem-{_stamp()}.png", self.image_result.diff_png)
        self.image_save.set_artifact(artifact)
        self.image_status.show_message("Imagem das diferenças gerada (ainda não salva).")

    # -- comum --------------------------------------------------------------
    def _connect_saved(self, save: SaveButton, status: StatusLabel) -> None:
        save.saved.connect(lambda path: status.show_message(f"Salvo em {path}", "ok"))

    def _start(self, trigger, status: StatusLabel, work, done, failed=None) -> None:
        """Roda a comparação fora da interface."""
        trigger.setEnabled(False)
        status.show_message("Comparando…", "busy")

        def finished(result: Any) -> None:
            trigger.setEnabled(True)
            done(result)

        def broke(error: Exception) -> None:
            trigger.setEnabled(True)
            if failed:
                failed()
            message = str(error) if isinstance(error, logic.DiffError) else "Falha ao comparar."
            status.show_message(message, "error")

        self.task = self.ctx.run_async(asyncio.to_thread(work), finished, broke)


def _stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    raise SystemExit(
        run_page(DiffPage, StandaloneContext("diff_compare"), title="Comparador de diff")
    )
