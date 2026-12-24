"""Tela do simulador de entrevista (chat)."""

from __future__ import annotations

import logging
from collections.abc import Callable, Coroutine, Sequence
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QResizeEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QHeaderView,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from featherbox_kit.data import MemoryData
from featherbox_kit.files import FileError
from featherbox_kit.outgoing import sending
from featherbox_kit.qt import dialogs, theme
from featherbox_kit.qt.ai_panel import AIPanel
from featherbox_kit.qt.widgets import Card, StatusLabel, ToolPage, button, muted, row, subtitle

from . import history, logic
from .voice_panel import SpokenText, VoicePanel

_log = logging.getLogger(__name__)

PRIVACY = (
    "O tema, o contexto e suas respostas vão à API da DeepSeek, fora deste computador, só depois "
    "de você ver a prévia e clicar em “Enviar agora”. Cada envio leva a conversa inteira até ali. "
    "A conversa só é guardada se você marcar “Guardar esta entrevista”."
)
KEEP_NOTE = (
    "Guarda tema, perguntas, respostas, notas e avaliação; o contexto, não. Se você parar no meio, "
    "fica o que já foi respondido, como incompleta."
)
STORED = (
    "Ficam junto dos dados desta ferramenta, onde este programa guarda os dele. Se ele fizer "
    "cópias de segurança, elas vão junto, e apagar aqui não muda as cópias já feitas."
)
IN_MEMORY = "Aqui elas ficam só na memória: somem quando a janela fechar."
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
        self.setHorizontalHeaderLabels(["Critério", "Nota", "Motivo", "Trecho"])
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
                logic.render_value(score).replace(" (", "\n("),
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


def _problem(error: Exception) -> str:
    """O que dizer de uma falha ao ler ou gravar; do erro inesperado, só o tipo vai para o log."""
    if isinstance(error, FileError | logic.InputError):
        return str(error)
    _log.error("Falha nas entrevistas guardadas: %s", type(error).__name__)
    return "Não foi possível ler ou gravar as entrevistas."


class HistoryCard(Card):
    """Entrevistas guardadas: lista, leitura como texto puro e exclusão definitiva."""

    removed = Signal()

    def __init__(self, ctx: Any) -> None:
        super().__init__("Entrevistas guardadas")
        self.ctx = ctx
        self._saved: list[tuple[str, logic.SavedInterview]] = []
        self._unreadable = 0
        self.list = QListWidget()
        self.list.setAccessibleName("Entrevistas guardadas")
        self.list.setFixedHeight(130)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.currentRowChanged.connect(self._open)
        self.viewer = _box("Entrevista selecionada", 260)
        self.viewer.setReadOnly(True)
        self.remove_button = button("Apagar esta", "danger")
        self.remove_button.clicked.connect(self.remove_current)
        self.clear_button = button("Apagar todas", "danger")
        self.clear_button.clicked.connect(self.remove_all)
        self.status = StatusLabel()
        self.empty = muted("Nenhuma entrevista guardada.")
        in_memory = type(ctx.data) is MemoryData
        for widget in (muted(IN_MEMORY if in_memory else STORED), self.empty, self.list):
            self.body.addWidget(widget)
        self.body.addWidget(self.viewer)
        self.body.addLayout(row(self.remove_button, self.clear_button))
        self.body.addWidget(self.status)
        self.reload()

    def reload(self) -> None:
        self.status.clear()
        try:
            self._saved = history.saved(self.ctx.data)
            self._unreadable = history.unreadable(self.ctx.data)
        except Exception as error:  # um arquivo estragado não pode impedir a entrevista
            self._saved, self._unreadable = [], 0
            self.status.show_message(_problem(error), "error")
        self.list.blockSignals(True)
        self.list.clear()
        self.list.addItems([_title(interview) for _, interview in self._saved])
        self.list.blockSignals(False)
        self._open(-1)
        self.list.setVisible(bool(self._saved))
        self.empty.setVisible(not self._saved and not self._unreadable)
        self.clear_button.setVisible(bool(self._saved or self._unreadable))
        if self._unreadable:
            self.status.show_message(
                f"Registros que não puderam ser lidos: {self._unreadable}. Continuam guardados; "
                "“Apagar todas” também os apaga.",
                "warn",
            )

    def _open(self, index: int) -> None:
        shown = 0 <= index < len(self._saved)
        self.viewer.setPlainText(logic.render_saved(self._saved[index][1]) if shown else "")
        self.viewer.setVisible(shown)
        self.remove_button.setVisible(shown)

    def remove_current(self) -> None:
        index = self.list.currentRow()
        if not 0 <= index < len(self._saved):
            return
        item_id, interview = self._saved[index]
        self._remove(
            "Apagar entrevista",
            f"Apagar em definitivo a entrevista “{_title(interview)}”?",
            lambda: history.remove(self.ctx.data, item_id),
            "Entrevista apagada.",
        )

    def remove_all(self) -> None:
        count = len(self._saved) + self._unreadable
        self._remove(
            "Apagar todas",
            f"Apagar em definitivo tudo o que está guardado aqui? Entrevistas: {count}.",
            lambda: history.clear(self.ctx.data),
            "Todas as entrevistas foram apagadas.",
        )

    def _remove(self, title: str, question: str, action: Callable[[], Any], done: str) -> None:
        if not dialogs.confirm(self, title, f"{question} Não dá para desfazer.", "Apagar"):
            return
        try:
            action()
        except Exception as error:
            self.status.show_message(_problem(error), "error")
            return
        self.ctx.confirm_change()
        self.reload()
        if self.status.isHidden():
            self.status.show_message(done, "ok")
        self.removed.emit()


