"""Tela do corretor ortográfico e gramatical."""

from __future__ import annotations

import asyncio
from typing import Any

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QComboBox, QFormLayout, QPlainTextEdit

from featherbox_kit.ai import AIError
from featherbox_kit.qt.widgets import Card, StatusLabel, ToolPage, button, muted, row

from . import logic

PRIVACY = (
    "Ao clicar em “Corrigir”, o texto e o objetivo são enviados à API da DeepSeek e saem deste "
    "computador. Remova senhas e dados pessoais sensíveis antes de enviar."
)


def _box(placeholder: str, height: int) -> QPlainTextEdit:
    box = QPlainTextEdit()
    box.setPlaceholderText(placeholder)
    box.setTabChangesFocus(True)
    box.setMinimumHeight(height)
    return box


class ProofreaderPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)

        source = Card("Texto")
        self.input = _box("Cole o texto em português", 180)
        self.goal = QComboBox()
        self.goal.setEditable(True)
        self.goal.addItems(logic.GOALS)
        self.goal.setCurrentIndex(-1)
        self.goal.lineEdit().setPlaceholderText("README, mensagem formal, post… (ou escreva o seu)")
        form = QFormLayout()
        form.addRow("Objetivo", self.goal)
        self.run_button = button("Corrigir", "primary", "sparkles")
        self.run_button.clicked.connect(self.correct)
        source.body.addWidget(self.input)
        source.body.addLayout(form)
        source.body.addWidget(muted(PRIVACY))
        source.body.addLayout(row(self.run_button))
        self.status = StatusLabel()
        source.body.addWidget(self.status)
        self.body.addWidget(source)

        self.result_card = Card("Texto corrigido (editável)")
        self.output = _box("", 220)
        copy = button("Copiar texto")
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.output.toPlainText()))
        self.changes = _box("", 140)
        self.changes.setReadOnly(True)
        self.result_card.body.addWidget(self.output)
        self.result_card.body.addLayout(row(copy))
        self.result_card.body.addWidget(muted("O que mudou (revise: a IA pode errar):"))
        self.result_card.body.addWidget(self.changes)
        self.result_card.hide()
        self.body.addWidget(self.result_card)
        self.body.addStretch(1)

    def apply_params(self, params: dict[str, Any]) -> None:
        if isinstance(params.get("texto"), str):
            self.input.setPlainText(params["texto"])
        if isinstance(params.get("objetivo"), str):
            self.goal.setCurrentText(params["objetivo"])

    def correct(self) -> asyncio.Task | None:
        if not self.run_button.isEnabled():
            return None
        try:
            request = logic.prepare(self.input.toPlainText(), self.goal.currentText())
        except logic.InputError as error:
            self.status.show_message(str(error), "error")
            return None
        # O resultado anterior fica visível: pode ter edições do usuário.
        self.run_button.setEnabled(False)
        self.status.show_message("Enviando à DeepSeek…", "busy")
        return self.ctx.run_async(self._request(request), self._show, self._failed)

    async def _request(self, request: logic.Request) -> logic.Correction:
        return await logic.correct(self.ctx.ai, self.ctx.ai_model, request)

    def _show(self, result: logic.Correction) -> None:
        self.run_button.setEnabled(True)
        self.output.setPlainText(result.text)
        self.changes.setPlainText(logic.render_changes(result))
        self.result_card.show()
        self.status.show_message("Concluído.", "ok")

    def _failed(self, error: Exception) -> None:
        self.run_button.setEnabled(True)
        message = str(error) if isinstance(error, AIError) else "Não foi possível concluir."
        self.status.show_message(message, "error")


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    from .cli import deepseek_client

    context = StandaloneContext("proofreader", ai=deepseek_client())
    raise SystemExit(run_page(ProofreaderPage, context, title="Corretor PT-BR"))
