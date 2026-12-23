"""Tela do gerador de estrutura de pitch."""

from __future__ import annotations

import asyncio
from typing import Any

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QComboBox, QFormLayout, QPlainTextEdit, QSpinBox

from featherbox_kit.ai import AIError
from featherbox_kit.qt.widgets import Card, StatusLabel, ToolPage, button, muted, row

from . import logic

PRIVACY = (
    "Ao clicar em “Gerar estrutura”, a descrição e o público são enviados à API da DeepSeek e "
    "saem deste computador. Não inclua informações confidenciais."
)


def _box(placeholder: str, height: int) -> QPlainTextEdit:
    box = QPlainTextEdit()
    box.setPlaceholderText(placeholder)
    box.setTabChangesFocus(True)
    box.setMinimumHeight(height)
    return box


class PitchOutlinePage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)

        source = Card("Projeto")
        self.description = _box(
            "O que é o projeto, que problema resolve, o que já funciona, como foi feito…", 160
        )
        self.audience = QComboBox()
        self.audience.setEditable(True)
        self.audience.addItems(logic.AUDIENCES)
        self.minutes = QSpinBox()
        self.minutes.setRange(logic.MIN_MINUTES, logic.MAX_MINUTES)
        self.minutes.setValue(10)
        self.minutes.setSuffix(" min")
        form = QFormLayout()
        form.addRow("Público", self.audience)
        form.addRow("Duração", self.minutes)
        self.run_button = button("Gerar estrutura", "primary", "sparkles")
        self.run_button.clicked.connect(self.generate)
        source.body.addWidget(self.description)
        source.body.addLayout(form)
        source.body.addWidget(muted(PRIVACY))
        source.body.addLayout(row(self.run_button))
        self.status = StatusLabel()
        source.body.addWidget(self.status)
        self.body.addWidget(source)

        self.result_card = Card("Estrutura sugerida (Markdown, editável)")
        self.output = _box("", 360)
        copy = button("Copiar")
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.output.toPlainText()))
        self.result_card.body.addWidget(self.output)
        self.result_card.body.addLayout(row(copy))
        self.result_card.hide()
        self.body.addWidget(self.result_card)
        self.body.addStretch(1)

    def apply_params(self, params: dict[str, Any]) -> None:
        if isinstance(params.get("descricao"), str):
            self.description.setPlainText(params["descricao"])
        if isinstance(params.get("publico"), str):
            self.audience.setCurrentText(params["publico"])
        if type(params.get("minutos")) is int:
            self.minutes.setValue(params["minutos"])

    def generate(self) -> asyncio.Task | None:
        if not self.run_button.isEnabled():
            return None
        try:
            request = logic.prepare(
                self.description.toPlainText(),
                audience=self.audience.currentText(),
                minutes=self.minutes.value(),
            )
        except logic.InputError as error:
            self.status.show_message(str(error), "error")
            return None
        # O resultado anterior fica visível: pode ter edições do usuário.
        self.run_button.setEnabled(False)
        self.status.show_message("Enviando à DeepSeek…", "busy")
        return self.ctx.run_async(self._request(request), self._show, self._failed)

    async def _request(self, request: logic.Request) -> logic.Outline:
        return await logic.generate(self.ctx.ai, self.ctx.ai_model, request)

    def _show(self, outline: logic.Outline) -> None:
        self.run_button.setEnabled(True)
        self.output.setPlainText(logic.to_markdown(outline))
        self.result_card.show()
        self.status.show_message(f"{len(outline.slides)} slide(s) sugerido(s).", "ok")

    def _failed(self, error: Exception) -> None:
        self.run_button.setEnabled(True)
        message = str(error) if isinstance(error, AIError) else "Não foi possível concluir."
        self.status.show_message(message, "error")


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    from .cli import deepseek_client

    context = StandaloneContext("pitch_outline", ai=deepseek_client())
    raise SystemExit(run_page(PitchOutlinePage, context, title="Estrutura de pitch"))
