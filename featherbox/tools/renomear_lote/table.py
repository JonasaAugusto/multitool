"""Tabela da prévia: todos os arquivos do lote, o nome novo editável e a situação em palavras."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt, Signal
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTableView

from . import names, plan

USE, CURRENT, NEW, EXTENSION, STATE, FOLDER = range(6)
HEADERS = ("Usar", "Nome atual", "Nome novo", "Extensão", "Situação", "Pasta")
_STATE_WIDTH = 220
_Role = Qt.ItemDataRole
_ROOT = QModelIndex()


@dataclass
class Line:
    """Um arquivo na tabela. ``wanted`` é o nome pedido, com extensão; None mantém o atual."""

    item: plan.Item
    used: bool = True
    wanted: str | None = None
    note: str = ""  # por que o nome ainda espera uma decisão
    row: plan.Row | None = None  # o que a última conferência disse

    @property
    def extension(self) -> str:
        return names.split_name(self.item.path.name)[1]

    @property
    def stem(self) -> str:
        """O nome novo sem a extensão, que aparece à parte."""
        name = self.row.new_name if self.row else self.wanted or self.item.path.name
        cut = len(name) - len(self.extension)
        same = self.extension and names.same_name(name[cut:], self.extension)
        return name[:cut] if same else name

    @property
    def blocked(self) -> bool:
        return self.used and self.row is not None and self.row.status == plan.BLOCKED

    def state(self) -> str:
        if not self.used:
            return "Fica de fora"
        if self.row is None:
            return "Conferindo…"
        if self.row.status == plan.BLOCKED:
            return f"Problema: {self.row.reason}"
        text = "Vai mudar" if self.row.status == plan.CHANGES else "Sem mudança"
        return f"{text}. {self.row.reason}" if self.row.reason else text


class NamesModel(QAbstractTableModel):
    """``changed`` avisa que é preciso conferir de novo; ``chosen``, que os marcados mudaram."""

    changed = Signal()
    chosen = Signal()

    def __init__(self, parent: Any = None) -> None:
        super().__init__(parent)
        self.lines: list[Line] = []
        self.locked = False  # durante um trabalho, a tabela rola mas não muda

    # -- leitura --------------------------------------------------------------
    def rowCount(self, parent: QModelIndex = _ROOT) -> int:
        return 0 if parent.isValid() else len(self.lines)

    def columnCount(self, parent: QModelIndex = _ROOT) -> int:
        return 0 if parent.isValid() else len(HEADERS)

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = _Role.DisplayRole):
        if role == _Role.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return HEADERS[section]
        return None

    def flags(self, index: QModelIndex) -> Qt.ItemFlag:
        flags = super().flags(index)
        if index.isValid() and not self.locked:
            if index.column() == USE:
                flags |= Qt.ItemFlag.ItemIsUserCheckable
            elif index.column() == NEW and self.lines[index.row()].used:
                flags |= Qt.ItemFlag.ItemIsEditable
        return flags

    def data(self, index: QModelIndex, role: int = _Role.DisplayRole) -> Any:
        if not index.isValid():
            return None
        line, column = self.lines[index.row()], index.column()
        if role == _Role.CheckStateRole and column == USE:
            return Qt.CheckState.Checked if line.used else Qt.CheckState.Unchecked
        if role == _Role.EditRole and column == NEW:
            return line.stem
        if role == _Role.AccessibleTextRole and column == USE:
            return f"{'Usar' if line.used else 'Não usar'} {names.visible(line.item.path.name)}"
        if role not in (_Role.DisplayRole, _Role.ToolTipRole):
            return None
        if column == USE:
            return ("Sim" if line.used else "Não") if role == _Role.DisplayRole else None
        if column == CURRENT:
            # A extensão tem coluna própria; num nome que é só extensão, ele aparece inteiro.
            return names.visible(names.split_name(line.item.path.name)[0])
        if column == NEW:
            return names.visible(line.stem)
        if column == EXTENSION:
            return names.visible(line.extension) or "(sem)"
        return line.state() if column == STATE else names.visible(str(line.item.path.parent))

    # -- mudanças -------------------------------------------------------------
    def setData(self, index: QModelIndex, value: Any, role: int = _Role.EditRole) -> bool:
        if not index.isValid() or self.locked:
            return False
        line = self.lines[index.row()]
        if role == _Role.CheckStateRole and index.column() == USE:
            self.use([line], Qt.CheckState(value) == Qt.CheckState.Checked)
            return True
        if role != _Role.EditRole or index.column() != NEW:
            return False
        stem, extension = str(value).strip(), line.extension
        typed = bool(extension) and names.same_name(stem[-len(extension) :], extension)
        line.wanted = (stem if typed else stem + extension) if stem else None
        line.note = ""  # quem confirma o nome decide por ele
        self.touched()
        return True

    def use(self, lines: Iterable[Line], used: bool) -> None:
        for line in lines:
            line.used = used
        self.touched()
        self.chosen.emit()

    def set_items(self, items: Iterable[plan.Item]) -> None:
        """Troca a lista. O arquivo que continua o mesmo mantém a marca e o nome pedido."""
        old = {_identity(line.item): line for line in self.lines}
        self.beginResetModel()
        self.lines = []
        for item in items:
            kept = old.get(_identity(item))
            line = Line(item, kept.used, kept.wanted, kept.note) if kept else Line(item)
            self.lines.append(line)
        self.endResetModel()
        self.changed.emit()

    def propose(
        self, wanted: Mapping[Path, str | None], notes: Mapping[Path, str] | None = None
    ) -> None:
        """Preenche os nomes de ``wanted``, venham das regras ou da IA. Os outros ficam."""
        for line in self.lines:
            if line.item.path in wanted:
                line.wanted = wanted[line.item.path]
                line.note = (notes or {}).get(line.item.path, "")
        self.touched()

    def touched(self) -> None:
        """O que a conferência anterior disse não vale mais."""
        for line in self.lines:
            line.row = None
        self._repaint()
        self.changed.emit()

    def show_plan(self, checked: plan.Plan) -> None:
        found = {row.item.path: row for row in checked.rows}
        for line in self.lines:
            line.row = found.get(line.item.path) if line.used else None
        self._repaint()

    def used(self) -> list[Line]:
        return [line for line in self.lines if line.used]

    def _repaint(self) -> None:
        if self.lines:
            self.dataChanged.emit(
                self.index(0, 0), self.index(len(self.lines) - 1, len(HEADERS) - 1)
            )


def _identity(item: plan.Item) -> tuple[Path, int, int]:
    return item.path, item.volume, item.file_id


class _Filter(QSortFilterProxyModel):
    def __init__(self, parent: Any = None) -> None:
        super().__init__(parent)
        self.only_problems = False

    def filterAcceptsRow(self, row: int, parent: QModelIndex) -> bool:
        return not self.only_problems or self.sourceModel().lines[row].blocked


class NamesTable(QTableView):
    def __init__(self, parent: Any = None) -> None:
        super().__init__(parent)
        self.names = NamesModel(self)
        self.filter = _Filter(self)
        self.filter.setSourceModel(self.names)
        self.setModel(self.filter)
        self.setAccessibleName("Prévia dos nomes")
        self.verticalHeader().hide()
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
        )
        self.setTabKeyNavigation(False)
        self.setWordWrap(False)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.setFixedHeight(380)
        # Larguras fixas: medir 5.000 nomes a cada mudança travaria a tela.
        header = self.horizontalHeader()
        for column, width in {USE: 72, CURRENT: 210, NEW: 210, EXTENSION: 84, FOLDER: 220}.items():
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
            self.setColumnWidth(column, width)
        self.names.modelReset.connect(self._show_folders)
        self._show_folders()

    def _show_folders(self) -> None:
        folders = {line.item.path.parent for line in self.names.lines}
        self.setColumnHidden(FOLDER, len(folders) < 2)
        self._fit_state()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._fit_state()

    def _fit_state(self) -> None:
        """A situação ocupa a sobra; se faltar espaço, a tabela rola em vez de espremê-la."""
        others = sum(self.columnWidth(column) for column in range(len(HEADERS)) if column != STATE)
        self.setColumnWidth(STATE, max(_STATE_WIDTH, self.viewport().width() - others))

    def show_only_problems(self, only: bool) -> None:
        self.filter.only_problems = only
        self.refilter()

    def refilter(self) -> None:
        self.filter.invalidate()
