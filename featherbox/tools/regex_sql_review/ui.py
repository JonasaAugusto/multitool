"""Tela do revisor de regex e SQL."""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Callable
from typing import Any

from PySide6.QtGui import QFontDatabase, QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QHeaderView,
    QPlainTextEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from featherbox_kit.ai import AIError, require_key
from featherbox_kit.qt.ai_panel import AIPanel
from featherbox_kit.qt.widgets import Card, StatusLabel, ToolPage, button, muted, row

from . import logic, suggestion, tester

_log = logging.getLogger(__name__)

NOTICE = (
    "O trecho, o banco ou motor, as opções da regex e o contexto vão para a API da DeepSeek, só "
    "depois de você conferir a prévia. CPF, CNPJ, e-mail e telefone escritos por extenso são "
    "mascarados; o que só descreve um formato, como \\d{3}, fica na regex."
)
LOCAL = (
    "Roda neste computador, sem IA. O texto de teste e os exemplos não são enviados. "
    "Os mesmos exemplos conferem a versão que a IA sugerir."
)
CAUTION = "O SQL nunca é executado aqui. A IA pode errar: revise a sugestão antes de usar."
STALE = "Os exemplos ou as opções mudaram: confira a sugestão de novo."
_LEVELS = {suggestion.PASSED: "ok", suggestion.UNCHECKED: "warn", suggestion.FAILED: "error"}


def _code_edit(placeholder: str, height: int, read_only: bool = False) -> QPlainTextEdit:
    edit = QPlainTextEdit()
    edit.setPlaceholderText(placeholder)
    edit.setMinimumHeight(height)
    edit.setReadOnly(read_only)
    edit.setTabChangesFocus(True)
    edit.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
    return edit


def _titled(title: str, edit: QPlainTextEdit) -> QWidget:
    edit.setAccessibleName(title)
    box = QWidget()
    layout = QVBoxLayout(box)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(4)
    layout.addWidget(muted(title))
    layout.addWidget(edit)
    return box


class RegexSqlReviewPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.task: asyncio.Task | None = None  # o teste ou a conferência, nunca o pedido à IA
        self._stop: threading.Event | None = None  # acionar encerra o processo do teste
        self._job_status: StatusLabel | None = None  # onde o trabalho em andamento fala
        self._reviewed: tuple[logic.Review, str, str] | None = None  # revisão, original, motor
        self.body.addWidget(self._build_source())
        self.test_card = self._build_tester()
        self.body.addWidget(self.test_card)
        self.body.addWidget(self._build_result())
        self.body.addStretch(1)

        self.kind.currentIndexChanged.connect(self._kind_changed)
        for signal in (
            self.kind.currentIndexChanged,
            self.dialect.currentTextChanged,
            self.code.textChanged,
            self.context.textChanged,
            *(box.toggled for box in self.flags.values()),
        ):
            signal.connect(self.ai.withdraw)
        for signal in (self.code.textChanged, self.dialect.currentTextChanged):
            signal.connect(self._clear_test)
        for signal in (
            self.sample.textChanged,
            self.accept.textChanged,
            self.reject.textChanged,
            *(box.toggled for box in self.flags.values()),
        ):
            signal.connect(self._examples_changed)

    # -- montagem ----------------------------------------------------------------
    def _build_source(self) -> Card:
        card = Card("Trecho")
        self.kind = QComboBox()
        self.kind.setAccessibleName("Tipo do trecho")
        for value, label in logic.KINDS.items():
            self.kind.addItem(label, value)
        self.dialect = QComboBox()
        self.dialect.setAccessibleName("Banco ou motor")
        self.dialect.setEditable(True)
        self.dialect.addItems(logic.DIALECTS)
        self.dialect.lineEdit().setPlaceholderText("Banco ou motor (opcional)")
        self.dialect.lineEdit().setMaxLength(logic.MAX_DIALECT_CHARS)
        self.dialect.setMinimumWidth(220)
        card.body.addLayout(row(self.kind, self.dialect))
        self.code = _code_edit("SELECT … ou ^(\\d+)…", 160)
        self.code.setAccessibleName("Regex ou SQL")
        card.body.addWidget(self.code)
        self.context = QPlainTextEdit()
        self.context.setAccessibleName("Contexto")
        self.context.setPlaceholderText(
            "Contexto (opcional, vai junto para a IA): tabelas, índices, volume…"
        )
        self.context.setTabChangesFocus(True)
        self.context.setFixedHeight(80)
        card.body.addWidget(self.context)
        self.ai = AIPanel(self.ctx, NOTICE, "Revisar com IA", maskable=True)
        self.ai.run_button.clicked.connect(self.review)
        card.body.addWidget(self.ai)
        return card

    def _build_tester(self) -> Card:
        card = Card("Testar a regex no computador")
        card.body.addWidget(muted(LOCAL))
        self.flags = {flag: QCheckBox(label) for flag, (_, label) in tester.FLAGS.items()}
        boxes = list(self.flags.values())
        card.body.addLayout(row(*boxes[:2]))
        card.body.addLayout(row(*boxes[2:]))
        self.sample = _code_edit("Cole um texto para ver o que a regex encontra.", 90)
        self.sample.setMaximumHeight(130)
        card.body.addWidget(_titled("Texto de teste", self.sample))
        self.accept = _code_edit("Um exemplo por linha", 80)
        self.reject = _code_edit("Um exemplo por linha", 80)
        self.accept.setMaximumHeight(100)
        self.reject.setMaximumHeight(100)
        card.body.addLayout(
            row(
                _titled("Devem casar", self.accept),
                _titled("Não devem casar", self.reject),
                stretch=False,
            )
        )
        self.test_button = button("Testar")
        self.test_button.clicked.connect(self.test)
        self.stop_button = button("Parar", icon="stop")
        self.stop_button.clicked.connect(self.stop)
        self.stop_button.setEnabled(False)
        card.body.addLayout(row(self.test_button, self.stop_button))
        self.test_status = StatusLabel()
        card.body.addWidget(self.test_status)
        self.engine = muted("")
        self.engine.hide()
        card.body.addWidget(self.engine)
        self.table = QTableWidget(0, 3)
        self.table.setAccessibleName("Casamentos no texto de teste")
        self.table.setHorizontalHeaderLabels(["Posição", "Casamento", "Grupos"])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setTabKeyNavigation(False)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setMinimumHeight(170)
        self.table.hide()
        card.body.addWidget(self.table)
        return card

    def _build_result(self) -> Card:
        card = Card("Análise")
        self.output = _code_edit("A explicação aparece aqui.", 280, read_only=True)
        self.output.setAccessibleName("Análise da IA")
        card.body.addWidget(self.output)
        self.copy_review = button("Copiar análise")
        self.copy_review.clicked.connect(lambda: self._copy(self.output))
        card.body.addLayout(row(self.copy_review))
        self.suggestion = _code_edit("Versão sugerida, se houver.", 100, read_only=True)
        self.suggestion.setMaximumHeight(130)
        card.body.addWidget(_titled("Versão sugerida", self.suggestion))
        self.verdict = StatusLabel()  # antes do botão de copiar: a diferença precisa ser vista
        card.body.addWidget(self.verdict)
        self.copy_suggestion = button("Copiar sugestão")
        self.copy_suggestion.clicked.connect(lambda: self._copy(self.suggestion))
        self.copy_suggestion.setEnabled(False)
        self.check_button = button("Conferir de novo")
        self.check_button.clicked.connect(self.check_suggestion)
        self.check_button.hide()
        card.body.addLayout(row(self.copy_suggestion, self.check_button))
        self.copied = StatusLabel()
        card.body.addWidget(self.copied)
        card.body.addWidget(muted(CAUTION))
        return card

    def apply_params(self, params: dict[str, Any]) -> None:
        """Só preenche os campos: testar e enviar continuam dependendo do clique."""
        if isinstance(params.get("texto"), str):
            self.code.setPlainText(params["texto"])
        index = self.kind.findData(params.get("tipo"))
        if index >= 0:
            self.kind.setCurrentIndex(index)
        if isinstance(params.get("dialeto"), str):
            self.dialect.setCurrentText(params["dialeto"][: logic.MAX_DIALECT_CHARS])

    # -- teste, sem IA -----------------------------------------------------------
    def _chosen_flags(self) -> tuple[str, ...]:
        return tuple(flag for flag, box in self.flags.items() if box.isChecked())

    def _code(self) -> str:
        """A quebra de linha no fim vem de colar o texto; não é da regex."""
        return self.code.toPlainText().rstrip("\n")

    def _kind_changed(self) -> None:
        self._clear_test()
        self.test_card.setVisible(self.kind.currentData() != "sql")

    def _clear_test(self) -> None:
        """O resultado na tela, ou o que ainda vem, é de outra regex ou de outro texto."""
        if self._job_status is self.test_status:
            self._end_job()
        self.table.hide()
        self.table.setRowCount(0)
        self.engine.hide()
        self.test_status.clear()

    def _examples_changed(self) -> None:
        self._clear_test()
        if self._reviewed is None or self._reviewed[0].kind != "regex":
            return
        self._end_job()
        self.copy_suggestion.setEnabled(False)
        self.verdict.show_message(STALE, "warn")

    def test(self) -> None:
        if self._stop is not None:
            return
        self._clear_test()
        pattern, sample = self._code(), self.sample.toPlainText()
        flags, dialect = self._chosen_flags(), self.dialect.currentText()
        try:
            examples = tester.read_examples(self.accept.toPlainText(), self.reject.toPlainText())
        except tester.RegexError as error:
            self.test_status.show_message(str(error), "error")
            return
        if not examples and not sample:
            self.test_status.show_message("Escreva um texto de teste ou um exemplo.", "error")
            return
        self.test_status.show_message("Testando…", "busy")
        self._run(
            lambda stop: tester.check(pattern, examples, sample, flags, cancel=stop),
            lambda checked: self._tested(checked, examples, sample, dialect),
            self.test_status,
        )

    def _tested(
        self, checked: tester.Checked, examples: tester.Examples, sample: str, dialect: str
    ) -> None:
        lines = []
        found = len(checked.sample.matches)
        if sample:
            more = "Mais de " if checked.sample.more else ""
            lines.append(f"{more}{found} casamento(s) no texto de teste.")
        if examples:
            total = len(examples.texts)
            lines.append(f"Exemplos: passou em {total - len(checked.failures)} de {total}.")
            lines += map(str, checked.failures)
        level = "error" if checked.failures else "ok" if found or examples else "warn"
        self.test_status.show_message("\n".join(lines), level)
        note = suggestion.engine_note(dialect)
        self.engine.setText(note)
        self.engine.setVisible(bool(note))
        self.table.setRowCount(found)
        for line, match in enumerate(checked.sample.matches):
            groups = [*enumerate(match.groups, 1), *match.names.items()]
            texts = (
                f"{match.start}–{match.end}",
                tester.visible(match.text) or "(vazio)",
                "  ".join(f"{name}={tester.visible(v)}" for name, v in groups if v is not None),
            )
            for column, text in enumerate(texts):
                item = QTableWidgetItem(text)
                self.table.setItem(line, column, item)
        self.table.setVisible(bool(found))

    def _run(
        self,
        function: Callable[[threading.Event], Any],
        on_done: Callable[[Any], None],
        status: StatusLabel,
    ) -> None:
        """Um teste por vez, noutra thread: a tela continua respondendo."""
        if (previous := self._end_job()) is not None:
            previous.show_message("Interrompido.")
        self._stop = stop = threading.Event()
        self._job_status = status
        self._set_busy(True)

        def done(result: Any) -> None:
            if self._stop is stop:
                self._end_job()
                on_done(result)

        def failed(error: Exception) -> None:
            if self._stop is not stop:
                return
            self._end_job()
            message = str(error)
            if not isinstance(error, tester.RegexError):
                _log.error("Falha inesperada no teste da regex: %s", type(error).__name__)
                message = "Não foi possível concluir o teste."
            status.show_message(message, "error")

        self.task = self.ctx.run_async(asyncio.to_thread(function, stop), done, failed)

    def _set_busy(self, busy: bool) -> None:
        self.test_button.setEnabled(not busy)
        self.check_button.setEnabled(not busy)
        self.stop_button.setEnabled(busy)

    def _end_job(self) -> StatusLabel | None:
        """Encerra o processo do teste, se houver, e devolve onde ele falava.

        O resultado que ainda chegue é ignorado.
        """
        if self._stop is None:
            return None
        self._stop.set()
        status, self._stop, self._job_status = self._job_status, None, None
        self._set_busy(False)
        return status

    def stop(self) -> None:
        status = self._end_job()
        if status is self.verdict:
            status.show_message("Conferência interrompida: a sugestão não foi conferida.", "warn")
        elif status is not None:
            status.show_message("Teste interrompido.")

    # -- revisão com IA ----------------------------------------------------------
    def review(self) -> None:
        dialect = self.dialect.currentText()
        try:
            request = logic.build_request(
                self._code(),
                self.kind.currentData(),
                dialect,
                self.context.toPlainText(),
                flags=self._chosen_flags(),
                personal=self.ai.mask_personal,
            )
            client = self.ctx.ai
            require_key(client)
        except (logic.ReviewError, AIError) as error:
            self.ai.status.show_message(str(error), "error")
            return
        self.ai.propose(
            request.sending(),
            lambda: logic.review(client, self.ctx.ai_model, request),
            lambda review: self._reviewed_done(review, request, dialect),
            model=self.ctx.ai_model,
            waiting="Analisando com a DeepSeek (pode demorar um pouco)…",
        )
        if request.warnings:
            self.ai.status.show_message(
                f"{logic.meaning_warning(request)} Para enviar como está, desmarque a caixa da "
                "máscara.",
                "warn",
            )

    def _reviewed_done(self, review: logic.Review, request: logic.Request, dialect: str) -> None:
        self.ai.show_usage(review.usage, review.model or self.ctx.ai_model)
        self.output.setPlainText(logic.render(review))
        self.suggestion.setPlainText(review.suggestion)
        self._reviewed = (review, request.code, dialect)
        high = sum(problem.severity == 0 for problem in review.problems)
        if high:
            self.ai.status.show_message(f"{high} problema(s) de severidade alta.", "warn")
        else:
            self.ai.status.show_message("Análise pronta.", "ok")
        self.check_suggestion()

    def check_suggestion(self) -> None:
        if self._reviewed is None:
            return
        review, original, dialect = self._reviewed
        self.copied.clear()
        self.copy_suggestion.setEnabled(False)
        self.check_button.setVisible(bool(review.suggestion) and review.kind == "regex")
        sample, flags = self.sample.toPlainText(), self._chosen_flags()
        try:
            examples = tester.read_examples(self.accept.toPlainText(), self.reject.toPlainText())
        except tester.RegexError as error:
            self.verdict.show_message(f"A sugestão não foi conferida. {error}", "error")
            return
        self.verdict.show_message("Conferindo a sugestão neste computador…", "busy")
        self._run(
            lambda stop: suggestion.verify(
                review, original, examples, sample, flags, dialect, cancel=stop
            ),
            self._judged,
            self.verdict,
        )

    def _judged(self, verdict: suggestion.Verdict) -> None:
        self.verdict.show_message(
            "\n".join((verdict.title, *verdict.lines)), _LEVELS[verdict.state]
        )
        self.copy_suggestion.setEnabled(verdict.usable and bool(self.suggestion.toPlainText()))

    def _copy(self, source: QPlainTextEdit) -> None:
        if source.toPlainText():
            QGuiApplication.clipboard().setText(source.toPlainText())
            self.copied.show_message("Copiado.", "ok")

    def shutdown(self) -> None:
        self.ai.shutdown()
        if self._stop is not None:
            self._stop.set()
            self._stop = None
        if self.task is not None and not self.task.get_loop().is_closed():
            self.task.cancel()


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    from .cli import deepseek_client

    context = StandaloneContext("regex_sql_review", ai=deepseek_client())
    raise SystemExit(run_page(RegexSqlReviewPage, context, title="Revisor de regex e SQL"))
