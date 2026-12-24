"""A ata na tela: cada item com a prova, a fala de onde saiu e a correção feita pelo usuário.

Nada aqui usa a IA. Tudo o que vem de fora aparece como texto puro.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFormLayout,
    QHeaderView,
    QLineEdit,
    QPlainTextEdit,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from featherbox_kit.qt.widgets import StatusLabel, button, muted, row, subtitle, theme

from .edits import Edit, apply, edit_of, is_edited, kept, keyed, lost
from .export import KIND_NAMES, NO_PROOF
from .minutes import Minutes
from .transcript import NO_SPEAKER, NO_TIME, Transcript, speaker_name, to_editable
from .verify import DECISION, KINDS, TASK, UNCHECKED, ItemOfMinutes, Source

PROOF = (
    "O trecho prova que aquilo foi dito, não que virou decisão. A IA pode entender errado e pode "
    "deixar itens de fora: confira a ata com a transcrição."
)
_SHORT = 300  # caracteres do trecho na lista; por inteiro, na fala de origem
_FIT = 500  # acima disso, medir cada linha travaria a tela
_ORDER = {kind: position for position, kind in enumerate(KINDS)}


def _table(name: str) -> QTableWidget:
    table = QTableWidget(0, 2)
    table.setAccessibleName(name)
    table.setHorizontalHeaderLabels(["Horário", "Item, responsável e trecho"])
    table.verticalHeader().hide()
    table.setWordWrap(True)
    table.setTabKeyNavigation(False)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    header = table.horizontalHeader()
    header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
    header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
    table.setColumnWidth(0, 130)
    return table


def _read_only(name: str, height: int) -> QPlainTextEdit:
    box = QPlainTextEdit()
    box.setReadOnly(True)
    box.setTabChangesFocus(True)
    box.setAccessibleName(name)
    box.setMinimumHeight(height)
    return box


def _when(item: ItemOfMinutes) -> str:
    if not item.proven:
        return UNCHECKED
    return f"{NO_TIME}, fala {item.proof.line}" if item.proof.when == NO_TIME else item.proof.when


def _describe(item: ItemOfMinutes) -> str:
    lines = [item.text]
    people = []
    if item.kind == TASK or item.owner != NO_SPEAKER:
        people.append(f"Responsável: {item.owner}")
    if item.due:
        people.append(f"Prazo: {item.due}")
    if people:
        lines.append(". ".join(people))
    quote = item.proof.quote or "nenhum"
    if len(quote) > _SHORT:
        quote = quote[:_SHORT] + "…"
    lines.append(f"{'Trecho' if item.proven else 'Trecho alegado pela IA'}: “{quote}”")
    lines += [f"Atenção: {note}" for note in item.warnings]
    return "\n".join(lines)


class ResultView(QWidget):
    changed = Signal()  # o usuário corrigiu, excluiu ou repôs um item

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.minutes: Minutes | None = None
        self.transcript: Transcript | None = None
        self.edits: dict[str, Edit] = {}
        self._source: Source | None = None
        self._pairs: dict[str, ItemOfMinutes] = {}  # como a IA e a conferência deixaram
        self._selected = ""
        self._filling = False

        self.alert = StatusLabel()
        self.notes = StatusLabel()
        self.summaries = _read_only("Resumo por parte", 90)
        self.summaries.setMaximumHeight(140)
        self.table = _table("Decisões, tarefas e pendências com trecho")
        self.table.setMinimumHeight(260)
        self.nothing = muted("")
        self.unproven_title = subtitle(NO_PROOF)
        self.unproven_note = muted(
            "A IA afirmou o que segue, mas a prova não foi encontrada na transcrição."
        )
        self.unproven = _table("Itens sem trecho que comprove")
        self.unproven.setMinimumHeight(150)
        self._tables = (self.table, self.unproven)
        for table in self._tables:
            table.itemSelectionChanged.connect(lambda table=table: self._chosen(table))

        self.where = StatusLabel()
        self.speech = _read_only("Transcrição, na fala de onde o item saiu", 150)
        self.text = QPlainTextEdit()
        self.text.setAccessibleName("Texto do item")
        self.text.setTabChangesFocus(True)
        self.text.setFixedHeight(64)
        self.owner = QLineEdit()
        self.owner.setAccessibleName("Responsável")
        self.owner.setPlaceholderText(NO_SPEAKER)
        self.due = QLineEdit()
        self.due.setAccessibleName("Prazo")
        self.due.setPlaceholderText("sem prazo")
        form = QFormLayout()
        form.addRow("Texto", self.text)
        form.addRow("Responsável", self.owner)
        form.addRow("Prazo", self.due)
        self.text.textChanged.connect(self._edited)
        self.owner.textChanged.connect(self._edited)
        self.due.textChanged.connect(self._edited)
        self.undo_button = button("Voltar ao texto da IA")
        self.undo_button.clicked.connect(self.undo)
        self.remove_button = button("Excluir item")
        self.remove_button.clicked.connect(self.remove)
        self.restore_button = button("")
        self.restore_button.clicked.connect(self.restore)
        self.detail = QWidget()
        detail = QVBoxLayout(self.detail)
        detail.setContentsMargins(0, 0, 0, 0)
        detail.addWidget(subtitle("Fala de onde o item saiu"))
        detail.addWidget(self.where)
        detail.addWidget(self.speech)
        detail.addWidget(subtitle("Corrigir o item"))
        detail.addWidget(muted("A correção é sua e não passa pela IA. O trecho original continua."))
        detail.addLayout(form)
        detail.addLayout(row(self.undo_button, self.remove_button))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        for widget in (self.alert, muted(PROOF), self.notes, subtitle("Resumo por parte")):
            layout.addWidget(widget)
        layout.addWidget(self.summaries)
        layout.addWidget(subtitle("Decisões, tarefas e pendências"))
        layout.addWidget(muted("Escolha um item para ver a fala e o horário de onde ele saiu."))
        for widget in (self.nothing, self.table, self.unproven_title, self.unproven_note):
            layout.addWidget(widget)
        layout.addWidget(self.unproven)
        layout.addLayout(row(self.restore_button))
        layout.addWidget(self.detail)

        self._fit_timer = QTimer(self)
        self._fit_timer.setSingleShot(True)
        self._fit_timer.setInterval(50)
        self._fit_timer.timeout.connect(self._fit)

    # -- conteúdo --------------------------------------------------------------
    def show_minutes(
        self, minutes: Minutes, transcript: Transcript, edits: Mapping[str, Edit]
    ) -> None:
        """Mostra a ata e aplica de novo as mudanças; o item escolhido continua escolhido."""
        self.minutes, self.edits = minutes, dict(edits)
        if transcript is not self.transcript:
            self.transcript, self._source = transcript, Source(transcript)
            self.speech.setPlainText(to_editable(transcript))
        self._pairs = dict(keyed(minutes.items))
        received, total = len(minutes.summaries), len(minutes.summaries) + len(minutes.missing)
        self.alert.show_message(
            f"Ata incompleta: {received} de {total} partes da reunião." if minutes.missing else "",
            "error",
        )
        notes = [*transcript.warnings, *minutes.warnings]
        if gone := lost(minutes.items, self.edits):
            notes.append(f"Correções suas em itens que não existem mais: {'; '.join(gone)}")
        self.notes.show_message("\n".join(notes), "warn")
        rows = []
        for part in minutes.summaries:
            rows.append(f"{part.label}: {part.text or 'sem resumo'}")
            rows += [f"  Atenção: {note}" for note in part.warnings]
        self.summaries.setPlainText("\n".join(rows))
        self._fill()

    def clear(self) -> None:
        self.show_minutes(Minutes((), (), ()), Transcript((), "", ""), {})
        self.minutes = None

    def result(self) -> Minutes | None:
        """A ata como o usuário a deixou."""
        if self.minutes is None:
            return None
        return replace(self.minutes, items=kept(self.minutes.items, self.edits))

    def _current(self, key: str) -> ItemOfMinutes:
        return apply(self._pairs[key], self.edits.get(key))

    def _is_removed(self, key: str) -> bool:
        return key in self.edits and self.edits[key].removed

    def _fill(self) -> None:
        shown = [key for key in self._pairs if not self._is_removed(key)]
        proven = [key for key in shown if self._pairs[key].proven]
        proven.sort(key=lambda key: _ORDER[self._pairs[key].kind])  # estável: mantém o horário
        others = [key for key in shown if not self._pairs[key].proven]
        self._filling = True
        for table, keys in zip(self._tables, (proven, others), strict=True):
            table.setUpdatesEnabled(False)
            table.clearSelection()
            table.setRowCount(len(keys))
            for index, key in enumerate(keys):
                for column in (0, 1):
                    cell = QTableWidgetItem()
                    cell.setTextAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
                    cell.setData(Qt.ItemDataRole.UserRole, key)
                    table.setItem(index, column, cell)
                self._write(table, index, self._current(key))
            table.setUpdatesEnabled(True)
        self._filling = False
        self.table.setVisible(bool(proven))
        partial = self.minutes is not None and self.minutes.missing
        self.nothing.setText("Nada nas partes recebidas." if partial else "Nada registrado.")
        self.nothing.setVisible(not proven)
        for widget in (self.unproven_title, self.unproven_note, self.unproven):
            widget.setVisible(bool(others))
        count = sum(self._is_removed(key) for key in self._pairs)
        self.restore_button.setText(f"Repor os itens excluídos ({count})")
        self.restore_button.setVisible(bool(count))
        self._fit()
        self._select(self._selected if self._selected in shown else "")

    @staticmethod
    def _write(table: QTableWidget, index: int, item: ItemOfMinutes) -> None:
        table.item(index, 0).setText(f"{_when(item)}\n{KIND_NAMES[item.kind].capitalize()}")
        table.item(index, 1).setText(_describe(item))
        font = table.item(index, 0).font()
        font.setBold(item.kind == DECISION)
        table.item(index, 0).setFont(font)

    def _fit(self) -> None:
        for table in self._tables:
            if table.rowCount() <= _FIT:
                table.resizeRowsToContents()
            else:
                height = table.fontMetrics().lineSpacing() * 5 + 8
                for index in range(table.rowCount()):
                    table.setRowHeight(index, height)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_timer.start()

    # -- ir à fala -------------------------------------------------------------
    def _chosen(self, table: QTableWidget) -> None:
        if self._filling or not table.selectedItems():
            return
        self._select(table.selectedItems()[0].data(Qt.ItemDataRole.UserRole))

    def _find(self, key: str) -> tuple[QTableWidget, int] | None:
        for table in self._tables:
            for index in range(table.rowCount()):
                if table.item(index, 0).data(Qt.ItemDataRole.UserRole) == key:
                    return table, index
        return None

    def _select(self, key: str) -> None:
        self._selected = key
        self.detail.setVisible(bool(key))
        self._filling = True
        try:
            found = self._find(key) if key else None
            for table in self._tables:
                if found is None or table is not found[0]:
                    table.clearSelection()
            if found:
                found[0].selectRow(found[1])
            if key:
                edit = self.edits.get(key) or edit_of(self._pairs[key])
                self.text.setPlainText(edit.text)
                self.owner.setText(edit.owner)
                self.due.setText(edit.due)
                self.undo_button.setEnabled(is_edited(self._current(key)))
        finally:
            self._filling = False
        if key:
            self._go_to_speech(self._pairs[key])

    def _go_to_speech(self, item: ItemOfMinutes) -> None:
        """Leva à fala e destaca o trecho, pela posição que a conferência achou."""
        proof = item.proof
        self.speech.setExtraSelections([])
        self.speech.setVisible(item.proven)
        if not item.proven:
            self.where.show_message(
                "Não conferido: o trecho que a IA alegou não foi encontrado na transcrição, e por "
                "isso não há fala nem horário para mostrar.",
                "warn",
            )
            return
        line = self.transcript.lines[proof.line - 1]
        place = f"Fala {proof.line}, {proof.when}"
        if proof.last_line > proof.line:
            place = f"Falas {proof.line} a {proof.last_line}, a partir de {proof.when}"
        if self.transcript.speakers_confirmed:
            place += f", {speaker_name(line)}"
        self.where.show_message(place)
        palette = theme.current()
        mark = QTextCharFormat()
        mark.setBackground(QColor(palette.accent))
        mark.setForeground(QColor(palette.accent_text))
        selections = []
        for number in range(proof.line, proof.last_line + 1):
            start, end = self._source.span(number, number)
            first, last = max(start, proof.start), min(end, proof.end)
            if first >= last:
                continue
            block = self.speech.document().findBlockByNumber(number - 1)
            text = block.text()
            offset = len(text) - (end - start)  # horário e pessoa vêm antes da fala
            selection = QTextEdit.ExtraSelection()
            selection.format = mark
            selection.cursor = QTextCursor(block)
            begin = block.position() + _units(text[: offset + first - start])
            selection.cursor.setPosition(begin)
            stop = block.position() + _units(text[: offset + last - start])
            selection.cursor.setPosition(stop, QTextCursor.MoveMode.KeepAnchor)
            selections.append(selection)
        if selections:
            cursor = QTextCursor(selections[0].cursor)
            cursor.setPosition(cursor.selectionStart())
            self.speech.setTextCursor(cursor)
            self.speech.centerCursor()
        self.speech.setExtraSelections(selections)

    def highlighted(self) -> str:
        """O trecho em destaque, como está na transcrição."""
        return " ".join(s.cursor.selectedText() for s in self.speech.extraSelections())

    # -- correção --------------------------------------------------------------
    def _edited(self) -> None:
        if self._filling or not self._selected:
            return
        key = self._selected
        edit = Edit(self.text.toPlainText(), self.owner.text(), self.due.text())
        if apply(self._pairs[key], edit) is self._pairs[key]:
            self.edits.pop(key, None)
        else:
            self.edits[key] = edit
        item = self._current(key)
        table, index = self._find(key)
        self._write(table, index, item)
        if table.rowCount() <= _FIT:
            table.resizeRowToContents(index)
        self.undo_button.setEnabled(is_edited(item))
        self.changed.emit()

    def undo(self) -> None:
        if self._selected and self.edits.pop(self._selected, None) is not None:
            self._fill()
            self.changed.emit()

    def remove(self) -> None:
        if not self._selected:
            return
        edit = self.edits.get(self._selected) or edit_of(self._pairs[self._selected])
        self.edits[self._selected] = replace(edit, removed=True)
        self._fill()
        self.changed.emit()

    def restore(self) -> None:
        for key, edit in list(self.edits.items()):
            if edit.removed and key in self._pairs:
                self.edits[key] = back = replace(edit, removed=False)
                if apply(self._pairs[key], back) is self._pairs[key]:
                    del self.edits[key]
        self._fill()
        self.changed.emit()


def _units(text: str) -> int:
    """Posição no Qt, que conta um emoji como dois."""
    return len(text.encode("utf-16-le", "surrogatepass")) // 2
