"""Tela dos snippets.

Um comando só é executado no caminho: botão "Revisar e rodar" -> revisão (ou aviso de que não
houve) -> aprovação no modal. Abrir a tela, buscar, selecionar, receber parâmetros ou restaurar
um backup nunca executa nada.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFontDatabase, QGuiApplication
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
)

from featherbox_kit.ai import AIError
from featherbox_kit.files import FileError
from featherbox_kit.qt.widgets import Card, StatusLabel, ToolPage, button, dialogs, muted, row

from . import logic, runner
from .approval import ApprovalDialog
from .terminal import TerminalPanel

_COLLECTION = logic.COLLECTION
_ID_ROLE = Qt.ItemDataRole.UserRole


class SnippetsPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.current_id: str | None = None
        self.dialog: ApprovalDialog | None = None
        self._request: object | None = None  # identifica a revisão em andamento
        self._task: Any = None

        columns = QHBoxLayout()
        columns.setSpacing(12)
        columns.addWidget(self._build_library(), 1)
        columns.addWidget(self._build_editor(), 2)
        self.body.addLayout(columns)
        self.terminal = TerminalPanel(ctx)
        self.terminal.running_changed.connect(lambda _: self._update_buttons())
        self.body.addWidget(self.terminal)
        self.body.addStretch(1)

        self._load(None)
        self.refresh()

    def _build_library(self) -> Card:
        card = Card("Biblioteca")
        self.search = QLineEdit()
        self.search.setPlaceholderText("Buscar por título, etiqueta ou conteúdo")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _: self.refresh())
        card.body.addWidget(self.search)
        self.list = QListWidget()
        self.list.setMinimumHeight(260)
        self.list.currentItemChanged.connect(self._selected)
        card.body.addWidget(self.list, 1)
        self.empty = muted("")
        card.body.addWidget(self.empty)
        new = button("Novo snippet")
        new.clicked.connect(self.new_snippet)
        card.body.addLayout(row(new))
        return card

    def _build_editor(self) -> Card:
        card = Card("Snippet")
        form = QFormLayout()
        self.title = QLineEdit()
        self.title.setMaxLength(logic.MAX_TITLE)
        self.kind = QComboBox()
        for kind in logic.KINDS:
            self.kind.addItem(logic.KIND_LABELS[kind], kind)
        self.kind.currentIndexChanged.connect(lambda _: self._update_buttons())
        self.tags = QLineEdit()
        self.tags.setPlaceholderText("separadas por vírgula")
        self.description = QLineEdit()
        self.description.setMaxLength(logic.MAX_DESCRIPTION)
        form.addRow("Título", self.title)
        form.addRow("Tipo", self.kind)
        form.addRow("Etiquetas", self.tags)
        form.addRow("Descrição", self.description)
        card.body.addLayout(form)
        self.content = QPlainTextEdit()
        self.content.setPlaceholderText("Comando ou trecho")
        self.content.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.content.setMinimumHeight(160)
        card.body.addWidget(self.content, 1)

        self.save_button = button("Salvar snippet", "primary", "save")
        self.save_button.clicked.connect(self.save_snippet)
        self.copy_button = button("Copiar")
        self.copy_button.clicked.connect(self.copy)
        self.delete_button = button("Excluir", "danger", "trash")
        self.delete_button.clicked.connect(self.delete_snippet)
        self.run_button = button("Revisar e rodar", icon="play")
        self.run_button.clicked.connect(self.request_run)
        self.cancel_button = button("Cancelar revisão")
        self.cancel_button.clicked.connect(self.cancel_review)
        card.body.addLayout(row(self.save_button, self.copy_button, self.delete_button))
        card.body.addLayout(row(self.run_button, self.cancel_button))
        self.status = StatusLabel()
        card.body.addWidget(self.status)
        card.body.addWidget(
            muted(
                "“Revisar e rodar” envia o texto do comando para a DeepSeek analisar o risco "
                "(não deixe senhas ou chaves nele). Nada é executado sem sua aprovação."
            )
        )
        return card

    def apply_params(self, params: dict[str, Any]) -> None:
        if isinstance(params.get("busca"), str):
            self.search.setText(params["busca"])

    def on_show(self) -> None:
        self.refresh()

    def hideEvent(self, event) -> None:
        # Trocar de tela, sair da sessão ou ocultar a janela cancela a revisão pendente:
        # nenhum pedido de aprovação aparece de surpresa depois.
        if not event.spontaneous():
            self.cancel_review()
        super().hideEvent(event)

    def shutdown(self) -> None:
        self.cancel_review()
        if self.dialog is not None:
            self.dialog.reject()
        self.terminal.shutdown()

    # -- biblioteca ---------------------------------------------------------
    def snippets(self) -> list[tuple[str, logic.Snippet]]:
        return logic.stored_snippets(self.ctx.data)

    def refresh(self) -> None:
        try:
            everything = self.snippets()
        except FileError as error:  # só com o arquivo de --dados; mantém a lista já mostrada
            self.status.show_message(str(error), "error")
            return
        found = logic.search(everything, self.search.text())
        self.list.blockSignals(True)
        self.list.clear()
        for item_id, snippet in found:
            label = f"{snippet.title}  ·  {logic.KIND_LABELS[snippet.kind]}"
            item = QListWidgetItem(label)
            item.setData(_ID_ROLE, item_id)
            self.list.addItem(item)
            if item_id == self.current_id:
                self.list.setCurrentItem(item)
        self.list.blockSignals(False)
        if not everything:
            self.empty.setText("Nenhum snippet salvo ainda. Preencha ao lado e salve.")
        elif not found:
            self.empty.setText("Nada encontrado.")
        else:
            self.empty.setText(f"{len(found)} de {len(everything)}")

    def _fields(self) -> tuple[str, str, str, str, str]:
        return (
            self.title.text(),
            self.content.toPlainText(),
            self.kind.currentData(),
            self.tags.text(),
            self.description.text(),
        )

    def _may_discard(self) -> bool:
        if self._fields() == self._baseline:
            return True
        return dialogs.confirm(
            self, "Alterações não salvas", "Descartar o que você editou?", "Descartar"
        )

    def _load(self, item_id: str | None) -> None:
        self.cancel_review()
        snippet = None
        if item_id is not None:
            try:
                snippet = logic.snippet_from_dict(self.ctx.data.item(_COLLECTION, item_id))
            except FileError as error:
                self.status.show_message(str(error), "error")
                return
        self.current_id = item_id if snippet else None
        self.title.setText(snippet.title if snippet else "")
        self.kind.setCurrentIndex(self.kind.findData(snippet.kind if snippet else "powershell"))
        self.tags.setText(", ".join(snippet.tags) if snippet else "")
        self.description.setText(snippet.description if snippet else "")
        self.content.setPlainText(snippet.content if snippet else "")
        self._baseline = self._fields()
        self.status.clear()
        self._update_buttons()

    def _selected(self, item: QListWidgetItem | None, _previous: Any = None) -> None:
        if item is None or item.data(_ID_ROLE) == self.current_id:
            return
        if self._may_discard():
            self._load(item.data(_ID_ROLE))
        else:
            # A lista ainda está processando o clique: restaure a seleção depois.
            QTimer.singleShot(0, self, self.refresh)

    def new_snippet(self) -> None:
        if not self._may_discard():
            return
        self._load(None)
        self.list.setCurrentItem(None)
        self.title.setFocus()

    def save_snippet(self) -> None:
        title, content, kind, tags, description = self._fields()
        try:
            snippet = logic.make_snippet(title, content, kind, tags, description)
        except logic.SnippetError as error:
            self.status.show_message(str(error), "error")
            return
        try:
            if self.current_id is None:
                self.current_id = self.ctx.data.add(_COLLECTION, snippet.to_dict())
            else:
                self.ctx.data.put(_COLLECTION, self.current_id, snippet.to_dict())
        except FileError as error:
            self.status.show_message(str(error), "error")
            return
        self.ctx.confirm_change()
        self._load(self.current_id)
        self.refresh()
        self.status.show_message("Snippet salvo.", "ok")

    def delete_snippet(self) -> None:
        if self.current_id is None:
            return
        if not dialogs.confirm(
            self, "Excluir snippet", f"Excluir “{self.title.text()}” em definitivo?", "Excluir"
        ):
            return
        try:
            self.ctx.data.remove(_COLLECTION, self.current_id)
        except FileError as error:
            self.status.show_message(str(error), "error")
            return
        self.ctx.confirm_change()
        self._load(None)
        self.refresh()
        self.status.show_message("Snippet excluído.", "ok")

    def copy(self) -> None:
        text = self.content.toPlainText()
        if not text:
            self.status.show_message("Não há conteúdo para copiar.", "warn")
            return
        QGuiApplication.clipboard().setText(text)
        self.status.show_message("Copiado para a área de transferência.", "ok")

    # -- execução -----------------------------------------------------------
    def request_run(self) -> None:
        if self._request is not None or self.dialog is not None or self.terminal.running:
            return
        try:
            plan = runner.build_plan(self.kind.currentData(), self.content.toPlainText())
        except logic.SnippetError as error:
            self.status.show_message(str(error), "error")
            return
        title = self.title.text().strip()
        request = self._request = object()
        self._update_buttons()
        self.status.show_message("Revisando o comando com a DeepSeek (modelo pro)…", "busy")
        try:
            client = self.ctx.ai
        except AIError as error:
            self._review_done(request, title, plan, logic.ReviewOutcome(failure=str(error)))
            return
        review = logic.review_command(client, self.ctx.ai_model, plan.shell, plan.command)
        self._task = self.ctx.run_async(
            review,
            lambda outcome: self._review_done(request, title, plan, outcome),
            lambda _: self._review_done(
                request, title, plan, logic.ReviewOutcome(failure="Falha inesperada na revisão.")
            ),
        )

    def cancel_review(self) -> None:
        if self._request is None or self.dialog is not None:
            return
        self._request = None
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
        self.status.show_message("Revisão cancelada. Nada foi executado.", "warn")
        self._update_buttons()

    def _review_done(
        self, request: object, title: str, plan: runner.ExecutionPlan, outcome: logic.ReviewOutcome
    ) -> None:
        # O modal abre fora do callback do asyncio.
        QTimer.singleShot(0, self, lambda: self._ask(request, title, plan, outcome))

    def _ask(
        self, request: object, title: str, plan: runner.ExecutionPlan, outcome: logic.ReviewOutcome
    ) -> None:
        if request is not self._request:
            return  # revisão cancelada ou substituída
        self._task = None
        self.status.show_message("Aguardando sua decisão.")
        self.dialog = ApprovalDialog(title, plan, outcome, self)
        self.dialog.finished.connect(lambda result: self._answered(request, plan, result))
        self._update_buttons()
        self.dialog.open()

    def _answered(self, request: object, plan: runner.ExecutionPlan, result: int) -> None:
        dialog, self.dialog = self.dialog, None
        if dialog is not None:
            dialog.deleteLater()
        approved = request is self._request and result == QDialog.DialogCode.Accepted
        self._request = None
        if not approved:
            self.status.show_message("Execução negada. Nada foi executado.", "warn")
        elif self.terminal.start(plan):
            self.status.show_message("Aprovado. Acompanhe no terminal abaixo.", "ok")
        else:
            self.status.show_message("O comando não foi iniciado.", "error")
        self._update_buttons()

    def _update_buttons(self) -> None:
        if not hasattr(self, "run_button"):
            return
        reviewing = self._request is not None
        busy = reviewing or (hasattr(self, "terminal") and self.terminal.running)
        self.run_button.setEnabled(self.kind.currentData() in logic.SHELLS and not busy)
        self.cancel_button.setVisible(reviewing and self.dialog is None)
        self.delete_button.setEnabled(self.current_id is not None)


if __name__ == "__main__":
    import argparse

    from featherbox_kit.data import JsonData
    from featherbox_kit.qt.host import StandaloneContext, run_page

    from .cli import deepseek_client

    parser = argparse.ArgumentParser(description="Abre a tela dos snippets em uma janela própria.")
    parser.add_argument(
        "--dados",
        metavar="ARQUIVO.json",
        help="guarda os snippets neste arquivo, que NÃO é cifrado; sem ele, somem ao fechar",
    )
    path = parser.parse_args().dados
    context = StandaloneContext(
        "snippets", ai=deepseek_client(), data=JsonData(path) if path else None
    )
    raise SystemExit(run_page(SnippetsPage, context, title="Snippets"))
