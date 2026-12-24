"""Lixeira: arquivos gerados e ainda não salvos."""

from __future__ import annotations

import math
import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from featherbox.core.context import AppServices
from featherbox.core.staging import Artifact, StagingError
from featherbox.ui import dialogs
from featherbox.ui.api import EmptyState, button, heading, muted, row, save_artifact
from featherbox.ui.preview import PreviewDialog
from featherbox_kit.qt.widgets import plain_tip

_COLUMNS = ("Arquivo", "Ferramenta", "Tamanho", "Expira em", "Ações")


def human_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return str(size)


class TrashPage(QWidget):
    def __init__(self, services: AppServices, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.app = services
        self.setObjectName("page")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(10)
        layout.addWidget(heading("Lixeira"))
        self.note = muted("")
        layout.addWidget(self.note)
        self.empty_button = button("Esvaziar lixeira", "danger", "trash")
        self.empty_button.clicked.connect(self.empty)
        layout.addLayout(row(self.empty_button))

        self.stack = QStackedWidget()
        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.stack.addWidget(
            EmptyState(
                "trash",
                "Nada pendente",
                "Arquivos gerados que você não salvar aparecem aqui até expirarem.",
            )
        )
        self.stack.addWidget(self.table)
        layout.addWidget(self.stack, 1)

        unsubscribe = services.trash.changed.subscribe(self.refresh)
        self.destroyed.connect(lambda *_: unsubscribe())
        self.refresh()

    def on_show(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        days = self.app.settings.values.trash_retention_days
        self.note.setText(
            f"Arquivos ainda não salvos. São excluídos automaticamente após {days} dia(s)."
        )
        items = self.app.trash.list_pending()
        self.empty_button.setEnabled(bool(items))
        self.stack.setCurrentIndex(1 if items else 0)
        self.table.setRowCount(len(items))
        for index, artifact in enumerate(items):
            manifest = self.app.registry.manifests.get(artifact.tool_id)
            remaining = artifact.created_at + days * 86400 - time.time()
            values = (
                artifact.name,
                manifest.name if manifest else artifact.tool_id,
                human_size(artifact.size),
                f"{max(0, math.ceil(remaining / 86400))} dia(s)",
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                created = time.strftime("%d/%m/%Y %H:%M", time.localtime(artifact.created_at))
                item.setToolTip(plain_tip(f"{value}\nCriado em {created}"))
                item.setFlags(Qt.ItemFlag.ItemIsEnabled)
                self.table.setItem(index, column, item)
            self.table.setCellWidget(index, len(values), self._actions(artifact))
        self.table.resizeRowsToContents()

    def _actions(self, artifact: Artifact) -> QWidget:
        holder = QWidget()
        layout = QHBoxLayout(holder)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(4)
        for text, icon, role, handler in (
            ("Visualizar", "eye", "", self.preview),
            ("Restaurar", "restore", "", self.restore),
            ("Excluir", "", "danger", self.delete),
        ):
            action = button(text, role, icon)
            action.clicked.connect(lambda _=False, a=artifact, h=handler: h(a))
            layout.addWidget(action)
        return holder

    def preview(self, artifact: Artifact) -> None:
        PreviewDialog(self.app.trash, artifact, self).exec()

    def restore(self, artifact: Artifact) -> None:
        """Restaurar = promover a salvo, perguntando o destino."""
        try:
            current = self.app.trash.get(artifact.id)
        except StagingError:
            self.refresh()
            return
        save_artifact(self, self.app.trash, current)

    def delete(self, artifact: Artifact) -> None:
        if dialogs.confirm(
            self, "Excluir definitivamente", f"Excluir “{artifact.name}”?", "Excluir"
        ):
            self.app.trash.discard(artifact.id)

    def empty(self) -> None:
        count = self.app.trash.count_pending()
        if count and dialogs.confirm(
            self, "Esvaziar lixeira", f"Excluir definitivamente {count} item(ns)?", "Esvaziar"
        ):
            self.app.trash.empty()
