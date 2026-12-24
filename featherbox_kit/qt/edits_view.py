"""Lista de mudanças para aceitar ou rejeitar uma a uma, com o mouse ou o teclado.

Uso típico na tela::

    self.edits = EditsView()
    self.edits.changed.connect(self._compose)   # refaz o texto com self.edits.accepted()
    self.edits.set_rows([EditRow("houveram", "houve", "Concordância")])

A lista só guarda a escolha: quem monta o texto é a ferramenta. Mudança com ``risky=True`` aparece
com a palavra "Confira" e começa fora do texto. "Aceitar todas" não a inclui: ela entra marcada uma
a uma, ou pelo botão que diz quantas são.

Com ``EditsView(decide=True)``, recusar também é uma decisão. Cada mudança mostra "Por decidir",
"Aceita" ou "Recusada", e ``pending`` diz as que faltam. Só a mudança ``risky`` começa por decidir.
"""

from __future__ import annotations

import html
import unicodedata
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QColor, QKeyEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QPlainTextEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .widgets import StatusLabel, button, row

_CELL = 160  # caracteres na célula; o trecho inteiro fica na dica e na caixa de baixo
_USE, _BEFORE, _AFTER, _NOTE = range(4)
_CHECKED, _UNCHECKED = Qt.CheckState.Checked, Qt.CheckState.Unchecked
_PENDING = Qt.CheckState.PartiallyChecked  # só com ``decide``
_WORDS = {_CHECKED: "Sim", _UNCHECKED: "Não"}
_DECISIONS = {_CHECKED: "Aceita", _UNCHECKED: "Recusada", _PENDING: "Por decidir"}


@dataclass(frozen=True)
class EditRow:
    """Sem dizer ``accepted``, a mudança começa aceita, a não ser que seja ``risky``."""

    before: str
    after: str
    note: str = ""
    accepted: bool | None = None  # depois de criada, é sempre True ou False
    risky: bool = False

    def __post_init__(self) -> None:
        if self.accepted is None:
            object.__setattr__(self, "accepted", not self.risky)


def visible(text: str) -> str:
    """Mostra o que não se vê: quebra de linha, tabulação, espaço que sobra e caractere invisível.

    O espaço comum entre duas palavras continua como espaço, para o trecho ser legível.
    """
    result = []
    for index, char in enumerate(text):
        if char == "\n":
            result.append("↵")
        elif char == "\t":
            result.append("→")
        elif char == " ":
            edge = index in (0, len(text) - 1)
            single = not edge and not text[index - 1].isspace() and not text[index + 1].isspace()
            result.append(" " if single else "·")
        elif unicodedata.category(char) in ("Cc", "Cf", "Zs", "Zl", "Zp") and char != "\u200d":
            result.append(f"‹U+{ord(char):04X}›")
        else:
            result.append(char)
    return "".join(result)


def _note(edit: EditRow) -> str:
    return ": ".join(filter(None, ("Confira" if edit.risky else "", edit.note)))


def _short(text: str) -> str:
    return text if len(text) <= _CELL else text[: _CELL - 1] + "…"


def _tip(text: str) -> str:
    # O Qt adivinha se a dica é HTML: escapar garante que o texto apareça como é.
    return f'<p style="white-space: pre-wrap">{html.escape(text)}</p>'


class _Table(QTableWidget):
    """Espaço marca ou desmarca a linha atual, em qualquer coluna; Tab sai da tabela."""

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() != Qt.Key.Key_Space:
            super().keyPressEvent(event)
            return
        item = self.item(self.currentRow(), _USE)
        if item is not None and not event.isAutoRepeat():
            item.setCheckState(_UNCHECKED if item.checkState() == _CHECKED else _CHECKED)


