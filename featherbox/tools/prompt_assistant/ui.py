"""Tela do assistente de prompt."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QComboBox, QPlainTextEdit

from featherbox_kit.ai import AIError, require_key
from featherbox_kit.qt.ai_panel import AIPanel
from featherbox_kit.qt.widgets import Card, ToolPage, button, muted, row

from . import logic

PRIVACY = (
    "Nada é enviado antes de você conferir o texto e clicar em Enviar agora. O que aparece na "
    "prévia sai deste computador e vai para a API da DeepSeek. Cada envio é um pedido cobrado."
)


class PromptAssistantPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)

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
        self.ai = AIPanel(ctx, PRIVACY, "Criar prompt", maskable=True)
        self.ai.run_button.clicked.connect(self.improve)
        source.body.addWidget(self.ai)
        self.request.textChanged.connect(self.ai.withdraw)
        for combo in (self.target, self.language):
            combo.currentIndexChanged.connect(self.ai.withdraw)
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
        """Mostra o que sairia; quem envia é o Enviar agora."""
        self._propose(
            lambda: logic.build_request(
                self.request.toPlainText(),
                self.target.currentData(),
                self.language.currentData(),
                personal=self.ai.mask_personal,
            )
        )

    def _propose(self, build: Callable[[], logic.Request]) -> None:
        if not self.ai.cancel_button.isHidden():
            return  # há um pedido em andamento
        try:
            request = build()
            require_key(self.ctx.ai)
        except (logic.PromptError, AIError) as error:
            self.ai.withdraw()
            self.ai.status.show_message(str(error), "error")
            return
        model = self.ctx.ai_model
        self.ai.propose(
            request.sending(),
            lambda: logic.improve(self.ctx.ai, model, request),
            self._done,
            model=model,
        )

    def _done(self, result: logic.Improved) -> None:
        self.output.setPlainText(result.prompt)
        notes = "\n\n".join(filter(None, (*result.warnings, logic.render_notes(result))))
        self.notes.setText(notes)
        self.notes.setVisible(bool(notes))
        self.ai.show_usage(result.usage, result.model)
        self.ai.status.show_message("Prompt pronto.", "ok")

    def copy(self) -> None:
        if self.output.toPlainText():
            QGuiApplication.clipboard().setText(self.output.toPlainText())
            self.ai.status.show_message("Copiado.", "ok")

    def shutdown(self) -> None:
        self.ai.shutdown()


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    from .cli import deepseek_client

    context = StandaloneContext("prompt_assistant", ai=deepseek_client())
    raise SystemExit(run_page(PromptAssistantPage, context, title="Assistente de prompt"))
