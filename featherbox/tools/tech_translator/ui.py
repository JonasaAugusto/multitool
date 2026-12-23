"""Tela do tradutor técnico."""

from __future__ import annotations

from typing import Any

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QComboBox, QLineEdit, QPlainTextEdit

from featherbox_kit.ai import AIError, require_key
from featherbox_kit.qt.widgets import Card, StatusLabel, ToolPage, button, muted, row

from . import logic

NOTICE = (
    "Ao clicar em Traduzir, o texto e o contexto saem deste computador e vão para a API da "
    "DeepSeek. Não cole senhas, chaves ou conteúdo que não possa ser compartilhado."
)
NO_KEY = "Informe sua chave da DeepSeek em Configurações (ou DEEPSEEK_API_KEY no .env)."


class TechTranslatorPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.task = None

        source = Card("Texto original")
        self.direction = QComboBox()
        for value, (label, _) in logic.DIRECTIONS.items():
            self.direction.addItem(label, value)
        source.body.addLayout(row(self.direction))
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("Cole aqui documentação, mensagem de commit, issue…")
        self.text.setTabChangesFocus(True)
        self.text.setMinimumHeight(180)
        source.body.addWidget(self.text)
        self.context = QLineEdit()
        self.context.setPlaceholderText(
            "Contexto ou glossário (opcional): API de pagamentos; 'fila' = queue"
        )
        self.context.setMaxLength(logic.MAX_CONTEXT_CHARS)
        source.body.addWidget(self.context)
        source.body.addWidget(muted(NOTICE))
        self.run_button = button("Traduzir", "primary", "sparkles")
        self.run_button.clicked.connect(self.translate)
        self.cancel_button = button("Cancelar", icon="stop")
        self.cancel_button.clicked.connect(self.cancel)
        self.cancel_button.setEnabled(False)
        source.body.addLayout(row(self.run_button, self.cancel_button))
        self.status = StatusLabel()
        source.body.addWidget(self.status)
        self.body.addWidget(source)

        result = Card("Tradução")
        self.output = QPlainTextEdit()
        self.output.setPlaceholderText("A tradução aparece aqui (você pode ajustar antes de usar).")
        self.output.setMinimumHeight(180)
        result.body.addWidget(self.output)
        self.copy_button = button("Copiar")
        self.copy_button.clicked.connect(self.copy)
        result.body.addLayout(row(self.copy_button))
        self.body.addWidget(result)
        self.body.addStretch(1)

    def apply_params(self, params: dict[str, Any]) -> None:
        """Só preenche os campos: o envio continua dependendo do clique."""
        if isinstance(params.get("texto"), str):
            self.text.setPlainText(params["texto"])
        index = self.direction.findData(params.get("direcao"))
        if index >= 0:
            self.direction.setCurrentIndex(index)

    def translate(self) -> None:
        if self.task is not None and not self.task.done():
            return
        try:
            messages = logic.build_messages(
                self.text.toPlainText(), self.direction.currentData(), self.context.text()
            )
            client = self.ctx.ai
            require_key(client, NO_KEY)
        except (logic.TranslationError, AIError) as error:
            self.status.show_message(str(error), "error")
            return
        self.output.clear()
        self._set_busy(True)
        self.status.show_message("Traduzindo com a DeepSeek…", "busy")
        self.task = self.ctx.run_async(
            logic.translate(client, self.ctx.ai_model, messages), self._done, self._failed
        )

    def _done(self, translation: logic.Translation) -> None:
        self._set_busy(False)
        self.output.setPlainText(translation.text)
        if translation.truncated:
            self.status.show_message(
                "A resposta foi cortada: a tradução está incompleta. Envie em partes.", "warn"
            )
        else:
            self.status.show_message("Tradução pronta.", "ok")

    def _failed(self, error: Exception) -> None:
        self._set_busy(False)
        if isinstance(error, logic.TranslationError | AIError):
            message = str(error)
        else:
            message = f"Erro inesperado ({type(error).__name__})."
        self.status.show_message(message, "error")

    def copy(self) -> None:
        if self.output.toPlainText():
            QGuiApplication.clipboard().setText(self.output.toPlainText())
            self.status.show_message("Copiado.", "ok")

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

    context = StandaloneContext("tech_translator", ai=deepseek_client())
    raise SystemExit(run_page(TechTranslatorPage, context, title="Tradutor técnico PT↔EN"))
