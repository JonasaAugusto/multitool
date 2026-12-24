"""Tela dos snippets.

Um comando só é executado no caminho: botão "Revisar e rodar" -> prévia do envio -> revisão ->
aprovação no modal. "Enviar agora" só envia; quem executa é o botão do modal. Sem chave, a prévia
e a revisão dão lugar ao aviso de que não houve revisão. Abrir a tela, buscar, selecionar, receber
parâmetros ou restaurar um backup nunca executa nada.

"Descrever e gerar" só põe texto no editor, sem salvar. Daí em diante, o mesmo caminho.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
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
    QVBoxLayout,
    QWidget,
)

from featherbox_kit.ai import AIError, require_key
from featherbox_kit.files import FileError
from featherbox_kit.qt.ai_panel import AIPanel
from featherbox_kit.qt.widgets import Card, StatusLabel, ToolPage, button, dialogs, muted, row

from . import generate, logic, runner
from .approval import ApprovalDialog, read_only_text
from .terminal import TerminalPanel

_COLLECTION = logic.COLLECTION
_ID_ROLE = Qt.ItemDataRole.UserRole
_PRIVACY = (
    "“Revisar e rodar” mostra o que seria enviado e só envia à DeepSeek depois do “Enviar agora”. "
    "Senhas, chaves e tokens reconhecidos não saem, nem CPF, CNPJ, e-mail e telefone, se a caixa "
    "estiver marcada; caminhos, nomes e o resto do comando saem. "
    "Nada é executado sem sua aprovação. A revisão e a verificação local podem errar e não "
    "garantem que um comando é seguro."
)
_CANCELLED = "Revisão cancelada. Nada foi executado."
_GENERATE_PRIVACY = (
    "“Gerar comando” mostra o que seria enviado e só envia à DeepSeek depois do “Enviar agora”. "
    "O comando gerado pode estar errado: ele vai para o editor sem ser salvo nem executado."
)
_STALE = f"{generate.NO_GUARANTEE} Se você mudar o comando, esta avaliação deixa de valer."
_LEVELS = {None: "warn", "baixo": "ok", "medio": "warn", "alto": "error"}


class GenerateCard(Card):
    """Descreve, confere o envio e recebe um comando. Não executa, não salva e não copia sozinho."""

    generated = Signal()  # chegou um comando, em ``result``
    use_requested = Signal()
    copy_requested = Signal()

    def __init__(self, ctx: Any) -> None:
        super().__init__("Descrever e gerar")
        self.ctx = ctx
        self.result: generate.Generated | None = None
        self.description = QPlainTextEdit()
        self.description.setPlaceholderText(
            "O que o comando deve fazer? Ex.: listar os 5 maiores arquivos de C:\\dados"
        )
        self.description.setAccessibleName("Descrição do comando")
        self.description.setTabChangesFocus(True)
        self.description.setFixedHeight(72)
        self.shell = QComboBox()
        self.shell.setAccessibleName("Terminal do comando gerado")
        for shell in logic.SHELLS:
            self.shell.addItem(logic.KIND_LABELS[shell], shell)
        self.ai = AIPanel(ctx, _GENERATE_PRIVACY, "Gerar comando", maskable=True)
        self.ai.run_button.clicked.connect(self.request)
        # A prévia nunca fica diferente do que está escrito.
        self.description.textChanged.connect(self.ai.withdraw)
        self.shell.currentIndexChanged.connect(lambda _: self.ai.withdraw())
        self.body.addWidget(self.description)
        self.body.addLayout(row(muted("Terminal"), self.shell))
        self.body.addWidget(self.ai)
        self.body.addWidget(self._build_result())

    def _build_result(self) -> QWidget:
        self.banner = StatusLabel()
        self.details = read_only_text("")
        self.details.setAccessibleName("Avisos e explicação do comando gerado")
        self.details.setMinimumHeight(150)
        self.command = read_only_text("", monospace=True)
        self.command.setAccessibleName("Comando gerado")
        self.command.setMinimumHeight(90)
        self.use_button = button("Pôr no editor")
        self.use_button.clicked.connect(self.use_requested)
        self.copy_button = button("Copiar comando gerado")
        self.copy_button.clicked.connect(self.copy_requested)
        self.apart = QWidget()  # só quando o comando não foi para o editor
        apart = QVBoxLayout(self.apart)
        apart.setContentsMargins(0, 0, 0, 0)
        apart.addWidget(muted("O editor não mudou. Comando gerado:"))
        apart.addWidget(self.command)
        apart.addLayout(row(self.use_button, self.copy_button))
        self.result_box = QWidget()
        layout = QVBoxLayout(self.result_box)
        layout.setContentsMargins(0, 0, 0, 0)
        for widget in (self.banner, self.details, muted(_STALE), self.apart):
            layout.addWidget(widget)
        self.result_box.hide()
        return self.result_box

    def request(self) -> None:
        """Mostra o que iria à IA. Não envia nada."""
        self.ai.status.clear()
        try:
            request = generate.prepare(
                self.description.toPlainText(),
                self.shell.currentData(),
                personal=self.ai.mask_personal,
            )
            require_key(self.ctx.ai)
        except (logic.SnippetError, AIError) as error:
            self.ai.status.show_message(str(error), "error")
            return
        self.ai.propose(
            request.sending(),
            lambda: generate.generate(self.ctx.ai, self.ctx.ai_model, request),
            self._done,
            lambda _: None,  # o painel já mostra o erro
            model=self.ctx.ai_model,
            waiting="Gerando o comando com a DeepSeek…",
        )

    def _done(self, result: generate.Generated) -> None:
        self.ai.show_usage(result.usage, self.ctx.ai_model)
        self.result = result
        level = _LEVELS[result.assessment.risk]
        if level == "ok" and result.needs_warning:
            level = "warn"
        self.banner.show_message(f"⚠ {result.headline}", level)
        self.details.setPlainText("\n".join(generate.report_lines(result)))
        self.command.setPlainText(result.command)
        self.show_apart(True)
        self.result_box.show()
        self.generated.emit()

    def show_apart(self, apart: bool) -> None:
        self.apart.setVisible(apart)


class SnippetsPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.current_id: str | None = None
        self.dialog: ApprovalDialog | None = None
        self._request: object | None = None  # identifica a prévia ou a revisão em andamento
        # A geração que deu origem ao editor: guarda o risco dado pela IA enquanto a tela existir.
        self._origin: generate.Generated | None = None
        self._origins: dict[str, generate.Generated] = {}
        self._away = False

        self.generator = GenerateCard(ctx)
        self.generator.generated.connect(self._offer_generated)
        self.generator.use_requested.connect(self.use_generated)
        self.generator.copy_requested.connect(self._copy_generated)
        self.body.addWidget(self.generator)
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
        self.kind.currentIndexChanged.connect(lambda _: self._command_edited())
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
        self.content.textChanged.connect(self._command_edited)
        card.body.addWidget(self.content, 1)

        self.save_button = button("Salvar snippet", "primary", "save")
        self.save_button.clicked.connect(self.save_snippet)
        self.copy_button = button("Copiar")
        self.copy_button.clicked.connect(self.copy)
        self.delete_button = button("Excluir", "danger", "trash")
        self.delete_button.clicked.connect(self.delete_snippet)
        self.ai = AIPanel(self.ctx, _PRIVACY, "Revisar e rodar", "play", maskable=True)
        self.ai.mask_changed.connect(
            lambda: self.cancel_review(
                "A máscara mudou: peça a revisão de novo. Nada foi executado."
            )
        )
        self.run_button = self.ai.run_button
        self.run_button.clicked.connect(self.request_run)
        self.ai.send_button.clicked.connect(self._update_buttons)
        for leave in (self.ai.back_button, self.ai.cancel_button):
            leave.clicked.connect(lambda: self.cancel_review())
        self.unreviewed_button = button("Rodar sem revisão")
        self.unreviewed_button.setToolTip("Não envia nada à IA e pede uma confirmação a mais.")
        self.unreviewed_button.clicked.connect(self.request_unreviewed)
        card.body.addLayout(row(self.save_button, self.copy_button, self.delete_button))
        self.status = StatusLabel()
        card.body.addWidget(self.status)
        card.body.addWidget(self.ai)
        card.body.addLayout(row(self.unreviewed_button))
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
            self._away = True
            self.cancel_review()
            self.generator.ai.withdraw()
        super().hideEvent(event)

    def showEvent(self, event) -> None:
        self._away = False
        super().showEvent(event)

    def shutdown(self) -> None:
        self.cancel_review()
        if self.dialog is not None:
            self.dialog.reject()
        self.ai.shutdown()
        self.generator.ai.shutdown()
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
        self._origin = self._origins.get(item_id) if snippet else None
        if self._origin is not self.generator.result and self.generator.apart.isHidden():
            self.generator.result_box.hide()  # os avisos seriam de outro comando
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
        if self._origin is not None:
            self._origins[self.current_id] = self._origin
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
        self._copy_text(text, self._origin, self.kind.currentData())

    def _copy_text(self, text: str, origin: generate.Generated | None, kind: str) -> None:
        """Copia. Comando de risco alto, não avaliado ou com lacuna é avisado antes."""
        warning = generate.copy_warning(text, kind, origin)
        if warning and not dialogs.confirm(
            self, "Confira antes de copiar", f"{warning}\n\nCopiar assim mesmo?", "Copiar"
        ):
            self.status.show_message("Nada foi copiado.", "warn")
            return
        QGuiApplication.clipboard().setText(text)
        self.status.show_message("Copiado para a área de transferência.", "ok")

    # -- geração ------------------------------------------------------------
    def _offer_generated(self) -> None:
        # A pergunta abre fora do callback do asyncio.
        result = self.generator.result
        QTimer.singleShot(0, self, lambda: self._place(result))

    def _place(self, result: generate.Generated | None) -> None:
        """Só com a tela à vista e sem revisão aberta; senão o comando espera no cartão."""
        if result is not None and result is self.generator.result and not self._away:
            self.use_generated()

    def use_generated(self) -> None:
        """Põe o comando no editor como snippet novo. Não salva nem executa."""
        result = self.generator.result
        if result is None:
            return
        if self._request is not None or self.dialog is not None:
            self.status.show_message("Termine a revisão aberta antes de trocar o comando.", "warn")
            return
        if not self._may_discard():
            self.status.show_message("O editor não mudou. O comando gerado está no cartão acima.")
            return
        self._load(None)
        self.list.setCurrentItem(None)
        self.title.setText(result.title)
        self.kind.setCurrentIndex(self.kind.findData(result.shell))
        self.description.setText(" ".join(result.explanation.split()))
        self.content.setPlainText(result.command)
        self._origin = result
        self.generator.show_apart(False)
        self.generator.result_box.show()
        text = "Comando gerado, ainda não salvo nem executado. Leia os avisos antes de usar."
        if result.placeholders:
            text = f"Preencha antes de rodar: {', '.join(result.placeholders)}. {text}"
        self.status.show_message(text, "warn" if result.needs_warning else "")

    def _copy_generated(self) -> None:
        if (result := self.generator.result) is not None:
            self._copy_text(result.command, result, result.shell)

    # -- execução -----------------------------------------------------------
    def _previewing(self) -> bool:
        return self._request is not None and not self.ai.preview_box.isHidden()

    def _plan(self) -> runner.ExecutionPlan | None:
        """O comando da tela, pronto. É este objeto que vai à revisão, ao modal e ao terminal."""
        if self.dialog is not None or self.terminal.running:
            return None
        if left := generate.remaining(self.content.toPlainText()):
            self.status.show_message(
                f"Preencha antes de rodar: {', '.join(left)}. Nada foi executado.", "warn"
            )
            return None
        try:
            return runner.build_plan(self.kind.currentData(), self.content.toPlainText())
        except logic.SnippetError as error:
            self.status.show_message(str(error), "error")
            return None

    def request_run(self) -> None:
        """Mostra o que iria à IA. Não envia nem executa nada."""
        if self._request is not None or (plan := self._plan()) is None:
            return
        title = self.title.text().strip()
        request = self._request = object()

        def done(outcome: logic.ReviewOutcome) -> None:
            self.ai.show_usage(outcome.usage, self.ctx.ai_model)
            self._review_done(request, title, plan, outcome)

        def failed(error: Exception) -> None:
            reason = str(error) if isinstance(error, AIError) else "Falha inesperada na revisão."
            self._review_done(request, title, plan, logic.ReviewOutcome(failure=reason))

        try:
            require_key(self.ctx.ai)
        except AIError as error:  # sem IA não há o que mostrar nem enviar
            failed(error)
            return
        review = logic.review_request(plan.shell, plan.command, personal=self.ai.mask_personal)
        self.ai.propose(
            review.sending(),
            lambda: logic.send_review(self.ctx.ai, self.ctx.ai_model, review),
            done,
            failed,
            model=self.ctx.ai_model,
            waiting="Revisando o comando com a DeepSeek…",
        )
        told = []
        if review.withheld:
            told.append(f"Segredo no comando, que não será enviado: {'; '.join(review.withheld)}.")
        if review.warnings:
            told.append(
                f"{logic.meaning_warning(review)} Para enviar como está, desmarque a caixa da "
                "máscara."
            )
        if told:
            self.status.show_message("\n".join(told), "warn")
        else:
            self.status.show_message("Confira o que será enviado. Nada foi executado.")
        self._update_buttons()

    def request_unreviewed(self) -> None:
        """Vai direto ao modal, com a confirmação extra. Nada é enviado à IA."""
        if self._request is not None and not self._previewing():
            return
        if (plan := self._plan()) is None:
            return
        self.ai.withdraw()
        request = self._request = object()
        outcome = logic.ReviewOutcome(failure="Você pediu para não enviar o comando à IA.")
        self._review_done(request, self.title.text().strip(), plan, outcome)

    def _command_edited(self) -> None:
        self.cancel_review("O comando mudou e a revisão foi cancelada. Nada foi executado.")
        self._update_buttons()

    def cancel_review(self, message: str = _CANCELLED) -> None:
        """Fecha a prévia ou desiste do pedido em andamento."""
        if self._request is None or self.dialog is not None:
            return
        self._request = None
        self.ai.withdraw()
        self.ai.cancel()
        self.status.show_message(message, "warn")
        self._update_buttons()

    def _review_done(
        self, request: object, title: str, plan: runner.ExecutionPlan, outcome: logic.ReviewOutcome
    ) -> None:
        self._update_buttons()
        # O modal abre fora do callback do asyncio.
        QTimer.singleShot(0, self, lambda: self._ask(request, title, plan, outcome))

    def _ask(
        self, request: object, title: str, plan: runner.ExecutionPlan, outcome: logic.ReviewOutcome
    ) -> None:
        if request is not self._request:
            return  # revisão cancelada ou substituída
        self.status.show_message("Aguardando sua decisão.")
        self.dialog = ApprovalDialog(logic.hide_secrets(title), plan, outcome, self)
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
        if not hasattr(self, "unreviewed_button"):
            return
        running = hasattr(self, "terminal") and self.terminal.running
        ready = self.kind.currentData() in logic.SHELLS and not running
        idle = self._request is None
        self.run_button.setEnabled(ready and idle)
        self.unreviewed_button.setEnabled(ready and (idle or self._previewing()))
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
