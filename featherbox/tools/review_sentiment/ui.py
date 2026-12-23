"""Tela do analisador de sentimento."""

from __future__ import annotations

import asyncio
from typing import Any

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QPlainTextEdit

from featherbox_kit.ai import AIError
from featherbox_kit.qt.widgets import Card, StatusLabel, ToolPage, button, muted, row

from . import logic

PRIVACY = (
    "Ao clicar em “Analisar”, os comentários são enviados à API da DeepSeek e saem deste "
    "computador. Remova nomes, contatos e outros dados pessoais antes de enviar."
)


def _box(placeholder: str, height: int) -> QPlainTextEdit:
    box = QPlainTextEdit()
    box.setPlaceholderText(placeholder)
    box.setTabChangesFocus(True)
    box.setMinimumHeight(height)
    return box


class ReviewSentimentPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)

        source = Card("Comentários")
        self.input = _box(
            "Um comentário por linha, ou separados por uma linha vazia se tiverem várias linhas",
            200,
        )
        self.counter = muted("")
        self.input.textChanged.connect(self._count)
        self.run_button = button("Analisar", "primary", "sparkles")
        self.run_button.clicked.connect(self.analyze)
        source.body.addWidget(self.input)
        source.body.addWidget(self.counter)
        source.body.addWidget(muted(PRIVACY))
        source.body.addLayout(row(self.run_button))
        self.status = StatusLabel()
        source.body.addWidget(self.status)
        self.body.addWidget(source)

        self.result_card = Card("Análise")
        self.output = _box("", 340)
        self.output.setReadOnly(True)
        copy = button("Copiar")
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.output.toPlainText()))
        self.result_card.body.addWidget(self.output)
        self.result_card.body.addWidget(muted("Classificação feita por IA: pode conter erros."))
        self.result_card.body.addLayout(row(copy))
        self.result_card.hide()
        self.body.addWidget(self.result_card)
        self.body.addStretch(1)
        self._count()

    def apply_params(self, params: dict[str, Any]) -> None:
        if isinstance(params.get("reviews"), str):
            self.input.setPlainText(params["reviews"])

    def _count(self) -> None:
        total = len(logic.split_reviews(self.input.toPlainText()))
        self.counter.setText(f"{total} comentário(s) detectado(s)")

    def analyze(self) -> asyncio.Task | None:
        if not self.run_button.isEnabled():
            return None
        try:
            request = logic.prepare(self.input.toPlainText())
        except logic.InputError as error:
            self.status.show_message(str(error), "error")
            return None
        self.run_button.setEnabled(False)
        self.result_card.hide()
        self.status.show_message("Enviando à DeepSeek…", "busy")
        return self.ctx.run_async(self._request(request), self._show, self._failed)

    async def _request(self, request: logic.Request) -> logic.Report:
        return await logic.analyze(self.ctx.ai, self.ctx.ai_model, request)

    def _show(self, report: logic.Report) -> None:
        self.run_button.setEnabled(True)
        self.output.setPlainText(logic.render(report))
        self.result_card.show()
        self.status.show_message("Concluído.", "ok")

    def _failed(self, error: Exception) -> None:
        self.run_button.setEnabled(True)
        message = str(error) if isinstance(error, AIError) else "Não foi possível concluir."
        self.status.show_message(message, "error")


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    from .cli import deepseek_client

    context = StandaloneContext("review_sentiment", ai=deepseek_client())
    raise SystemExit(run_page(ReviewSentimentPage, context, title="Sentimento de reviews"))
