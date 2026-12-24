"""Tela do simulador de entrevista (chat)."""

from __future__ import annotations

from collections.abc import Callable, Coroutine, Sequence
from typing import Any

from PySide6.QtGui import QColor, QGuiApplication, QResizeEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QLineEdit,
    QPlainTextEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from featherbox_kit.outgoing import sending
from featherbox_kit.qt import dialogs, theme
from featherbox_kit.qt.ai_panel import AIPanel
from featherbox_kit.qt.widgets import Card, StatusLabel, ToolPage, button, muted, row, subtitle

from . import logic

PRIVACY = (
    "O tema, o contexto e suas respostas vão à API da DeepSeek, fora deste computador, só depois "
    "de você ver a prévia e clicar em “Enviar agora”. Cada envio leva a conversa inteira até ali. "
    "A conversa não é guardada."
)
WAITING = "Aguardando a DeepSeek…"


def _box(name: str, height: int, placeholder: str = "") -> QPlainTextEdit:
    box = QPlainTextEdit()
    box.setAccessibleName(name)
    box.setPlaceholderText(placeholder)
    box.setTabChangesFocus(True)
    box.setMinimumHeight(height)
    return box


class _ScoresTable(QTableWidget):
    """Uma linha por critério, com a altura do conteúdo: quem rola é a tela."""

    def __init__(self) -> None:
        super().__init__(len(logic.CRITERIA), 4)
        self.setAccessibleName("Notas por critério")
        self.setHorizontalHeaderLabels(["Critério", "Nota", "Motivo", "Trecho da sua resposta"])
        self.verticalHeader().hide()
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setTabKeyNavigation(False)
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for column in (0, 1):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)

    def show_scores(self, scores: Sequence[logic.Score]) -> None:
        for index, score in enumerate(scores):
            cells = (
                logic.LABELS[score.criterion],
                logic.render_value(score),
                score.reason or ("A IA não explicou" if score.value is not None else "—"),
                _quote(score),
            )
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if score.unverified and column in (1, 3):
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                    item.setForeground(QColor(theme.current().warn))
                self.setItem(index, column, item)
        self._fit()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._fit()

    def _fit(self) -> None:
        self.resizeRowsToContents()
        header = self.horizontalHeader().sizeHint().height()
        self.setFixedHeight(header + self.verticalHeader().length() + 2 * self.frameWidth())


def _quote(score: logic.Score) -> str:
    if score.quote:
        return f"“{score.quote}”" if score.quote_ok else f"Não conferido: “{score.quote}”"
    return "—" if score.value is None else "Não conferido: a IA não citou nenhum"


class ScoresView(QWidget):
    """Notas da última avaliação, a média com o que ficou fora dela e os avisos."""

    def __init__(self) -> None:
        super().__init__()
        self.title = subtitle("")
        self.table = _ScoresTable()
        self.average = StatusLabel()
        self.warnings = StatusLabel()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        for widget in (self.title, self.table, self.average, muted(logic.OPINION), self.warnings):
            layout.addWidget(widget)
        self.hide()

    def show_result(self, title: str, result: logic.Turn | logic.Summary) -> None:
        self.title.setText(title)
        self.table.show_scores(result.scores)
        left_out = any(score.unverified for score in result.scores)
        self.average.show_message(logic.render_average(result.scores), "warn" if left_out else "")
        self.warnings.show_message("\n".join(result.warnings), "warn")
        self.show()


