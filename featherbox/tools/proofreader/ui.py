"""Tela do corretor: prévia do envio, mudanças para aceitar ou rejeitar e texto montado."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QComboBox, QFormLayout, QPlainTextEdit

from featherbox_kit.qt.ai_panel import AIPanel
from featherbox_kit.qt.dialogs import confirm
from featherbox_kit.qt.edits_view import EditRow, EditsView
from featherbox_kit.qt.widgets import Card, StatusLabel, ToolPage, button, muted, row

from . import logic

PRIVACY = (
    "“Corrigir” mostra o texto exato que vai sair deste computador. Ele só é enviado à API da "
    "DeepSeek, com o objetivo, depois que você clicar em “Enviar agora”."
)
REVIEW = "Revise: há mudanças que podem apagar conteúdo ou mudar o sentido."
READ_ALERTS = "Leia os avisos antes de usar o texto."


def _box(name: str, placeholder: str, height: int) -> QPlainTextEdit:
    box = QPlainTextEdit()
    box.setAccessibleName(name)
    box.setPlaceholderText(placeholder)
    box.setTabChangesFocus(True)
    box.setMinimumHeight(height)
    return box


def _row(change: logic.Change) -> EditRow:
    note = ". ".join(filter(None, (change.risk, change.reason)))
    return EditRow(change.before, change.after, note, risky=bool(change.risk))


class ProofreaderPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.request: logic.Request | None = None
        self.result: logic.Correction | None = None
        self._listed: list[int] = []  # posição, em result.changes, de cada linha da lista
        self._trivial: list[int] = []  # aceitas sem ocupar a lista
        self._accepted: list[int] = []  # linhas marcadas no texto que está na tela
        self._text = ""  # o texto montado
        self._shown = ""  # o mesmo texto, como a caixa o devolve
        self._reverting = False
        self._closing = False

        source = Card("Texto")
        self.input = _box("Texto a corrigir", "Cole o texto em português", 180)
        self.goal = QComboBox()
        self.goal.setEditable(True)
        self.goal.addItems(logic.GOALS)
        self.goal.setCurrentIndex(-1)
        self.goal.lineEdit().setPlaceholderText("README, mensagem formal, post… (ou escreva o seu)")
        form = QFormLayout()
        form.addRow("Objetivo", self.goal)
        self.ai = AIPanel(ctx, PRIVACY, "Corrigir", maskable=True)
        self.ai.run_button.clicked.connect(self.correct)
        self.input.textChanged.connect(self.ai.withdraw)
        self.goal.currentTextChanged.connect(self.ai.withdraw)
        source.body.addWidget(self.input)
        source.body.addLayout(form)
        source.body.addWidget(self.ai)
        self.body.addWidget(source)

        self.result_card = Card("Texto corrigido (editável)")
        self.status = StatusLabel()
        self.alerts = StatusLabel()
        self.output = _box("Texto corrigido", "", 220)
        self.copy_button = button("Copiar texto")
        self.copy_button.clicked.connect(self.copy)
        self.edits = EditsView()
        self.edits.changed.connect(self._choice_changed)
        # As de conferir só entram em bloco depois de uma confirmação.
        self.edits.risky_button.clicked.disconnect(self.edits.accept_risky)
        self.edits.risky_button.clicked.connect(self.accept_risky)
        self.trivial_button = button("")
        self.trivial_button.clicked.connect(self._toggle_trivial)
        self.trivial = _box("Mudanças só de espaço no fim da linha", "", 80)
        self.trivial.setReadOnly(True)
        self.notes = StatusLabel()
        body = self.result_card.body
        for widget in (self.status, self.alerts, self.output):
            body.addWidget(widget)
        body.addLayout(row(self.copy_button))
        body.addWidget(muted("O que mudou: marque o que entra no texto. A IA pode errar."))
        body.addWidget(self.edits)
        body.addLayout(row(self.trivial_button))
        body.addWidget(self.trivial)
        body.addWidget(self.notes)
        self.result_card.hide()
        self.body.addWidget(self.result_card)
        self.body.addStretch(1)

    def apply_params(self, params: dict[str, Any]) -> None:
        """Só preenche: corrigir e enviar continuam sendo cliques."""
        if isinstance(params.get("texto"), str):
            self.input.setPlainText(params["texto"])
        if isinstance(params.get("objetivo"), str):
            self.goal.setCurrentText(params["objetivo"])

    def shutdown(self) -> None:
        self._closing = True
        self.ai.shutdown()

    # -- envio -----------------------------------------------------------------
    def correct(self) -> None:
        """Mostra o que sairia. Quem envia é o “Enviar agora” do painel."""
        if not self.ai.run_button.isEnabled():
            return
        text, goal = self.input.toPlainText(), self.goal.currentText()
        try:
            request = logic.prepare(text, goal, personal=self.ai.mask_personal)
        except logic.InputError as error:
            self.ai.status.show_message(str(error), "error")
            return
        if self.edited and not confirm(
            self,
            "Substituir o texto editado?",
            "Você editou o texto corrigido. Quando a nova correção chegar, ela toma o lugar dele. "
            "Para guardar as suas edições, cancele e copie o texto antes.",
            "Continuar",
        ):
            return
        self.ai.propose(
            logic.preview(request),
            lambda: self._send(request),
            lambda result: self._show(request, result),
            model=self.ctx.ai_model,
        )

    async def _send(self, request: logic.Request) -> logic.Correction:
        # O que se escrevesse aqui durante o pedido seria perdido quando a resposta chegasse.
        self.output.setReadOnly(True)
        try:
            return await logic.correct(self.ctx.ai, self.ctx.ai_model, request)
        finally:
            if not self._closing:
                self.output.setReadOnly(False)

    def _show(self, request: logic.Request, result: logic.Correction) -> None:
        self.request, self.result = request, result
        self._listed = [i for i, change in enumerate(result.changes) if not change.trivial]
        self._trivial = [i for i, change in enumerate(result.changes) if change.trivial]
        self.edits.set_rows([_row(result.changes[index]) for index in self._listed])
        self.alerts.show_message(logic.render_alerts(result), "warn")
        notes = "\n".join(f"- {note}" for note in result.notes)
        self.notes.show_message(f"Observações da IA:\n{notes}" if notes else "")
        self.trivial.setPlainText(logic.render_trivial(request.original, result.changes))
        self.trivial_button.setVisible(bool(self._trivial))
        self._show_trivial(False)
        self._compose()
        self.ai.show_usage(result.usage, result.model or self.ctx.ai_model)
        self.result_card.show()

    # -- escolha ---------------------------------------------------------------
    @property
    def edited(self) -> bool:
        """Se o usuário mexeu no texto montado."""
        return self.result is not None and self.output.toPlainText() != self._shown

    def accept_risky(self) -> None:
        count = sum(bool(change.risk) for change in self.result.changes) if self.result else 0
        if not count:
            return
        what = "1 mudança que pode" if count == 1 else f"{count} mudanças que podem"
        message = f"Entram no texto {what} apagar conteúdo ou mudar o sentido."
        if confirm(self, "Aceitar as de conferir?", message, "Aceitar"):
            self.edits.accept_risky()

    def _choice_changed(self) -> None:
        if self.result is None or self._reverting:
            return
        if self.edited and not confirm(
            self,
            "Refazer o texto?",
            "Você editou o texto corrigido. Refazer o texto com esta escolha apaga essas edições.",
            "Refazer",
        ):
            self._revert_choice()
            return
        self._compose()

    def _revert_choice(self) -> None:
        """A lista volta a dizer o que está no texto."""
        accepted = set(self._accepted)
        self._reverting = True
        try:
            # Célula a célula: ``set_rows`` apagaria a linha que ainda está avisando a mudança.
            for index in accepted.symmetric_difference(self.edits.accepted()):
                state = Qt.CheckState.Checked if index in accepted else Qt.CheckState.Unchecked
                self.edits.table.item(index, 0).setCheckState(state)
        finally:
            self._reverting = False

    def _compose(self) -> None:
        self._accepted = self.edits.accepted()
        chosen = [self._listed[index] for index in self._accepted] + self._trivial
        self._text = logic.compose(self.request.original, self.result.changes, chosen)
        self.output.setPlainText(self._text)
        self._shown = self.output.toPlainText()
        self._show_status(set(chosen))

    def _show_status(self, chosen: set[int]) -> None:
        changes = enumerate(self.result.changes)
        waiting = sum(bool(change.risk) and index not in chosen for index, change in changes)
        if waiting:
            self.status.show_message(f"{REVIEW} Fora do texto: {waiting}.", "warn")
        elif self.result.alerts:
            self.status.show_message(READ_ALERTS, "warn")
        else:
            extra = "" if self.result.modified else " Nenhuma correção necessária."
            self.status.show_message(f"Concluído.{extra}", "ok")

    # -- resultado -------------------------------------------------------------
    def copy(self) -> None:
        # Sem edição, o texto montado: a caixa troca alguns espaços especiais por espaço comum.
        text = self.output.toPlainText() if self.edited else self._text
        QGuiApplication.clipboard().setText(text)

    def _toggle_trivial(self) -> None:
        self._show_trivial(self.trivial.isHidden())

    def _show_trivial(self, visible: bool) -> None:
        count = len(self._trivial)
        what = "1 mudança" if count == 1 else f"{count} mudanças"
        verb = "Ocultar" if visible else "Ver"
        self.trivial.setVisible(visible)
        self.trivial_button.setText(f"{verb} {what} só de espaço no fim da linha, já no texto")


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    from .cli import deepseek_client

    context = StandaloneContext("proofreader", ai=deepseek_client())
    raise SystemExit(run_page(ProofreaderPage, context, title="Corretor PT-BR"))
