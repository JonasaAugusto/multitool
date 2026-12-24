"""Tela do extrator de tarefas."""

from __future__ import annotations

import time
from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QPalette, QTextCursor
from PySide6.QtWidgets import (
    QComboBox,
    QHeaderView,
    QLineEdit,
    QPlainTextEdit,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
)

from featherbox_kit.ai import AIError, require_key
from featherbox_kit.qt.ai_panel import AIPanel
from featherbox_kit.qt.widgets import (
    Card,
    SaveButton,
    StatusLabel,
    ToolPage,
    button,
    muted,
    plain_tip,
)
from featherbox_kit.qt.widgets import row as in_row

from . import ics, logic, rows

PRIVACY = (
    "A mensagem e a data de referência saem deste computador e vão para a API da DeepSeek só "
    "depois de você ver o texto exato e clicar em Enviar agora."
)
_COLUMNS = ("Tarefa", "Prioridade", "Prazo", "Responsável", "Detalhes", "Conferir")
_FIELDS = ("title", "priority", "due", "owner", "details")
_CHECK = len(_FIELDS)


class TaskExtractorPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self._rows: list[rows.Row] = []
        self._shown: list[int] = []  # posição em _rows de cada linha da tabela
        self._request: logic.Request | None = None  # o que gerou a tabela
        self._received: dict[int, logic.Reply] = {}  # as respostas que já estão nela
        self._sent: tuple[logic.Request, dict[int, logic.Reply]] | None = None
        self.body.addWidget(self._build_source())
        self.body.addWidget(self._build_result())
        self.body.addStretch(1)
        self._show(logic.Extraction())

    def _build_source(self) -> Card:
        card = Card("Mensagem")
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("Cole aqui o e-mail, a conversa ou o briefing")
        self.text.setAccessibleName("Mensagem")
        self.text.setTabChangesFocus(True)
        self.text.setMinimumHeight(170)
        card.body.addWidget(self.text)
        self._default_date = f"{date.today():%d/%m/%Y}"
        self.reference = QLineEdit(self._default_date)
        self.reference.setAccessibleName("Data de referência")
        self.reference.setMaximumWidth(130)
        note = muted("Data de referência: “sexta” e “amanhã” são contados a partir dela.")
        card.body.addLayout(in_row(self.reference, note))
        self.ai = AIPanel(self.ctx, PRIVACY, "Extrair tarefas", maskable=True)
        self.ai.run_button.clicked.connect(self.extract)
        self.ai.cancel_button.clicked.connect(self._keep_received)
        card.body.addWidget(self.ai)
        self.text.textChanged.connect(self._message_changed)
        self.reference.textChanged.connect(self.ai.withdraw)
        return card

    def _build_result(self) -> Card:
        card = Card("Tarefas")
        self.notice = StatusLabel()
        card.body.addWidget(self.notice)
        self.resume_button = button("Pedir o que faltou")
        self.resume_button.clicked.connect(self.resume)
        card.body.addLayout(in_row(self.resume_button))
        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        self.table.setAccessibleName("Tarefas encontradas")
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setMinimumSectionSize(90)  # em tela estreita, rola em vez de espremer
        for column in (0, 4, _CHECK):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        self.table.setWordWrap(True)
        self.table.setMinimumHeight(260)
        self.table.itemChanged.connect(self._edited)
        self.table.currentCellChanged.connect(lambda *_: self._show_source())
        card.body.addWidget(self.table)
        self.source = muted("")
        self.checked_button = button("Já conferi esta tarefa")
        self.checked_button.clicked.connect(self.mark_checked)
        card.body.addWidget(self.source)
        self.add_button = button("Adicionar tarefa")
        self.add_button.clicked.connect(self.add_task)
        self.delete_button = button("Excluir")
        self.delete_button.clicked.connect(self.delete_task)
        self.restore_button = button("Desfazer exclusões")
        self.restore_button.clicked.connect(self.restore_tasks)
        card.body.addLayout(in_row(self.checked_button, self.add_button, self.delete_button))
        card.body.addLayout(in_row(self.restore_button))
        self.help = muted("")
        self.questions = muted("")
        for label in (self.source, self.help, self.questions):
            label.setTextFormat(Qt.TextFormat.PlainText)
        card.body.addWidget(self.help)
        card.body.addWidget(self.questions)
        self.copy_button = button("Copiar lista")
        self.copy_button.clicked.connect(self.copy)
        self.format = QComboBox()
        self.format.setAccessibleName("Formato do arquivo")
        for value, label in ics.FORMATS.items():
            self.format.addItem(label, value)
        self.format.currentIndexChanged.connect(self._format_changed)
        self.export_button = button("Gerar arquivo", icon="file")
        self.export_button.clicked.connect(self.export_file)
        self.save_button = SaveButton(self.ctx)
        self.save_button.saved.connect(
            lambda path: self.status.show_message(f"Salvo em {path}", "ok")
        )
        card.body.addLayout(
            in_row(self.copy_button, self.format, self.export_button, self.save_button)
        )
        self.reimport_note = muted(ics.REIMPORT_NOTE)
        self.reimport_note.hide()
        card.body.addWidget(self.reimport_note)
        self.status = StatusLabel()
        card.body.addWidget(self.status)
        card.body.addWidget(muted(self.ctx.unsaved_note))
        return card

    def apply_params(self, params: dict[str, Any]) -> None:
        """Só preenche os campos: o envio continua dependendo do clique."""
        if isinstance(params.get("texto"), str):
            self.text.setPlainText(params["texto"])
        index = self.format.findData(params.get("formato"))
        if index >= 0:
            self.format.setCurrentIndex(index)

    # -- pedido ----------------------------------------------------------------
    def extract(self) -> None:
        """Mostra o que sairia; quem envia é o Enviar agora."""
        if self.reference.text() == self._default_date:  # a tela pode ter ficado aberta desde ontem
            self._default_date = f"{date.today():%d/%m/%Y}"
            self.reference.setText(self._default_date)
        today = logic.due_date(self.reference.text())
        try:
            if today is None:
                raise logic.TaskError("Data de referência inválida: use DD/MM/AAAA.")
            request = logic.prepare(self.text.toPlainText(), today, personal=self.ai.mask_personal)
            require_key(self.ctx.ai)
        except (logic.TaskError, AIError) as error:
            self.ai.status.show_message(str(error), "error")
            return
        self._propose(request, {})

    def resume(self) -> None:
        """Mostra só as partes que ficaram sem resposta, para enviar de novo."""
        if self._request is not None:
            self._propose(self._request, self._received)

    def _propose(self, request: logic.Request, received: dict[int, logic.Reply]) -> None:
        model = self.ctx.ai_model

        async def send() -> logic.Extraction:
            self._sent = request, received
            return await logic.extract(
                self.ctx.ai, model, request, received=received, on_progress=self.ai.show_progress
            )

        self.ai.propose(request.sending(skip=received), send, self._done, model=model)

    def _done(self, extraction: logic.Extraction) -> None:
        self.ai.show_usage(extraction.usage, extraction.model)
        self._receive(extraction)
        tasks = [self._rows[index].task for index in self._shown]
        count, doubts = len(tasks), sum(bool(task.issues) for task in tasks)
        if extraction.missing:
            self.ai.status.show_message(f"Lista incompleta: {count} tarefa(s) até aqui.", "warn")
        elif not count:
            self.ai.status.show_message("Nenhuma tarefa encontrada nessa mensagem.")
        elif doubts:
            self.ai.status.show_message(
                f"{count} tarefa(s) encontrada(s), {doubts} para conferir.", "warn"
            )
        else:
            self.ai.status.show_message(f"{count} tarefa(s) encontrada(s).", "ok")

    def _keep_received(self) -> None:
        """Cancelou no meio de um texto longo: as partes que já chegaram foram pagas."""
        if self._sent is not None and self._sent[1]:
            self._receive(logic.collect(*self._sent))

    def _receive(self, extraction: logic.Extraction) -> None:
        """Mensagem nova troca a lista; o que faltava da mesma entra no meio do que já está nela."""
        request, received = self._sent
        self.table.setCurrentCell(-1, -1)  # grava a célula que estiver sendo editada
        if request is self._request:
            self._rows, extraction = rows.complete(self._rows, request, received, extraction.errors)
        else:
            self._rows = rows.start(extraction)
        self._request, self._received = request, received
        self._show(extraction)

    # -- tabela ----------------------------------------------------------------
    def _show(self, extraction: logic.Extraction) -> None:
        self._fill_table()
        self.notice.show_message("\n".join(extraction.warnings), "warn")
        self.notice.setVisible(bool(extraction.warnings))
        self.resume_button.setVisible(bool(extraction.missing))
        text = "\n".join(f"• {question}" for question in extraction.questions)
        self.questions.setText(f"Pontos a confirmar:\n{text}" if text else "")
        self.questions.setVisible(bool(text))
        help_text = "Dê dois cliques para editar. Desmarque o que não quiser copiar ou exportar."
        if self._request is not None:
            help_text += f"\nData de referência dos prazos: {logic.day(self._request.today)}."
        self.help.setText(help_text)
        self.status.clear()

    def _fill_table(self) -> None:
        self._shown = [index for index, row in enumerate(self._rows) if not row.deleted]
        self.table.blockSignals(True)
        self.table.setCurrentCell(-1, -1)
        self.table.setRowCount(len(self._shown))
        for line, index in enumerate(self._shown):
            for column in range(len(_COLUMNS)):
                item = QTableWidgetItem()
                if column == 0:
                    item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    checked = self._rows[index].checked
                    item.setCheckState(
                        Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
                    )
                elif column == _CHECK:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.table.setItem(line, column, item)
            self._fill(line)
        self.table.blockSignals(False)
        self.table.resizeRowsToContents()
        for widget in (self.copy_button, self.export_button):
            widget.setEnabled(bool(self._shown))
        self._show_source()
        self._invalidate_file()

    def _fill(self, line: int) -> None:
        task = self._rows[self._shown[line]].task
        values = [getattr(task, name) for name in _FIELDS]
        for column, value in enumerate((*values, "; ".join(task.issues))):
            item = self.table.item(line, column)
            item.setText(value)
            item.setToolTip(plain_tip(value))

    def _edited(self, item: QTableWidgetItem) -> None:
        line, column = item.row(), item.column()
        if column < len(_FIELDS) and self._request is not None:
            row = self._rows[self._shown[line]]
            task = logic.edit(row.task, _FIELDS[column], item.text(), self._request.today)
            checked = self.table.item(line, 0).checkState() == Qt.CheckState.Checked
            self._replace(line, replace(row, task=task, checked=checked))
        self._invalidate_file()

    def _replace(self, line: int, row: rows.Row) -> None:
        self._rows[self._shown[line]] = row
        self.table.blockSignals(True)
        self._fill(line)
        self.table.blockSignals(False)
        self.table.resizeRowToContents(line)
        self._show_source()

    def _selected(self) -> rows.Row | None:
        line = self.table.currentRow()
        return self._rows[self._shown[line]] if 0 <= line < len(self._shown) else None

    def mark_checked(self) -> None:
        if row := self._selected():
            self._replace(self.table.currentRow(), replace(row, task=logic.confirm(row.task)))
            self._invalidate_file()

    def add_task(self) -> None:
        self.table.setCurrentCell(-1, -1)  # grava a célula que estiver sendo editada
        self._rows.append(rows.new_row())
        self._fill_table()
        last = self.table.rowCount() - 1
        self.table.setCurrentCell(last, 0)
        self.table.setFocus()
        self.table.editItem(self.table.item(last, 0))

    def delete_task(self) -> None:
        line = self.table.currentRow()
        if self._selected():
            index = self._shown[line]
            self.table.setCurrentCell(-1, -1)
            self._rows[index] = replace(self._rows[index], deleted=True)
            self._fill_table()
            self.table.setCurrentCell(min(line, self.table.rowCount() - 1), 0)

    def restore_tasks(self) -> None:
        self.table.setCurrentCell(-1, -1)
        self._rows = [replace(row, deleted=False) for row in self._rows]
        self._fill_table()

    def _show_source(self) -> None:
        """Mostra e destaca o trecho da tarefa selecionada, se a mensagem ainda for a mesma."""
        selected = self._selected()
        task = selected.task if selected else None
        self.checked_button.setEnabled(bool(task and task.issues))
        self.text.setExtraSelections([])
        if task is None:
            text = "Selecione uma tarefa para ver de onde ela saiu." if self._shown else ""
        elif selected.original is None:
            text = "Tarefa criada por você."
        elif task.source:
            text = f"Trecho da mensagem: “{task.source}”"
        else:
            text = "Origem não conferida: a IA não indicou um trecho que esteja na mensagem."
        if task and task.issues:
            text += f"\nConferir: {'; '.join(task.issues)}."
        self.source.setText(text)
        self.source.setVisible(bool(text))
        self.checked_button.setVisible(bool(self._shown))
        self.delete_button.setEnabled(task is not None)
        self.delete_button.setVisible(bool(self._shown))
        self.add_button.setVisible(self._request is not None)
        self.restore_button.setVisible(any(row.deleted for row in self._rows))
        message = self.text.toPlainText()
        if task and task.span and self._request and message == self._request.text:
            self._highlight(message, *task.span)

    def _highlight(self, message: str, start: int, end: int) -> None:
        mark = QTextEdit.ExtraSelection()
        mark.cursor = self.text.textCursor()
        # O Qt conta em UTF-16: um emoji ocupa duas posições.
        first, last = (len(message[:at].encode("utf-16-le")) // 2 for at in (start, end))
        mark.cursor.setPosition(first)
        self.text.setTextCursor(mark.cursor)
        self.text.centerCursor()
        mark.cursor.setPosition(last, QTextCursor.MoveMode.KeepAnchor)
        mark.format.setBackground(self.palette().brush(QPalette.ColorRole.Highlight))
        mark.format.setForeground(self.palette().brush(QPalette.ColorRole.HighlightedText))
        self.text.setExtraSelections([mark])

    def _message_changed(self) -> None:
        self.text.setExtraSelections([])
        self.ai.withdraw()

    def selected_tasks(self) -> list[logic.Task]:
        """Tarefas marcadas, já com as edições feitas na tabela."""
        return [row.task for row in self._rows if row.checked and not row.deleted]

    # -- saída -----------------------------------------------------------------
    def copy(self) -> None:
        text = logic.to_markdown(self.selected_tasks())
        if not text:
            self.status.show_message("Marque ao menos uma tarefa.", "warn")
            return
        QGuiApplication.clipboard().setText(text)
        self.status.show_message("Lista copiada.", "ok")

    def export_file(self) -> None:
        fmt = self.format.currentData()
        tasks = self.selected_tasks()
        left_out: tuple[logic.Task, ...] = ()
        try:
            if fmt == "ics" and tasks:
                data, left_out = ics.to_ics(tasks, now=datetime.now(UTC))
            else:
                data = logic.export(tasks, fmt)
        except logic.TaskError as error:
            self.status.show_message(str(error), "error")
            return
        name = f"tarefas-{time.strftime('%Y%m%d-%H%M%S')}.{fmt}"
        self.save_button.set_artifact(self.ctx.files.create(name, data))
        message = "Arquivo gerado (ainda não salvo)."
        if fmt == "ics":
            message += f" {ics.report(tasks, left_out)}"
        self.status.show_message(message, "warn" if left_out else "")

    def _format_changed(self) -> None:
        self.reimport_note.setVisible(self.format.currentData() == "ics")
        self._invalidate_file()

    def _invalidate_file(self) -> None:
        """O arquivo gerado antes não reflete mais a tela."""
        self.save_button.set_artifact(None)

    def shutdown(self) -> None:
        self.ai.shutdown()


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    from .cli import deepseek_client

    context = StandaloneContext("task_extractor", ai=deepseek_client())
    raise SystemExit(run_page(TaskExtractorPage, context, title="Extrator de tarefas"))
