"""Tela do assistente de prompt."""

from __future__ import annotations

from typing import Any

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QComboBox, QPlainTextEdit

from featherbox_kit.ai import AIError, require_key
from featherbox_kit.qt.widgets import Card, StatusLabel, ToolPage, button, muted, row

from . import logic

NOTICE = (
    "Ao clicar em Criar prompt, a descrição sai deste computador e vai para a API da DeepSeek. "
    "Não cole senhas, chaves ou informações confidenciais."
)
NO_KEY = "Informe sua chave da DeepSeek em Configurações (ou DEEPSEEK_API_KEY no .env)."


class PromptAssistantPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.task = None

        source = Card("O que você quer")
        self.request = QPlainTextEdit()
        self.request.setPlaceholderText(
            "Ex.: quero que a IA revise meu README e sugira o que falta para quem vai instalar"
        )
        self.request.setTabChangesFocus(True)
        self.request.setMinimumHeight(140)
        source.body.addWidget(self.request)
        self.target = QComboBox()
        for value, (label, _) in logic.TARGETS.items():
            self.target.addItem(label, value)
        self.language = QComboBox()
        for value, (label, _) in logic.LANGUAGES.items():
            self.language.addItem(label, value)
        source.body.addLayout(row(muted("Destino"), self.target, muted("Idioma"), self.language))
        source.body.addWidget(muted(NOTICE))
        self.run_button = button("Criar prompt", "primary", "sparkles")
        self.run_button.clicked.connect(self.improve)
        self.cancel_button = button("Cancelar", icon="stop")
        self.cancel_button.clicked.connect(self.cancel)
        self.cancel_button.setEnabled(False)
        source.body.addLayout(row(self.run_button, self.cancel_button))
        self.status = StatusLabel()
        source.body.addWidget(self.status)
        self.body.addWidget(source)

        result = Card("Prompt")
        self.output = QPlainTextEdit()
        self.output.setPlaceholderText("O prompt aparece aqui (você pode ajustar antes de copiar).")
        self.output.setMinimumHeight(240)
        result.body.addWidget(self.output)
        self.copy_button = button("Copiar prompt")
        self.copy_button.clicked.connect(self.copy)
        result.body.addLayout(row(self.copy_button))
        self.notes = muted("")
        self.notes.hide()
        result.body.addWidget(self.notes)
        self.body.addWidget(result)
        self.body.addStretch(1)

    def apply_params(self, params: dict[str, Any]) -> None:
        """Só preenche os campos: o envio continua dependendo do clique."""
        if isinstance(params.get("pedido"), str):
            self.request.setPlainText(params["pedido"])
        for combo, key in ((self.target, "destino"), (self.language, "idioma")):
            index = combo.findData(params.get(key))
            if index >= 0:
                combo.setCurrentIndex(index)

    def improve(self) -> None:
        if self.task is not None and not self.task.done():
            return
        try:
            messages = logic.build_messages(
                self.request.toPlainText(),
                self.target.currentData(),
                self.language.currentData(),
            )
            client = self.ctx.ai
            require_key(client, NO_KEY)
        except (logic.PromptError, AIError) as error:
            self.status.show_message(str(error), "error")
            return
        self._set_busy(True)
        self.status.show_message("Escrevendo o prompt com a DeepSeek…", "busy")
        self.task = self.ctx.run_async(
            logic.improve(client, self.ctx.ai_model, messages), self._done, self._failed
        )

    def _done(self, result: logic.Improved) -> None:
        self._set_busy(False)
        self.output.setPlainText(result.prompt)
        notes = logic.render_notes(result)
        self.notes.setText(notes)
        self.notes.setVisible(bool(notes))
        self.status.show_message("Prompt pronto.", "ok")

    def _failed(self, error: Exception) -> None:
        self._set_busy(False)
        if isinstance(error, logic.PromptError | AIError):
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

    context = StandaloneContext("prompt_assistant", ai=deepseek_client())
    raise SystemExit(run_page(PromptAssistantPage, context, title="Assistente de prompt"))