def _title(interview: logic.SavedInterview) -> str:
    state = "" if interview.summary else " (incompleta)"
    return f"{interview.when:%d/%m/%Y %H:%M} · {' '.join(interview.theme.split())}{state}"


class InterviewPage(ToolPage):
    """O mesmo painel de IA serve às três ações: iniciar, responder e encerrar.

    Cada ação só monta a prévia; quem envia é o "Enviar agora" do painel. Mudar o que seria enviado
    fecha a prévia.
    """

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.interview: logic.Interview | None = None  # só depois da primeira pergunta
        self.summary: logic.Summary | None = None
        self.saved_id: str | None = None  # a entrevista da tela, se já foi guardada
        self.body.addWidget(self._build_setup())
        self.body.addWidget(self._build_chat())
        self.voice = VoicePanel(ctx)
        self.spoken = SpokenText(self.answer)
        self.body.addWidget(self.voice)
        self.body.addWidget(self._build_sending())
        self.voice.text_ready.connect(self._spoken)
        self.voice.busy_changed.connect(self._voice_changed)
        self.history = HistoryCard(ctx)
        self.history.removed.connect(self._saved_removed)
        self.body.addWidget(self.history)
        self.body.addStretch(1)
        self._unsubscribe = ctx.data_restored.subscribe(self.history.reload)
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
        self.ai.send_button.clicked.connect(self._refresh)  # já trava a voz e os campos
        for field in (self.theme, self.context, self.answer):
            field.textChanged.connect(self.ai.withdraw)
        self.finish_button = button("Encerrar e avaliar")
        self.finish_button.clicked.connect(self.finish)
        self.reset_button = button("Nova entrevista")
        self.reset_button.clicked.connect(self.new_interview)
        card.body.addWidget(self.ai)
        card.body.addLayout(row(self.finish_button, self.reset_button))
        self.keep = QCheckBox("Guardar esta entrevista")
        self.keep.setAccessibleDescription(KEEP_NOTE)
        self.keep.toggled.connect(self._keep_toggled)
        self.keep_note = muted(KEEP_NOTE)
        card.body.addWidget(self.keep)
        card.body.addWidget(self.keep_note)
        return card

    def apply_params(self, params: dict[str, Any]) -> None:
        if self.interview is not None or self._busy():
            return  # não troca o assunto de uma entrevista em andamento
        if isinstance(params.get("tema"), str):
            self.theme.setText(params["tema"])
        if isinstance(params.get("contexto"), str):
            self.context.setPlainText(params["contexto"])

    def on_show(self) -> None:
        self.voice.reload()

    def shutdown(self) -> None:
        self.voice.shutdown()  # primeiro: desliga o microfone
        self.ai.shutdown()
        self._unsubscribe()
        if problem := self._save():
            self.ctx.notify("A entrevista não foi guardada", problem)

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
        if interview is None or self._busy() or self.voice.busy:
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
            self.voice.cancel()  # um som que não virou texto era desta resposta

        self._propose(
            request, lambda: interview.answer(self.ctx.ai, self.ctx.ai_model, answer), done
        )

    def finish(self) -> None:
        interview = self.interview
        if interview is None or self._busy() or self.voice.busy:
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
            self.summary = summary
            self.voice.cancel()
            self.ai.status.show_message("Entrevista encerrada.", "ok")
            self._save_and_show()

        self._propose(request, lambda: interview.finish(self.ctx.ai, self.ctx.ai_model), done)

    def new_interview(self) -> None:
        self.voice.stop()  # o microfone não fica ligado durante a pergunta
        if not self._has_unsent_answer() or dialogs.confirm(
            self,
            "Nova entrevista",
            "A resposta que você escreveu e ainda não teve retorno será descartada.",
            "Descartar",
        ):
            self.reset()

    def reset(self) -> None:
        self.ai.withdraw()
        if not self._save_and_show():
            return  # a conversa fica na tela; desmarcar a opção libera o descarte
        self.ai.cancel()  # a resposta de uma conversa descartada é ignorada
        self.voice.cancel()
        self.interview = self.summary = self.saved_id = None
        self.keep.setChecked(False)  # a escolha não passa para a próxima entrevista
        self.transcript.clear()
        self.scores.hide()
        self.answer.clear()
        self.ai.status.clear()
        self.ai.show_usage(None)
        self._refresh()

    # -- voz ------------------------------------------------------------------
    def _voice_changed(self, busy: bool) -> None:
        if busy:
            self.ai.withdraw()  # a resposta vai mudar
        self._refresh()

    def _spoken(self, text: str, replace: bool) -> None:
        """A fala entra na resposta e a prévia abre. Enviar continua sendo um clique."""
        if self.interview is None or self.interview.finished:
            return
        self.spoken.put(text, replace=replace)
        self._refresh()  # antes da prévia
        self.send()

    # -- guardar --------------------------------------------------------------
    def _save(self) -> str:
        """Guarda a entrevista se a opção estiver marcada, uma vez só. Devolve o problema, ou ""."""
        interview = self.interview
        if not self.keep.isChecked() or self.saved_id or not interview or not interview.answers:
            return ""
        try:
            record = logic.to_record(interview, self.summary)
            self.saved_id = history.save(self.ctx.data, record)
        except Exception as error:
            return _problem(error)
        return ""

    def _save_and_show(self) -> bool:
        before = self.saved_id
        if problem := self._save():
            self.ai.status.show_message(f"A entrevista não foi guardada. {problem}", "error")
            return False
        if self.saved_id != before:
            self.ctx.confirm_change()
            self.history.reload()
            self.ai.status.show_message("Entrevista guardada.", "ok")
        return True

    def _keep_toggled(self) -> None:
        if self.interview is not None and self.interview.finished:  # marcada depois do fim
            self._save_and_show()
            self._refresh()

    def _saved_removed(self) -> None:
        """Se a apagada é a da tela, a opção volta desmarcada, para ela não ser guardada de novo."""
        if self.saved_id and self.ctx.data.item(history.COLLECTION, self.saved_id) is None:
            self.keep.setChecked(False)
            self.saved_id = None
            self._refresh()

    # -- estado -------------------------------------------------------------
    def _busy(self) -> bool:
        return not self.ai.cancel_button.isHidden()

    def _has_unsent_answer(self) -> bool:
        talking = self.interview is not None and not self.interview.finished
        return talking and (bool(self.answer.toPlainText().strip()) or self.voice.holding)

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
        self.answer.setVisible(talking)
        self.answer.setReadOnly(busy)
        self.ai.run_button.setText("Iniciar entrevista" if interview is None else "Enviar resposta")
        speaking = self.voice.busy
        self.voice.set_available(talking, talking and not busy, self.spoken.exists)
        self.ai.run_button.setEnabled(not busy and not speaking and (interview is None or talking))
        self.ai.run_button.setVisible(interview is None or talking)
        self.ai.mask_box.setVisible(interview is None)  # vale para a entrevista inteira
        self.finish_button.setVisible(interview is not None)
        self.finish_button.setEnabled(
            talking and not busy and not speaking and interview.answers > 0
        )
        self.reset_button.setVisible(interview is not None)
        self.keep.setVisible(interview is not None)
        self.keep_note.setVisible(interview is not None)
        self.keep.setEnabled(self.saved_id is None)


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    from .cli import deepseek_client

    context = StandaloneContext("interview_simulator", ai=deepseek_client())
    raise SystemExit(run_page(InterviewPage, context, title="Simulador de entrevista"))
