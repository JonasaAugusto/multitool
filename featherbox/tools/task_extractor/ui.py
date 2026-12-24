"""Tela do extrator de tarefas."""

from __future__ import annotations

import time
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
from featherbox_kit.qt.widgets import Card, SaveButton, StatusLabel, ToolPage, button, muted, row

from . import ics, logic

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
        self._tasks: list[logic.Task] = []
        self._request: logic.Request | None = None  # o que gerou a tabela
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
        card.body.addLayout(row(self.reference, note))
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
        self.resume_button = button("Pedir o que faltou (refaz a tabela)")
        self.resume_button.clicked.connect(self.resume)
        card.body.addLayout(row(self.resume_button))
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
        card.body.addLayout(row(self.checked_button))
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
            row(self.copy_button, self.format, self.export_button, self.save_button)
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
        if self._sent is not None:
            self._propose(*self._sent)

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
        self._request = self._sent[0]
        self._show(extraction)
        count = len(extraction.tasks)
        doubts = sum(bool(task.issues) for task in extraction.tasks)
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
            self._request, received = self._sent
            self._show(logic.collect(self._request, received))

    # -- tabela ----------------------------------------------------------------
    def _show(self, extraction: logic.Extraction) -> None:
        self._tasks = list(extraction.tasks)
        self.table.blockSignals(True)
        self.table.setCurrentCell(-1, -1)
        self.table.setRowCount(len(self._tasks))
        for index in range(len(self._tasks)):
            for column in range(len(_COLUMNS)):
                item = QTableWidgetItem()
                if column == 0:
                    item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    item.setCheckState(Qt.CheckState.Checked)
                elif column == _CHECK:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.table.setItem(index, column, item)
            self._fill(index)
        self.table.blockSignals(False)
        self.table.resizeRowsToContents()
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
        for widget in (self.copy_button, self.export_button):
            widget.setEnabled(bool(self._tasks))
        self.status.clear()
        self._show_source()
        self._invalidate_file()

    def _fill(self, index: int) -> None:
        task = self._tasks[index]
        values = [getattr(task, name) for name in _FIELDS]
        for column, value in enumerate((*values, "; ".join(task.issues))):
            item = self.table.item(index, column)
            item.setText(value)
            item.setToolTip(value)

    def _edited(self, item: QTableWidgetItem) -> None:
        index, column = item.row(), item.column()
        if column < len(_FIELDS) and self._request is not None:
            task = self._tasks[index]
            changed = logic.edit(task, _FIELDS[column], item.text(), self._request.today)
            self._replace(index, changed)
        self._invalidate_file()

    def _replace(self, index: int, task: logic.Task) -> None:
        self._tasks[index] = task
        self.table.blockSignals(True)
        self._fill(index)
        self.table.blockSignals(False)
        self.table.resizeRowToContents(index)
        self._show_source()

    def mark_checked(self) -> None:
        index = self.table.currentRow()
        if index >= 0:
            self._replace(index, logic.confirm(self._tasks[index]))
            self._invalidate_file()

    def _show_source(self) -> None:
        """Mostra e destaca o trecho da tarefa selecionada, se a mensagem ainda for a mesma."""
        index = self.table.currentRow()
        task = self._tasks[index] if 0 <= index < len(self._tasks) else None
        self.checked_button.setEnabled(bool(task and task.issues))
        self.text.setExtraSelections([])
        if task is None:
            text = "Selecione uma tarefa para ver de onde ela saiu." if self._tasks else ""
        elif task.source:
            text = f"Trecho da mensagem: “{task.source}”"
        else:
            text = "Origem não conferida: a IA não indicou um trecho que esteja na mensagem."
        if task and task.issues:
            text += f"\nConferir: {'; '.join(task.issues)}."
        self.source.setText(text)
        self.source.setVisible(bool(text))
        self.checked_button.setVisible(bool(self._tasks))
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
        checked = Qt.CheckState.Checked
        return [
            task
            for index, task in enumerate(self._tasks)
            if self.table.item(index, 0).checkState() == checked
        ]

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
