"""Tela de dividir e juntar PDF."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFormLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from featherbox_kit.qt.widgets import (
    Card,
    FileDropArea,
    SaveButton,
    StatusLabel,
    ToolPage,
    button,
    muted,
    plain_tip,
    row,
)

from . import logic

_MODES = (
    ("paginas", "Uma página por arquivo"),
    ("intervalos", "Um arquivo por intervalo"),
    ("extrair", "Extrair as páginas num único PDF"),
    ("blocos", "Um arquivo a cada N páginas"),
)


def _password_field() -> QLineEdit:
    field = QLineEdit()
    field.setEchoMode(QLineEdit.EchoMode.Password)
    field.setPlaceholderText("Senha (só para PDF protegido; informe antes de adicionar)")
    return field


class PdfPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.task: asyncio.Task | None = None
        self.split_source: logic.PdfSource | None = None
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_merge(), "Juntar")
        self.tabs.addTab(self._build_split(), "Dividir")
        self.body.addWidget(self.tabs, 1)

    def apply_params(self, params: dict[str, Any]) -> None:
        index = {"juntar": 0, "dividir": 1}.get(params.get("modo"))
        if index is not None:
            self.tabs.setCurrentIndex(index)
        if isinstance(params.get("paginas"), str):
            self.ranges.setText(params["paginas"])
            self.mode.setCurrentIndex(self.mode.findData("extrair"))

    # -- juntar -------------------------------------------------------------
    def _build_merge(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        card = Card("PDFs, na ordem em que serão unidos")
        drop = FileDropArea(
            "Arraste PDFs aqui ou clique para escolher", extensions=["pdf"], multiple=True
        )
        drop.files_selected.connect(self.add_files)
        card.body.addWidget(drop)
        self.merge_password = _password_field()
        card.body.addWidget(self.merge_password)
        self.files = QListWidget()
        self.files.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.files.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.files.setMinimumHeight(200)
        card.body.addWidget(self.files)
        up = button("Subir")
        up.clicked.connect(lambda: self.move_selected(-1))
        down = button("Descer")
        down.clicked.connect(lambda: self.move_selected(1))
        remove = button("Remover", "danger")
        remove.clicked.connect(self.remove_selected)
        clear = button("Limpar")
        clear.clicked.connect(self.files.clear)
        card.body.addLayout(row(up, down, remove, clear))
        self.merge_button = button("Juntar", "primary")
        self.merge_button.clicked.connect(self.merge)
        self.merge_save = SaveButton(self.ctx)
        card.body.addLayout(row(self.merge_button, self.merge_save))
        self.merge_status = StatusLabel()
        self.merge_save.saved.connect(
            lambda path: self.merge_status.show_message(f"Salvo em {path}", "ok")
        )
        card.body.addWidget(self.merge_status)
        card.body.addWidget(
            muted(
                "O resultado não tem senha, mesmo que a origem tenha, e assinaturas digitais "
                "deixam de valer."
            )
        )
        layout.addWidget(card)
        layout.addStretch(1)
        return tab

    def add_files(self, paths: list[Path]) -> None:
        errors = []
        for path in paths:
            try:
                source = logic.inspect(Path(path), self.merge_password.text())
            except logic.PdfError as error:
                errors.append(str(error))
                continue
            item = QListWidgetItem(f"{source.path.name} — {source.pages} página(s)")
            item.setToolTip(plain_tip(str(source.path)))
            item.setData(Qt.ItemDataRole.UserRole, source)
            self.files.addItem(item)
        self.merge_save.set_artifact(None)
        if errors:
            self.merge_status.show_message("\n".join(errors[:10]), "error")
        else:
            self.merge_status.clear()

    def sources(self) -> list[logic.PdfSource]:
        return [
            self.files.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.files.count())
        ]

    def move_selected(self, step: int) -> None:
        rows = sorted(
            (self.files.row(item) for item in self.files.selectedItems()), reverse=step > 0
        )
        edge = 0 if step < 0 else self.files.count() - 1
        if not rows or edge in rows:
            return
        for index in rows:
            item = self.files.takeItem(index)
            self.files.insertItem(index + step, item)
            item.setSelected(True)
        self.merge_save.set_artifact(None)

    def remove_selected(self) -> None:
        for item in self.files.selectedItems():
            self.files.takeItem(self.files.row(item))
        self.merge_save.set_artifact(None)

    def merge(self) -> None:
        sources = self.sources()
        name = f"unido-{time.strftime('%Y%m%d-%H%M%S')}.pdf"
        self._start(
            lambda: logic.merge(sources, name),
            self.merge_button,
            self.merge_save,
            self.merge_status,
        )

    # -- dividir ------------------------------------------------------------
    def _build_split(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        card = Card("PDF a dividir")
        drop = FileDropArea("Arraste um PDF aqui ou clique para escolher", extensions=["pdf"])
        drop.files_selected.connect(lambda paths: self.set_split_file(paths[0]))
        card.body.addWidget(drop)
        self.split_password = _password_field()
        card.body.addWidget(self.split_password)
        self.split_info = muted("Nenhum arquivo escolhido.")
        card.body.addWidget(self.split_info)
        form = QFormLayout()
        self.mode = QComboBox()
        for value, label in _MODES:
            self.mode.addItem(label, value)
        self.ranges = QLineEdit()
        self.ranges.setPlaceholderText("Ex.: 1-3, 5, 8-")
        self.block = QSpinBox()
        self.block.setRange(1, 9999)
        self.block.setValue(2)
        self.block.setSuffix(" página(s)")
        form.addRow("Como dividir", self.mode)
        form.addRow("Páginas", self.ranges)
        form.addRow("Tamanho do bloco", self.block)
        card.body.addLayout(form)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self._mode_changed()
        self.split_button = button("Dividir", "primary")
        self.split_button.clicked.connect(self.split)
        self.split_save = SaveButton(self.ctx)
        card.body.addLayout(row(self.split_button, self.split_save))
        self.split_status = StatusLabel()
        self.split_save.saved.connect(
            lambda path: self.split_status.show_message(f"Salvo em {path}", "ok")
        )
        card.body.addWidget(self.split_status)
        card.body.addWidget(muted("Quando há mais de um arquivo, o resultado é um ZIP."))
        layout.addWidget(card)
        layout.addStretch(1)
        return tab

    def _mode_changed(self, *_: Any) -> None:
        mode = self.mode.currentData()
        self.ranges.setEnabled(mode in ("intervalos", "extrair"))
        self.block.setEnabled(mode == "blocos")

    def set_split_file(self, path: Path) -> None:
        self.split_save.set_artifact(None)
        try:
            self.split_source = logic.inspect(Path(path), self.split_password.text())
        except logic.PdfError as error:
            self.split_source = None
            self.split_info.setText("Nenhum arquivo escolhido.")
            self.split_status.show_message(str(error), "error")
            return
        self.split_info.setText(f"{Path(path).name} — {self.split_source.pages} página(s)")
        self.split_status.clear()

    def split(self) -> None:
        source = self.split_source
        if source is None:
            self.split_status.show_message("Escolha um PDF primeiro.", "error")
            return
        mode, ranges, block = self.mode.currentData(), self.ranges.text(), self.block.value()
        self._start(
            lambda: logic.split(source, mode, ranges, block),
            self.split_button,
            self.split_save,
            self.split_status,
        )

    # -- comum --------------------------------------------------------------
    def _start(
        self, work: Callable[[], logic.Output], trigger, save: SaveButton, status: StatusLabel
    ) -> None:
        save.set_artifact(None)
        trigger.setEnabled(False)
        status.show_message("Processando…", "busy")

        def done(output: logic.Output) -> None:
            trigger.setEnabled(True)
            save.set_artifact(self.ctx.files.create(output.name, output.data))
            status.show_message(
                f"{output.files} arquivo(s), {output.pages} página(s) — ainda não salvo.", "ok"
            )

        def failed(error: Exception) -> None:
            trigger.setEnabled(True)
            message = str(error) if isinstance(error, logic.PdfError) else "Falha ao processar."
            status.show_message(message, "error")

        self.task = self.ctx.run_async(asyncio.to_thread(work), done, failed)


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    raise SystemExit(
        run_page(PdfPage, StandaloneContext("pdf_split_merge"), title="Dividir e juntar PDF")
    )