class EditsView(QWidget):
    changed = Signal()  # o usuário mudou a escolha; ``set_rows`` não emite

    _rows: tuple[EditRow, ...] = ()

    def __init__(self, parent: QWidget | None = None, *, decide: bool = False) -> None:
        super().__init__(parent)
        self._decide = decide
        self.table = _Table(0, 4)
        self.table.setAccessibleName("Mudanças")
        self.table.setHorizontalHeaderLabels(
            ["Decisão" if decide else "Usar", "Antes", "Depois", "Motivo"]
        )
        self.table.verticalHeader().hide()
        self.table.setWordWrap(False)
        self.table.setTabKeyNavigation(False)
        self.table.setMinimumHeight(200)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        # ResizeToContents mediria a coluna de novo a cada marca: segundos com milhares de linhas.
        header.setSectionResizeMode(_USE, QHeaderView.ResizeMode.Fixed)
        self.table.itemChanged.connect(self._item_changed)
        self.table.currentCellChanged.connect(self._show_detail)

        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setTabChangesFocus(True)
        self.detail.setAccessibleName("Mudança selecionada, por inteiro")
        self.detail.setFixedHeight(96)
        self.count = StatusLabel()
        self.accept_button = button("Aceitar todas")
        self.accept_button.clicked.connect(self.accept_all)
        self.risky_button = button("")
        self.risky_button.clicked.connect(self.accept_risky)
        self.reject_button = button("Rejeitar todas")
        self.reject_button.clicked.connect(self.reject_all)

        self.accept_one = button("Aceitar esta")
        self.accept_one.clicked.connect(lambda: self._decide_current(_CHECKED))
        self.reject_one = button("Recusar esta")
        self.reject_one.clicked.connect(lambda: self._decide_current(_UNCHECKED))
        self.reject_risky_button = button("")
        self.reject_risky_button.clicked.connect(self.reject_risky)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(self.count)
        layout.addWidget(self.table, 1)
        layout.addWidget(self.detail)
        if decide:
            self.reject_button.setText("Recusar todas")
            layout.addLayout(row(self.accept_one, self.reject_one))
        layout.addLayout(row(self.accept_button, self.reject_button))
        layout.addLayout(row(self.risky_button, *((self.reject_risky_button,) if decide else ())))
        self.set_rows(())

    def set_rows(self, rows: Sequence[EditRow]) -> None:
        """Troca a lista inteira. As posições de ``accepted`` seguem a ordem recebida."""
        self._rows = tuple(rows)
        self.table.blockSignals(True)
        self.table.setUpdatesEnabled(False)
        try:
            self.table.clearContents()
            self.table.setRowCount(len(self._rows))
            for index, edit in enumerate(self._rows):
                self._fill(index, edit)
            self._paint_risky()
            self.table.resizeColumnToContents(_USE)
            if self._decide:  # o texto mais largo pode aparecer depois
                metrics = self.table.fontMetrics()
                shown = [self.table.item(i, _USE).text() for i in range(len(self._rows))]
                widest = max(map(metrics.horizontalAdvance, shown), default=0)
                extra = metrics.horizontalAdvance(_DECISIONS[_PENDING]) - widest
                self.table.setColumnWidth(_USE, self.table.columnWidth(_USE) + max(0, extra))
            self.table.setColumnWidth(_USE, self.table.columnWidth(_USE) + 12)  # "Não" e "Sim"
            if self._rows:
                self.table.setCurrentCell(0, _USE)
        finally:
            self.table.setUpdatesEnabled(True)
            self.table.blockSignals(False)
        self.accept_button.setEnabled(bool(self._rows))
        self.reject_button.setEnabled(bool(self._rows))
        risky = sum(edit.risky for edit in self._rows)
        self.accept_button.setText(
            "Aceitar todas, menos as de conferir" if risky else "Aceitar todas"
        )
        self.risky_button.setText(
            f"Aceitar também as {risky} de conferir"
            if risky > 1
            else "Aceitar também a de conferir"
        )
        self.risky_button.setVisible(bool(risky))
        self.reject_risky_button.setText(
            f"Recusar as {risky} de conferir" if risky > 1 else "Recusar a de conferir"
        )
        self.reject_risky_button.setVisible(self._decide and bool(risky))
        self.accept_one.setVisible(self._decide)
        self.reject_one.setVisible(self._decide)
        self.accept_one.setEnabled(bool(self._rows))
        self.reject_one.setEnabled(bool(self._rows))
        self._show_detail(self.table.currentRow())
        self._show_count()

    def accepted(self) -> list[int]:
        return [index for index in range(len(self._rows)) if self._is_accepted(index)]

    def pending(self) -> list[int]:
        """As que ainda esperam decisão. Sem ``decide``, nenhuma: a lista não sabe dizer."""
        return self._in_state(_PENDING)

    def rejected(self) -> list[int]:
        return self._in_state(_UNCHECKED)

    def restore(self, accepted: Collection[int], pending: Collection[int] = ()) -> None:
        """Repõe uma escolha anterior; o resto fica recusado. Não emite ``changed``."""
        self.table.blockSignals(True)
        for index in range(len(self._rows)):
            waiting = self._decide and index in pending
            state = _CHECKED if index in accepted else _PENDING if waiting else _UNCHECKED
            self._set_state(index, state)
        self.table.blockSignals(False)
        self.table.viewport().update()
        self._show_count()

    def accept_all(self) -> None:
        """Marca todas, menos as que pedem conferência, que ficam como estão."""
        self._set_all(_CHECKED, risky=False)

    def accept_risky(self) -> None:
        """Marca só as que pedem conferência."""
        self._set_all(_CHECKED, risky=True)

    def reject_risky(self) -> None:
        """Desmarca só as que pedem conferência."""
        self._set_all(_UNCHECKED, risky=True)

    def reject_all(self) -> None:
        self._set_all(_UNCHECKED)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange:
            self._paint_risky()

    def _fill(self, index: int, edit: EditRow) -> None:
        before = visible(edit.before) or "(incluído)"
        after = visible(edit.after) or "(apagado)"
        note = _note(edit)
        use = QTableWidgetItem()
        use.setFlags(
            Qt.ItemFlag.ItemIsEnabled
            | Qt.ItemFlag.ItemIsSelectable
            | Qt.ItemFlag.ItemIsUserCheckable
        )
        waiting = self._decide and edit.risky and not edit.accepted
        use.setCheckState(_CHECKED if edit.accepted else _PENDING if waiting else _UNCHECKED)
        name = f"Usar a mudança {index + 1}: de {_short(before)} para {_short(after)}. {note}"
        use.setData(Qt.ItemDataRole.AccessibleTextRole, name.strip())
        use.setData(Qt.ItemDataRole.UserRole, name.strip())
        self._label_use(use)
        self.table.setItem(index, _USE, use)
        for column, text in ((_BEFORE, before), (_AFTER, after), (_NOTE, note)):
            item = QTableWidgetItem(_short(text))
            item.setToolTip(_tip(text) if text else "")
            self.table.setItem(index, column, item)

    def _paint_risky(self) -> None:
        if not self._rows:
            return
        color = QColor(theme.current().warn)
        blocked = self.table.blockSignals(True)
        for index, edit in enumerate(self._rows):
            item = self.table.item(index, _NOTE)
            if edit.risky and item is not None:
                font = item.font()
                font.setBold(True)
                item.setFont(font)
                item.setForeground(color)
        self.table.blockSignals(blocked)

    def _label_use(self, item: QTableWidgetItem) -> None:
        # A palavra diz o estado a quem não distingue a caixa.
        item.setText((_DECISIONS if self._decide else _WORDS)[item.checkState()])
        if self._decide:
            name = f"{item.text()}. {item.data(Qt.ItemDataRole.UserRole)}"
            item.setData(Qt.ItemDataRole.AccessibleTextRole, name)

    def _in_state(self, state: Qt.CheckState) -> list[int]:
        rows = range(len(self._rows))
        return [index for index in rows if self.table.item(index, _USE).checkState() == state]

    def _set_state(self, index: int, state: Qt.CheckState) -> None:
        item = self.table.item(index, _USE)
        item.setCheckState(state)
        self._label_use(item)

    def _decide_current(self, state: Qt.CheckState) -> None:
        """Decide a mudança selecionada e vai para a próxima que falta, se houver."""
        index = self.table.currentRow()
        if not 0 <= index < len(self._rows):
            return
        self.table.blockSignals(True)
        self._set_state(index, state)
        self.table.blockSignals(False)
        self._show_count()
        self.changed.emit()
        waiting = self.pending()
        if waiting and index not in waiting:  # a tela pode ter desfeito a escolha
            following = next((other for other in waiting if other > index), waiting[0])
            self.table.setCurrentCell(following, _USE)

    def _is_accepted(self, index: int) -> bool:
        return self.table.item(index, _USE).checkState() == _CHECKED

    def _set_all(self, state: Qt.CheckState, risky: bool | None = None) -> None:
        """``risky`` limita às que pedem conferência (True) ou às outras (False)."""
        self.table.blockSignals(True)
        for index, edit in enumerate(self._rows):
            if risky is not None and edit.risky != risky:
                continue
            self._set_state(index, state)
        self.table.blockSignals(False)
        self.table.viewport().update()
        self._show_count()
        self.changed.emit()

    def _item_changed(self, item: QTableWidgetItem) -> None:
        if item.column() == _USE:
            self.table.blockSignals(True)
            self._label_use(item)
            self.table.blockSignals(False)
            self._show_count()
            self.changed.emit()

    def _show_detail(self, index: int, *_: Any) -> None:
        if not 0 <= index < len(self._rows):
            self.detail.clear()
            return
        edit = self._rows[index]
        lines = (
            f"Antes: {visible(edit.before) or '(incluído)'}",
            f"Depois: {visible(edit.after) or '(apagado)'}",
            _note(edit),
        )
        self.detail.setPlainText("\n".join(filter(None, lines)))

    def _show_count(self) -> None:
        total = len(self._rows)
        if not total:
            self.count.show_message("Nenhuma mudança.")
            return
        if self._decide:
            waiting = len(self.pending())
            text = f"Aceitas: {len(self.accepted())} de {total}. Recusadas: {len(self.rejected())}."
            if waiting:
                text += f" Por decidir: {waiting}, fora do texto até você decidir."
            self.count.show_message(text, "warn" if waiting else "")
            return
        accepted = set(self.accepted())
        waiting = sum(edit.risky and index not in accepted for index, edit in enumerate(self._rows))
        text = f"Mudanças marcadas: {len(accepted)} de {total}."
        if waiting:
            text += f" Para conferir: {waiting}, fora do texto enquanto não marcar."
        self.count.show_message(text, "warn" if waiting else "")
