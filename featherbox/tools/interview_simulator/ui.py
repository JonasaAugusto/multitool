"""Tela do simulador de entrevista (chat)."""

from __future__ import annotations

import asyncio
from typing import Any

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QLineEdit, QPlainTextEdit

from featherbox_kit.ai import AIError
from featherbox_kit.qt.widgets import Card, StatusLabel, ToolPage, button, muted, row

from . import logic

PRIVACY = (
    "Ao clicar em iniciar, enviar ou encerrar, o tema, o contexto e suas respostas são enviados "
    "à API da DeepSeek e saem deste computador. Evite dados pessoais ou sigilosos. A conversa "
    "não é guardada pelo app."
)


def _box(placeholder: str, height: int) -> QPlainTextEdit:
    box = QPlainTextEdit()
    box.setPlaceholderText(placeholder)
    box.setTabChangesFocus(True)
    box.setMinimumHeight(height)
    return box


class InterviewPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.interview: logic.Interview | None = None
        self.task: asyncio.Task | None = None

        setup = Card("Preparação")
        self.theme = QLineEdit()
        self.theme.setPlaceholderText("Tema: vaga de analista, banca de TCC, entrevista em inglês…")
        self.context = _box("Contexto (opcional): nível, descrição da vaga, resumo do projeto", 80)
        self.context.setFixedHeight(90)
        self.start_button = button("Iniciar entrevista", "primary", "play")
        self.start_button.clicked.connect(self.start)
        setup.body.addWidget(self.theme)
        setup.body.addWidget(self.context)
        setup.body.addWidget(muted(PRIVACY))
        setup.body.addLayout(row(self.start_button))
        self.status = StatusLabel()
        setup.body.addWidget(self.status)
        self.body.addWidget(setup)

        self.chat_card = Card("Conversa")
        self.transcript = _box("", 300)
        self.transcript.setReadOnly(True)
        self.answer = _box("Sua resposta", 110)
        self.send_button = button("Enviar resposta", "primary")
        self.send_button.clicked.connect(self.send)
        self.finish_button = button("Encerrar e avaliar")
        self.finish_button.clicked.connect(self.finish)
        reset = button("Nova entrevista")
        reset.clicked.connect(self.reset)
        copy = button("Copiar conversa")
        copy.clicked.connect(
            lambda: QGuiApplication.clipboard().setText(self.transcript.toPlainText())
        )
        self.chat_card.body.addWidget(self.transcript)
        self.chat_card.body.addWidget(self.answer)
        self.chat_card.body.addLayout(row(self.send_button, self.finish_button, reset, copy))
        # Repetido aqui para o erro aparecer perto dos botões do chat.
        self.chat_status = StatusLabel()
        self.chat_card.body.addWidget(self.chat_status)
        self.chat_card.hide()
        self.body.addWidget(self.chat_card)
        self.body.addStretch(1)

    def apply_params(self, params: dict[str, Any]) -> None:
        if self.interview is not None:
            return  # não troca o assunto de uma entrevista em andamento
        if isinstance(params.get("tema"), str):
            self.theme.setText(params["tema"])
        if isinstance(params.get("contexto"), str):
            self.context.setPlainText(params["contexto"])

    # -- ações --------------------------------------------------------------
    def start(self) -> asyncio.Task | None:
        if self.interview is not None:
            return None
        try:
            interview = logic.Interview(self.theme.text(), self.context.toPlainText())
        except logic.InputError as error:
            self.status.show_message(str(error), "error")
            return None
        self.interview = interview
        self._set_setup_enabled(False)
        self.status.show_message("Preparando a primeira pergunta…", "busy")

        async def call() -> logic.Turn:
            return await interview.start(self.ctx.ai, self.ctx.ai_model)

        def failed(error: Exception) -> None:
            self.interview = None
            self._set_setup_enabled(True)
            self.status.show_message(_message(error), "error")

        self.task = self.ctx.run_async(call(), self._show_first, failed)
        return self.task

    def send(self) -> asyncio.Task | None:
        interview = self.interview
        if interview is None or self._busy():
            return None
        try:
            answer = interview.check_answer(self.answer.toPlainText())
        except logic.InputError as error:
            self.chat_status.show_message(str(error), "error")
            return None

        async def call() -> logic.Turn:
            return await interview.answer(self.ctx.ai, self.ctx.ai_model, answer)

        def done(turn: logic.Turn) -> None:
            self._append("Você", answer)
            self._append("Feedback", turn.feedback)
            self._append("Entrevistador", turn.question)
            self.answer.clear()
            self._set_chat_busy(False)
            self.chat_status.clear()

        return self._run(call(), done)

    def finish(self) -> asyncio.Task | None:
        interview = self.interview
        if interview is None or self._busy() or interview.finished:
            return None
        if not interview.answers:
            self.chat_status.show_message("Responda ao menos uma pergunta antes.", "warn")
            return None

        async def call() -> logic.Summary:
            return await interview.finish(self.ctx.ai, self.ctx.ai_model)

        def done(summary: logic.Summary) -> None:
            self._append("Avaliação final", logic.render_summary(summary))
            self._set_chat_busy(False)
            self.chat_status.show_message("Entrevista encerrada.", "ok")

        return self._run(call(), done)

    def reset(self) -> None:
        if self.task is not None:
            self.task.cancel()  # a resposta de uma conversa descartada é ignorada
            self.task = None
        self.interview = None
        self.transcript.clear()
        self.answer.clear()
        self.chat_status.clear()
        self.status.clear()
        self.chat_card.hide()
        self._set_setup_enabled(True)

    # -- estado -------------------------------------------------------------
    def _busy(self) -> bool:
        return self.task is not None and not self.task.done()

    def _run(self, coroutine, done) -> asyncio.Task:
        self._set_chat_busy(True)
        self.chat_status.show_message("Aguardando a DeepSeek…", "busy")

        def failed(error: Exception) -> None:
            self._set_chat_busy(False)
            self.chat_status.show_message(_message(error), "error")

        self.task = self.ctx.run_async(coroutine, done, failed)
        return self.task

    def _show_first(self, turn: logic.Turn) -> None:
        self.status.clear()
        self.transcript.clear()
        self._append("Entrevistador", turn.question)
        self.chat_card.show()
        self._set_chat_busy(False)
        self.chat_status.clear()

    def _append(self, who: str, text: str) -> None:
        self.transcript.appendPlainText(f"{who}:\n{text}\n")

    def _set_setup_enabled(self, enabled: bool) -> None:
        for widget in (self.theme, self.context, self.start_button):
            widget.setEnabled(enabled)

    def _set_chat_busy(self, busy: bool) -> None:
        interview = self.interview
        open_chat = interview is not None and not interview.finished
        self.answer.setEnabled(open_chat)
        self.answer.setReadOnly(busy)
        self.send_button.setEnabled(open_chat and not busy)
        self.finish_button.setEnabled(open_chat and not busy and interview.answers > 0)


def _message(error: Exception) -> str:
    if isinstance(error, AIError | logic.InputError):
        return str(error)
    return "Não foi possível concluir. Tente de novo."


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    from .cli import deepseek_client

    context = StandaloneContext("interview_simulator", ai=deepseek_client())
    raise SystemExit(run_page(InterviewPage, context, title="Simulador de entrevista"))