class InterviewPage(ToolPage):
    """O mesmo painel de IA serve às três ações: iniciar, responder e encerrar.

    Cada ação só monta a prévia; quem envia é o "Enviar agora" do painel. Mudar o que seria enviado
    fecha a prévia.
    """

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.interview: logic.Interview | None = None  # só depois da primeira pergunta
        self.body.addWidget(self._build_setup())
        self.body.addWidget(self._build_chat())
        self.body.addWidget(self._build_sending())
        self.body.addStretch(1)
        self._refresh()

    def _build_setup(self) -> Card:
        card = Card("Preparação")
        self.theme = QLineEdit()
        self.theme.setAccessibleName("Tema da entrevista")
        self.theme.setPlaceholderText("Tema: vaga de analista, banca de TCC, entrevista em inglês…")
        self.context = _box(
            "Contexto da entrevista",
            80,
            "Contexto (opcional): nível, descrição da vaga, resumo do projeto",
        )
        self.context.setFixedHeight(90)
        card.body.addWidget(self.theme)
        card.body.addWidget(self.context)
        return card

    def _build_chat(self) -> Card:
        self.chat_card = Card("Conversa")
        self.transcript = _box("Conversa", 300)
        self.transcript.setReadOnly(True)
        copy = button("Copiar conversa")
        copy.clicked.connect(
            lambda: QGuiApplication.clipboard().setText(self.transcript.toPlainText())
        )
        self.scores = ScoresView()
        self.answer = _box("Sua resposta", 110, "Sua resposta")
        self.chat_card.body.addWidget(self.transcript)
        self.chat_card.body.addLayout(row(copy))
        self.chat_card.body.addWidget(self.scores)
        self.chat_card.body.addWidget(self.answer)
        return self.chat_card

    def _build_sending(self) -> Card:
        card = Card("Envio")
        self.ai = AIPanel(self.ctx, PRIVACY, "Iniciar entrevista", maskable=True)
        self.ai.run_button.clicked.connect(self._start_or_answer)
        self.ai.cancel_button.clicked.connect(self._refresh)
        for field in (self.theme, self.context, self.answer):
            field.textChanged.connect(self.ai.withdraw)
        self.finish_button = button("Encerrar e avaliar")
        self.finish_button.clicked.connect(self.finish)
        self.reset_button = button("Nova entrevista")
        self.reset_button.clicked.connect(self.new_interview)
        card.body.addWidget(self.ai)
        card.body.addLayout(row(self.finish_button, self.reset_button))
        return card

    def apply_params(self, params: dict[str, Any]) -> None:
        if self.interview is not None or self._busy():
            return  # não troca o assunto de uma entrevista em andamento
        if isinstance(params.get("tema"), str):
            self.theme.setText(params["tema"])
        if isinstance(params.get("contexto"), str):
            self.context.setPlainText(params["contexto"])

    def shutdown(self) -> None:
        self.ai.shutdown()

    # -- ações: cada uma só abre a prévia -------------------------------------
    def _start_or_answer(self) -> None:
        if self.interview is None:
            self.start()
        else:
            self.send()

    def start(self) -> None:
        if self.interview is not None or self._busy():
            return
        try:
            interview = logic.Interview(
                self.theme.text(), self.context.toPlainText(), personal=self.ai.mask_personal
            )
            request = interview.start_request()
        except logic.InputError as error:
            self._refuse(error)
            return

        def done(turn: logic.Turn) -> None:
            self.interview = interview
            self.transcript.clear()
            self._append("Entrevistador", turn.question)

        self._propose(request, lambda: interview.start(self.ctx.ai, self.ctx.ai_model), done)

    def send(self) -> None:
        interview = self.interview
        if interview is None or self._busy():
            return
        try:
            answer = interview.check_answer(self.answer.toPlainText())
            request = interview.answer_request(answer)
        except logic.InputError as error:
            self._refuse(error)
            return

        def done(turn: logic.Turn) -> None:
            self._append("Você", answer)
            self._append("Feedback", turn.feedback)
            self._append("Notas", logic.render_scores(turn.scores))
            self._append("Entrevistador", turn.question)
            self.scores.show_result("Notas da sua última resposta", turn)
            self.answer.clear()

        self._propose(
            request, lambda: interview.answer(self.ctx.ai, self.ctx.ai_model, answer), done
        )

    def finish(self) -> None:
        interview = self.interview
        if interview is None or self._busy():
            return
        try:
            request = interview.finish_request()
        except logic.InputError as error:
            self._refuse(error)
            return
        if self._has_unsent_answer() and not dialogs.confirm(
            self,
            "Resposta não enviada",
            "A resposta que você escreveu não foi enviada e ficará fora da avaliação.",
            "Encerrar sem ela",
        ):
            return

        def done(summary: logic.Summary) -> None:
            self._append("Avaliação final", logic.render_summary(summary))
            self.scores.show_result("Notas da entrevista inteira", summary)
            self.ai.status.show_message("Entrevista encerrada.", "ok")

        self._propose(request, lambda: interview.finish(self.ctx.ai, self.ctx.ai_model), done)

    def new_interview(self) -> None:
        if not self._has_unsent_answer() or dialogs.confirm(
            self,
            "Nova entrevista",
            "A resposta que você escreveu e ainda não teve retorno será descartada.",
            "Descartar",
        ):
            self.reset()

    def reset(self) -> None:
        self.ai.withdraw()
        self.ai.cancel()  # a resposta de uma conversa descartada é ignorada
        self.interview = None
        self.transcript.clear()
        self.scores.hide()
        self.answer.clear()
        self.ai.status.clear()
        self.ai.show_usage(None)
        self._refresh()

    # -- estado -------------------------------------------------------------
    def _busy(self) -> bool:
        return not self.ai.cancel_button.isHidden()

    def _has_unsent_answer(self) -> bool:
        talking = self.interview is not None and not self.interview.finished
        return talking and bool(self.answer.toPlainText().strip())

    def _refuse(self, error: logic.InputError) -> None:
        self.ai.withdraw()
        self.ai.status.show_message(str(error), "error")

    def _propose[T: (logic.Turn, logic.Summary)](
        self,
        request: logic.Request,
        call: Callable[[], Coroutine[Any, Any, T]],
        done: Callable[[T], None],
    ) -> None:
        """``call`` envia as mesmas mensagens de ``request``: a lógica as monta do mesmo estado."""
        model = self.ctx.ai_model

        def send() -> Coroutine[Any, Any, T]:
            self._refresh()
            return call()

        def received(result: T) -> None:
            self.ai.show_usage(result.usage, model)
            done(result)
            self._refresh()
            if self.answer.isEnabled():
                self.answer.setFocus()

        self.ai.propose(
            sending([request.messages], request.protected),
            send,
            received,
            lambda _error: self._refresh(),  # o painel já mostrou o erro; a resposta fica na caixa
            model=model,
            waiting=WAITING,
        )

    def _append(self, who: str, text: str) -> None:
        self.transcript.appendPlainText(f"{who}:\n{text}\n")

    def _refresh(self) -> None:
        """Acerta botões e campos. Não chame com a prévia aberta: ela trava o botão do painel."""
        interview, busy = self.interview, self._busy()
        talking = interview is not None and not interview.finished
        for field in (self.theme, self.context):
            field.setEnabled(interview is None and not busy)
        self.chat_card.setVisible(interview is not None)
        self.answer.setEnabled(talking)
        self.answer.setReadOnly(busy)
        self.ai.run_button.setText("Iniciar entrevista" if interview is None else "Enviar resposta")
        self.ai.run_button.setEnabled(not busy and (interview is None or talking))
        self.ai.mask_box.setVisible(interview is None)  # vale para a entrevista inteira
        self.finish_button.setVisible(interview is not None)
        self.finish_button.setEnabled(talking and not busy and interview.answers > 0)
        self.reset_button.setVisible(interview is not None)


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    from .cli import deepseek_client

    context = StandaloneContext("interview_simulator", ai=deepseek_client())
    raise SystemExit(run_page(InterviewPage, context, title="Simulador de entrevista"))
