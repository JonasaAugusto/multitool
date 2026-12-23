"""Tela do explicador de código legado."""

from __future__ import annotations

import asyncio
from typing import Any

from PySide6.QtGui import QFontDatabase, QGuiApplication
from PySide6.QtWidgets import QLineEdit, QPlainTextEdit

from featherbox_kit.qt.ai_panel import AIPanel
from featherbox_kit.qt.widgets import Card, ToolPage, button, muted, row

from . import logic

PRIVACY = (
    "Ao clicar em “Explicar”, o código é enviado à API da DeepSeek e sai deste computador. "
    "Remova senhas, chaves e dados pessoais antes de enviar."
)


def _code_box(placeholder: str, height: int) -> QPlainTextEdit:
    box = QPlainTextEdit()
    box.setPlaceholderText(placeholder)
    box.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
    box.setStyleSheet("font-family: Consolas, 'Courier New', monospace;")
    box.setMinimumHeight(height)
    return box


class CodeExplainerPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)

        source = Card("Código")
        self.language = QLineEdit()
        self.language.setPlaceholderText("Linguagem (opcional): Python, COBOL, SQL…")
        self.code = _code_box("Cole aqui o trecho confuso ou sem comentários", 220)
        self.code.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.ai = AIPanel(ctx, PRIVACY, "Explicar")
        self.run_button, self.status = self.ai.run_button, self.ai.status
        self.run_button.clicked.connect(self.explain)
        source.body.addWidget(self.language)
        source.body.addWidget(self.code)
        source.body.addWidget(self.ai)
        self.body.addWidget(source)

        self.result_card = Card("Explicação")
        self.output = _code_box("", 360)
        self.output.setReadOnly(True)
        copy = button("Copiar")
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.output.toPlainText()))
        self.result_card.body.addWidget(self.output)
        self.result_card.body.addWidget(muted("Gerado por IA: confira antes de confiar."))
        self.result_card.body.addLayout(row(copy))
        self.result_card.hide()
        self.body.addWidget(self.result_card)
        self.body.addStretch(1)

    def apply_params(self, params: dict[str, Any]) -> None:
        if isinstance(params.get("codigo"), str):
            self.code.setPlainText(params["codigo"])
        if isinstance(params.get("linguagem"), str):
            self.language.setText(params["linguagem"])

    def explain(self) -> asyncio.Task | None:
        if not self.run_button.isEnabled():
            return None
        try:
            request = logic.prepare(self.code.toPlainText(), self.language.text())
        except logic.InputError as error:
            self.status.show_message(str(error), "error")
            return None
        self.result_card.hide()
        return self.ai.start(
            lambda: logic.explain(self.ctx.ai, self.ctx.ai_model, request),
            self._show,
            waiting="Enviando à DeepSeek… pode levar um tempo.",
        )

    def shutdown(self) -> None:
        self.ai.shutdown()

    def _show(self, result: logic.Explanation) -> None:
        self.ai.show_usage(result.usage)
        self.output.setPlainText(logic.render(result))
        self.result_card.show()
        missing = len(result.missing)
        if missing:
            self.status.show_message(f"Concluído, mas {missing} linha(s) sem explicação.", "warn")
        else:
            self.status.show_message("Concluído.", "ok")


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    from .cli import deepseek_client

    context = StandaloneContext("code_explainer", ai=deepseek_client())
    raise SystemExit(run_page(CodeExplainerPage, context, title="Explicador de código legado"))
