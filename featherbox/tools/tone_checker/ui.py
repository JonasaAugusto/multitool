"""Tela do verificador de tom."""

from __future__ import annotations

import asyncio
from typing import Any

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QLineEdit, QPlainTextEdit

from featherbox.services.deepseek import DeepSeekError
from featherbox.tools.tone_checker import logic
from featherbox.ui.api import Card, StatusLabel, ToolPage, button, muted, row

PRIVACY = (
    "Ao clicar em um dos botões abaixo, a mensagem e o contexto são enviados à API da DeepSeek e "
    "saem deste computador. As amostras de estilo só vão junto em “Reescrever”."
)
_STYLE_KEY = "estilo"
_LEVELS = {"ok": "ok", "agressivo": "error", "confuso": "warn"}


def _box(placeholder: str, height: int) -> QPlainTextEdit:
    box = QPlainTextEdit()
    box.setPlaceholderText(placeholder)
    box.setTabChangesFocus(True)
    box.setMinimumHeight(height)
    return box


class ToneCheckerPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)

        source = Card("Mensagem")
        self.message = _box("Cole aqui o e-mail ou a mensagem antes de enviar", 140)
        self.context = QLineEdit()
        self.context.setPlaceholderText("Para quem é / qual a situação (opcional)")
        source.body.addWidget(self.message)
        source.body.addWidget(self.context)
        self.body.addWidget(source)

        style = Card("Seu estilo (opcional)")
        style.body.addWidget(
            muted(
                "Cole mensagens suas para a reescrita imitar. Só ficam guardadas (cifradas) se "
                "você clicar em “Salvar meu estilo”."
            )
        )
        self.style_box = _box("Exemplos de como você costuma escrever", 90)
        saved = ctx.data.get(_STYLE_KEY, "")
        self.style_box.setPlainText(saved if isinstance(saved, str) else "")
        save_style = button("Salvar meu estilo", icon="save")
        save_style.clicked.connect(self.save_style)
        forget = button("Esquecer", "danger")
        forget.clicked.connect(self.forget_style)
        style.body.addWidget(self.style_box)
        style.body.addLayout(row(save_style, forget))
        self.style_status = StatusLabel()
        style.body.addWidget(self.style_status)
        self.body.addWidget(style)

        actions = Card()
        actions.body.addWidget(muted(PRIVACY))
        self.check_button = button("Verificar tom")
        self.check_button.clicked.connect(lambda: self.run(False))
        self.rewrite_button = button("Reescrever no meu estilo", "primary", "sparkles")
        self.rewrite_button.clicked.connect(lambda: self.run(True))
        actions.body.addLayout(row(self.rewrite_button, self.check_button))
        self.status = StatusLabel()
        actions.body.addWidget(self.status)
        self.body.addWidget(actions)

        self.result_card = Card("Resultado")
        self.verdict = StatusLabel()
        self.analysis = muted("")
        self.editor_title = muted("")
        self.editor = _box("", 160)
        copy = button("Copiar texto")
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.editor.toPlainText()))
        for widget in (self.verdict, self.analysis, self.editor_title, self.editor):
            self.result_card.body.addWidget(widget)
        self.result_card.body.addLayout(row(copy))
        self.result_card.hide()
        self.body.addWidget(self.result_card)
        self.body.addStretch(1)

    def apply_params(self, params: dict[str, Any]) -> None:
        if isinstance(params.get("texto"), str):
            self.message.setPlainText(params["texto"])
        if isinstance(params.get("contexto"), str):
            self.context.setText(params["contexto"])

    def save_style(self) -> None:
        text = self.style_box.toPlainText().strip()
        if not text:
            self.style_status.show_message("Cole algum exemplo antes de salvar.", "warn")
            return
        if len(text) > logic.MAX_STYLE_CHARS:
            self.style_status.show_message(
                f"Máximo de {logic.MAX_STYLE_CHARS} caracteres.", "error"
            )
            return
        self.ctx.data.set(_STYLE_KEY, text)
        self.ctx.confirm_change()
        self.style_status.show_message("Estilo salvo.", "ok")

    def forget_style(self) -> None:
        had_saved = self.ctx.data.get(_STYLE_KEY) is not None
        self.ctx.data.delete(_STYLE_KEY)
        self.style_box.clear()
        if had_saved:
            self.ctx.confirm_change()
        self.style_status.show_message("Estilo apagado.", "ok")

    def run(self, rewrite: bool) -> asyncio.Task | None:
        if not self.check_button.isEnabled():
            return None
        try:
            request = logic.prepare(
                self.message.toPlainText(),
                context=self.context.text(),
                style=self.style_box.toPlainText(),
                rewrite=rewrite,
            )
        except logic.InputError as error:
            self.status.show_message(str(error), "error")
            return None
        self._set_busy(True)
        self.status.show_message("Enviando à DeepSeek…", "busy")
        return self.ctx.run_async(self._request(request), self._show, self._failed)

    async def _request(self, request: logic.Request) -> logic.Review:
        return await logic.review(self.ctx.deepseek, self.ctx.deepseek_model, request)

    def _set_busy(self, busy: bool) -> None:
        self.check_button.setEnabled(not busy)
        self.rewrite_button.setEnabled(not busy)

    def _show(self, result: logic.Review) -> None:
        self._set_busy(False)
        self.verdict.show_message(logic.TONES[result.tone], _LEVELS[result.tone])
        self.analysis.setText(logic.render_analysis(result))
        self.editor_title.setText(
            "Reescrita (ajuste à vontade antes de usar):"
            if result.rewritten
            else "Sua mensagem original (ajuste à vontade antes de usar):"
        )
        self.editor.setPlainText(result.text)
        self.result_card.show()
        self.status.show_message("Concluído.", "ok")

    def _failed(self, error: Exception) -> None:
        self._set_busy(False)
        message = str(error) if isinstance(error, DeepSeekError) else "Não foi possível concluir."
        self.status.show_message(message, "error")
