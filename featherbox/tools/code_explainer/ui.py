"""Tela do explicador de código legado."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from PySide6.QtGui import QFontDatabase, QGuiApplication, QTextCursor
from PySide6.QtWidgets import QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from featherbox_kit.ai import AIError, require_key
from featherbox_kit.qt.ai_panel import AIPanel
from featherbox_kit.qt.widgets import Card, StatusLabel, ToolPage, button, muted, row

from . import followup, logic

PRIVACY = (
    "O código sai deste computador e vai para a API da DeepSeek só depois de você ver o texto "
    "exato e clicar em Enviar agora. Ele nunca é executado."
)
QUESTION_PRIVACY = (
    "A cada pergunta, o código inteiro, o resumo e as perguntas anteriores saem deste computador e "
    "vão para a API da DeepSeek, só depois de você ver o texto exato e clicar em Enviar agora."
)
EFFORT = (
    "A IA analisa o código com esforço alto: a resposta demora mais e gasta mais tokens de saída."
)


def _code_box(placeholder: str, height: int) -> QPlainTextEdit:
    box = QPlainTextEdit()
    box.setPlaceholderText(placeholder)
    box.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
    box.setStyleSheet("font-family: Consolas, 'Courier New', monospace;")
    box.setMinimumHeight(height)
    return box


@dataclass
class _Job:
    """Um envio: o que saiu, o que já voltou e a explicação que ele completa, se houver."""

    source: tuple[str, str]  # código e linguagem
    request: logic.Request
    base: logic.Explanation | None = None
    received: dict[int, logic.Explanation] = field(default_factory=dict)


def _copy_from(box: QPlainTextEdit) -> QPushButton:
    copy = button("Copiar")
    copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(box.toPlainText()))
    return copy


class QuestionCard(Card):
    """Perguntas sobre o código que está na tela. Trocar o código começa outra conversa."""

    def __init__(self, ctx: Any) -> None:
        super().__init__("Perguntas sobre o código")
        self.ctx = ctx
        self._code = self._language = self._summary = ""
        self._thread: followup.Thread | None = None
        self.question = QPlainTextEdit()
        self.question.setPlaceholderText("Por exemplo: o que acontece se a lista vier vazia?")
        self.question.setAccessibleName("Pergunta")
        self.question.setTabChangesFocus(True)
        self.question.setMinimumHeight(70)
        self.question.setMaximumHeight(110)
        self.ai = AIPanel(ctx, QUESTION_PRIVACY, "Perguntar", maskable=True)
        self.ai.run_button.clicked.connect(self.ask)
        self.question.textChanged.connect(self.ai.withdraw)
        self.answers = _code_box("", 260)
        self.answers.setReadOnly(True)
        self.answers.setAccessibleName("Respostas")
        self.result = QWidget()
        layout = QVBoxLayout(self.result)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.answers)
        layout.addWidget(muted("Gerado por IA: confira antes de confiar."))
        layout.addLayout(row(_copy_from(self.answers)))
        self.result.hide()
        for widget in (self.question, self.ai, self.result):
            self.body.addWidget(widget)

    def set_source(self, code: str, language: str) -> None:
        self.ai.withdraw()
        self._language = language
        if code != self._code:
            self._code, self._summary = code, ""
            if self._thread is not None and self._thread.turns:
                self._append("O código mudou: a conversa anterior terminou aqui.")
            self._thread = None

    def set_summary(self, summary: str) -> None:
        """O resumo da explicação deste código, que passa a ir junto."""
        self.ai.withdraw()
        self._summary = summary

    def ask(self) -> None:
        """Mostra o que sairia; quem envia é o Enviar agora."""
        if not self.ai.cancel_button.isHidden():
            return  # há um pedido em andamento
        try:
            thread = self._thread or followup.Thread(self._code)
            thread.language, thread.summary = self._language, self._summary
            question = thread.prepare(self.question.toPlainText(), personal=self.ai.mask_personal)
            require_key(self.ctx.ai)
        except (logic.InputError, AIError) as error:
            self.ai.status.show_message(str(error), "error")
            return
        self._thread = thread
        model = self.ctx.ai_model
        self.ai.propose(
            question.sending(),
            lambda: followup.ask(self.ctx.ai, model, question),
            lambda answer: self._done(thread, question, answer),
            model=model,
            waiting="Enviando à DeepSeek… pode levar alguns minutos.",
        )
        self.ai.summary.setText(f"{question.coverage}\n{self.ai.summary.text()}\n{EFFORT}")

    def _done(
        self, thread: followup.Thread, question: followup.Question, answer: followup.Answer
    ) -> None:
        self.ai.show_usage(answer.usage, answer.model)
        thread.remember(question.text, answer)
        text = followup.render(question, answer)
        if thread is not self._thread:
            text = f"Resposta sobre o código anterior.\n\n{text}"
        self._append(text)
        if self.question.toPlainText().strip() == question.text:
            self.question.clear()
        if answer.warnings:
            self.ai.status.show_message("Resposta recebida, mas há o que conferir nela.", "warn")
        else:
            self.ai.status.show_message("Resposta recebida.", "ok")

    def _append(self, text: str) -> None:
        """Acrescenta no fim e deixa à vista o começo do que chegou."""
        before = self.answers.toPlainText()
        start = len(before.encode("utf-16-le")) // 2  # o cursor conta em UTF-16
        self.answers.setPlainText(f"{before}\n\n{'─' * 30}\n\n{text}" if before else text)
        self.result.show()
        cursor = self.answers.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self.answers.setTextCursor(cursor)
        cursor.setPosition(start + 34 if before else 0)
        self.answers.setTextCursor(cursor)


class CodeExplainerPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self._sent: _Job | None = None
        self._result: tuple[tuple[str, str], logic.Explanation] | None = None

        source = Card("Código")
        self.language = QLineEdit()
        self.language.setPlaceholderText("Linguagem (opcional): Python, COBOL, SQL…")
        self.code = _code_box("Cole aqui o trecho confuso ou sem comentários", 220)
        self.code.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.ai = AIPanel(ctx, PRIVACY, "Explicar", maskable=True)
        self.run_button, self.status = self.ai.run_button, self.ai.status
        self.run_button.clicked.connect(self.explain)
        self.ai.cancel_button.clicked.connect(self._keep_received)
        self.code.setAccessibleName("Código")
        self.code.textChanged.connect(self._source_changed)
        self.language.textChanged.connect(self._source_changed)
        source.body.addWidget(self.language)
        source.body.addWidget(self.code)
        source.body.addWidget(self.ai)
        self.body.addWidget(source)

        self.result_card = Card("Explicação")
        self.notice = StatusLabel()
        self.missing_button = button("")
        self.missing_button.clicked.connect(self.explain_missing)
        self.output = _code_box("", 360)
        self.output.setReadOnly(True)
        self.output.setAccessibleName("Explicação linha a linha")
        self.result_card.body.addWidget(self.notice)
        self.result_card.body.addLayout(row(self.missing_button))
        self.result_card.body.addWidget(self.output)
        self.result_card.body.addWidget(muted("Gerado por IA: confira antes de confiar."))
        self.result_card.body.addLayout(row(_copy_from(self.output)))
        self.result_card.hide()
        self.body.addWidget(self.result_card)
        self.questions = QuestionCard(ctx)
        self.body.addWidget(self.questions)
        self.body.addStretch(1)

    def apply_params(self, params: dict[str, Any]) -> None:
        if isinstance(params.get("codigo"), str):
            self.code.setPlainText(params["codigo"])
        if isinstance(params.get("linguagem"), str):
            self.language.setText(params["linguagem"])

    # -- pedido ----------------------------------------------------------------
    def _source(self) -> tuple[str, str]:
        return self.code.toPlainText(), self.language.text()

    def explain(self) -> None:
        """Mostra o que sairia; quem envia é o Enviar agora."""
        self._propose()

    def explain_missing(self) -> None:
        """Mostra só o que falta explicar, para completar o que já está na tela."""
        if self._result is not None and self._result[0] == self._source():
            self._propose(self._result[1])

    def _propose(self, base: logic.Explanation | None = None) -> None:
        if not self.ai.cancel_button.isHidden():
            return  # há um pedido em andamento
        source = self._source()
        try:
            request = logic.prepare(
                *source, only=base.missing if base else (), personal=self.ai.mask_personal
            )
            require_key(self.ctx.ai)
        except (logic.InputError, AIError) as error:
            self.status.show_message(str(error), "error")
            return
        job = _Job(source, request, base)
        model = self.ctx.ai_model

        async def send() -> logic.Explanation:
            self._sent = job
            return await logic.explain(
                self.ctx.ai,
                model,
                request,
                received=job.received,
                on_progress=self.ai.show_progress,
            )

        self.ai.propose(
            request.sending(),
            send,
            self._done,
            model=model,
            waiting="Enviando à DeepSeek… pode levar alguns minutos.",
        )
        self.ai.summary.setText(f"{self.ai.summary.text()}\n{EFFORT}")

    def _done(self, result: logic.Explanation) -> None:
        self.ai.show_usage(result.usage, result.model)
        self._receive(result)
        if self._result[1].problems:
            self.status.show_message("Resposta recebida, mas há o que conferir abaixo.", "warn")
        else:
            self.status.show_message("Concluído.", "ok")

    def _keep_received(self) -> None:
        """Cancelou no meio de um código longo: os blocos que já chegaram foram pagos."""
        if self._sent is not None and self._sent.received:
            request, received = self._sent.request, self._sent.received
            # Um deles já tinha saído, e pode ser cobrado: não diga que nenhum foi enviado.
            reason = "Cancelado antes de a resposta chegar."
            result = logic.collect(
                request, received, dict.fromkeys(range(len(request.blocks)), reason)
            )
            self.ai.show_usage(result.usage, result.model)
            self._receive(result)

    def _receive(self, result: logic.Explanation) -> None:
        job, self._sent = self._sent, None
        if job.base is not None:
            result = logic.merge(job.base, result)
        self._result = job.source, result
        self.output.setPlainText(logic.render(result))
        self.result_card.show()
        if job.source[0] == self.code.toPlainText():
            self.questions.set_summary(result.summary)
        self._refresh()

    def shutdown(self) -> None:
        self.ai.shutdown()
        self.questions.ai.shutdown()

    # -- tela ------------------------------------------------------------------
    def _source_changed(self) -> None:
        self.ai.withdraw()
        self.questions.set_source(*self._source())
        self._refresh()

    def _refresh(self) -> None:
        """O aviso e o botão do que faltou dependem de o código ainda ser o que foi explicado."""
        if self._result is None:
            return
        source, result = self._result
        current = source == self._source()
        problems = list(result.problems)
        if not current:
            problems.insert(0, "O código ou a linguagem mudou: esta explicação é do anterior.")
        self.notice.show_message("\n".join(problems), "warn")
        self.notice.setVisible(bool(problems))
        self.missing_button.setText(f"Explicar as linhas que faltaram ({len(result.missing)})")
        self.missing_button.setVisible(current and bool(result.missing))


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    from .cli import deepseek_client

    context = StandaloneContext("code_explainer", ai=deepseek_client())
    raise SystemExit(run_page(CodeExplainerPage, context, title="Explicador de código legado"))
