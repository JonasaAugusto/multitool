"""Tela do revisor de regex e SQL."""

from __future__ import annotations

from typing import Any

from PySide6.QtGui import QFontDatabase, QGuiApplication
from PySide6.QtWidgets import QComboBox, QPlainTextEdit

from featherbox_kit.ai import AIError, require_key
from featherbox_kit.qt.widgets import Card, StatusLabel, ToolPage, button, muted, row

from . import logic

NOTICE = (
    "Ao clicar em Revisar, o trecho e o contexto saem deste computador e vão para a API da "
    "DeepSeek. Remova senhas, tokens e dados pessoais de literais e exemplos."
)
CAUTION = "Nada é executado aqui. A IA pode errar: teste a sugestão antes de usar."
NO_KEY = "Informe sua chave da DeepSeek em Configurações (ou DEEPSEEK_API_KEY no .env)."


def _code_edit(placeholder: str, height: int, read_only: bool = False) -> QPlainTextEdit:
    edit = QPlainTextEdit()
    edit.setPlaceholderText(placeholder)
    edit.setMinimumHeight(height)
    edit.setReadOnly(read_only)
    edit.setTabChangesFocus(True)
    edit.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
    return edit


class RegexSqlReviewPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.task = None

        source = Card("Trecho")
        self.kind = QComboBox()
        for value, label in logic.KINDS.items():
            self.kind.addItem(label, value)
        self.dialect = QComboBox()
        self.dialect.setEditable(True)
        self.dialect.addItems(logic.DIALECTS)
        self.dialect.lineEdit().setPlaceholderText("Banco ou motor (opcional)")
        self.dialect.lineEdit().setMaxLength(logic.MAX_DIALECT_CHARS)
        self.dialect.setMinimumWidth(220)
        source.body.addLayout(row(self.kind, self.dialect))
        self.code = _code_edit("SELECT … ou ^(\\d+)…", 160)
        source.body.addWidget(self.code)
        self.context = QPlainTextEdit()
        self.context.setPlaceholderText(
            "Contexto (opcional): tabelas, índices, volume, exemplos que devem casar…"
        )
        self.context.setTabChangesFocus(True)
        self.context.setFixedHeight(80)
        source.body.addWidget(self.context)
        source.body.addWidget(muted(NOTICE))
        self.run_button = button("Revisar", "primary", "sparkles")
        self.run_button.clicked.connect(self.review)
        self.cancel_button = button("Cancelar", icon="stop")
        self.cancel_button.clicked.connect(self.cancel)
        self.cancel_button.setEnabled(False)
        source.body.addLayout(row(self.run_button, self.cancel_button))
        self.status = StatusLabel()
        source.body.addWidget(self.status)
        self.body.addWidget(source)

        result = Card("Análise")
        self.output = _code_edit("A explicação aparece aqui.", 280, read_only=True)
        result.body.addWidget(self.output)
        self.suggestion = _code_edit("Versão sugerida, se houver.", 100, read_only=True)
        result.body.addWidget(muted("Versão sugerida"))
        result.body.addWidget(self.suggestion)
        self.copy_review = button("Copiar análise")
        self.copy_review.clicked.connect(lambda: self._copy(self.output))
        self.copy_suggestion = button("Copiar sugestão")
        self.copy_suggestion.clicked.connect(lambda: self._copy(self.suggestion))
        result.body.addLayout(row(self.copy_review, self.copy_suggestion))
        result.body.addWidget(muted(CAUTION))
        self.body.addWidget(result)
        self.body.addStretch(1)

    def apply_params(self, params: dict[str, Any]) -> None:
        """Só preenche os campos: o envio continua dependendo do clique."""
        if isinstance(params.get("texto"), str):
            self.code.setPlainText(params["texto"])
        index = self.kind.findData(params.get("tipo"))
        if index >= 0:
            self.kind.setCurrentIndex(index)
        if isinstance(params.get("dialeto"), str):
            self.dialect.setCurrentText(params["dialeto"][: logic.MAX_DIALECT_CHARS])

    def review(self) -> None:
        if self.task is not None and not self.task.done():
            return
        try:
            messages = logic.build_messages(
                self.code.toPlainText(),
                self.kind.currentData(),
                self.dialect.currentText(),
                self.context.toPlainText(),
            )
            client = self.ctx.ai
            require_key(client, NO_KEY)
        except (logic.ReviewError, AIError) as error:
            self.status.show_message(str(error), "error")
            return
        self.output.clear()
        self.suggestion.clear()
        self._set_busy(True)
        self.status.show_message("Analisando com a DeepSeek (pode demorar um pouco)…", "busy")
        self.task = self.ctx.run_async(
            logic.review(client, self.ctx.ai_model, messages), self._done, self._failed
        )

    def _done(self, review: logic.Review) -> None:
        self._set_busy(False)
        self.output.setPlainText(logic.render(review))
        self.suggestion.setPlainText(review.suggestion)
        high = sum(problem.severity == 0 for problem in review.problems)
        if high:
            self.status.show_message(f"{high} problema(s) de severidade alta.", "warn")
        else:
            self.status.show_message("Análise pronta.", "ok")

    def _failed(self, error: Exception) -> None:
        self._set_busy(False)
        if isinstance(error, logic.ReviewError | AIError):
            message = str(error)
        else:
            message = f"Erro inesperado ({type(error).__name__})."
        self.status.show_message(message, "error")

    def _copy(self, source: QPlainTextEdit) -> None:
        if source.toPlainText():
            QGuiApplication.clipboard().setText(source.toPlainText())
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

    context = StandaloneContext("regex_sql_review", ai=deepseek_client())
    raise SystemExit(run_page(RegexSqlReviewPage, context, title="Revisor de regex e SQL"))
