"""Tela do extrator de tarefas."""

from __future__ import annotations

import time
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QComboBox, QHeaderView, QPlainTextEdit, QTableWidget, QTableWidgetItem

from featherbox_kit.ai import AIError, require_key
from featherbox_kit.qt.widgets import Card, SaveButton, StatusLabel, ToolPage, button, muted, row

from . import logic

NOTICE = (
    "Ao clicar em Extrair tarefas, a mensagem colada sai deste computador e vai para a API da "
    "DeepSeek. Remova senhas, documentos e dados que não possam ser compartilhados."
)
NO_KEY = "Informe sua chave da DeepSeek em Configurações (ou DEEPSEEK_API_KEY no .env)."
_COLUMNS = ("Tarefa", "Prioridade", "Prazo", "Responsável", "Detalhes")


class TaskExtractorPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.task = None

        source = Card("Mensagem")
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("Cole aqui o e-mail, a conversa ou o briefing")
        self.text.setTabChangesFocus(True)
        self.text.setMinimumHeight(170)
        source.body.addWidget(self.text)
        source.body.addWidget(muted(NOTICE))
        self.run_button = button("Extrair tarefas", "primary", "sparkles")
        self.run_button.clicked.connect(self.extract)
        self.cancel_button = button("Cancelar", icon="stop")
        self.cancel_button.clicked.connect(self.cancel)
        self.cancel_button.setEnabled(False)
        source.body.addLayout(row(self.run_button, self.cancel_button))
        self.status = StatusLabel()
        source.body.addWidget(self.status)
        self.body.addWidget(source)

        result = Card("Tarefas")
        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.table.setWordWrap(True)
        self.table.setMinimumHeight(260)
        self.table.itemChanged.connect(lambda _: self._invalidate_file())
        result.body.addWidget(self.table)
        result.body.addWidget(
            muted("Dê dois cliques para editar. Desmarque o que não quiser copiar ou exportar.")
        )
        self.questions = muted("")
        self.questions.hide()
        result.body.addWidget(self.questions)
        self.copy_button = button("Copiar lista")
        self.copy_button.clicked.connect(self.copy)
        self.format = QComboBox()
        for value, label in logic.FORMATS.items():
            self.format.addItem(label, value)
        self.format.currentIndexChanged.connect(lambda _: self._invalidate_file())
        self.export_button = button("Gerar arquivo", icon="file")
        self.export_button.clicked.connect(self.export_file)
        self.save_button = SaveButton(ctx)
        self.save_button.saved.connect(
            lambda path: self.status.show_message(f"Salvo em {path}", "ok")
        )
        result.body.addLayout(
            row(self.copy_button, self.format, self.export_button, self.save_button)
        )
        result.body.addWidget(muted("Se não salvar, o arquivo fica na Lixeira até expirar."))
        self.body.addWidget(result)
        self.body.addStretch(1)
        self._show(logic.Extraction())

    def apply_params(self, params: dict[str, Any]) -> None:
        """Só preenche os campos: o envio continua dependendo do clique."""
        if isinstance(params.get("texto"), str):
            self.text.setPlainText(params["texto"])
        index = self.format.findData(params.get("formato"))
        if index >= 0:
            self.format.setCurrentIndex(index)

    def extract(self) -> None:
        if self.task is not None and not self.task.done():
            return
        try:
            messages = logic.build_messages(self.text.toPlainText())
            client = self.ctx.ai
            require_key(client, NO_KEY)
        except (logic.TaskError, AIError) as error:
            self.status.show_message(str(error), "error")
            return
        self._show(logic.Extraction())
        self._set_busy(True)
        self.status.show_message("Lendo a mensagem com a DeepSeek…", "busy")
        self.task = self.ctx.run_async(
            logic.extract(client, self.ctx.ai_model, messages), self._done, self._failed
        )

    def _done(self, extraction: logic.Extraction) -> None:
        self._set_busy(False)
        self._show(extraction)
        if extraction.tasks:
            self.status.show_message(f"{len(extraction.tasks)} tarefa(s) encontrada(s).", "ok")
        else:
            self.status.show_message("Nenhuma tarefa encontrada nessa mensagem.")

    def _show(self, extraction: logic.Extraction) -> None:
        self.table.blockSignals(True)
        self.table.setRowCount(len(extraction.tasks))
        for index, task in enumerate(extraction.tasks):
            values = (task.title, task.priority, task.due, task.owner, task.details)
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                if column == 0:
                    item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    item.setCheckState(Qt.CheckState.Checked)
                self.table.setItem(index, column, item)
        self.table.blockSignals(False)
        text = "\n".join(f"• {question}" for question in extraction.questions)
        self.questions.setText(f"Pontos a confirmar:\n{text}" if text else "")
        self.questions.setVisible(bool(text))
        for widget in (self.copy_button, self.export_button):
            widget.setEnabled(bool(extraction.tasks))
        self._invalidate_file()

    def selected_tasks(self) -> list[logic.Task]:
        """Tarefas marcadas, já com as edições feitas na tabela."""
        result = []
        for index in range(self.table.rowCount()):
            cells = [self.table.item(index, column).text().strip() for column in range(5)]
            if self.table.item(index, 0).checkState() != Qt.CheckState.Checked or not cells[0]:
                continue
            title, priority, due, owner, details = cells
            result.append(
                logic.Task(title, logic.normalize_priority(priority), due, owner, details)
            )
        return result

    def copy(self) -> None:
        text = logic.to_markdown(self.selected_tasks())
        if not text:
            self.status.show_message("Marque ao menos uma tarefa.", "warn")
            return
        QGuiApplication.clipboard().setText(text)
        self.status.show_message("Lista copiada.", "ok")

    def export_file(self) -> None:
        fmt = self.format.currentData()
        try:
            data = logic.export(self.selected_tasks(), fmt)
        except logic.TaskError as error:
            self.status.show_message(str(error), "error")
            return
        name = f"tarefas-{time.strftime('%Y%m%d-%H%M%S')}.{fmt}"
        self.save_button.set_artifact(self.ctx.files.create(name, data))
        self.status.show_message("Arquivo gerado (ainda não salvo).")

    def _invalidate_file(self) -> None:
        """O arquivo gerado antes não reflete mais a tela."""
        self.save_button.set_artifact(None)

    def _failed(self, error: Exception) -> None:
        self._set_busy(False)
        if isinstance(error, logic.TaskError | AIError):
            message = str(error)
        else:
            message = f"Erro inesperado ({type(error).__name__})."
        self.status.show_message(message, "error")

    def _set_busy(self, busy: bool) -> None:
        self.run_button.setEnabled(not busy)
        self.cancel_button.setEnabled(busy)

    def cancel(self) -> None:
        self.shutdown()
        self._set_busy(False)
        self.status.show_message("Cancelado.")

    def shutdown(self) -> None:
        if self.task is not None and not self.task.done():
            self.task.cancel()


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    from .cli import deepseek_client

    context = StandaloneContext("task_extractor", ai=deepseek_client())
    raise SystemExit(run_page(TaskExtractorPage, context, title="Extrator de tarefas"))
