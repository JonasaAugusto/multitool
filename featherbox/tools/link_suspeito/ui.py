"""Tela da análise de links e e-mails suspeitos. Tudo o que vem de fora aparece como texto puro."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QLineEdit,
    QPlainTextEdit,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from featherbox_kit.qt.ai_panel import AIPanel
from featherbox_kit.qt.widgets import (
    Card,
    FileDropArea,
    StatusLabel,
    ToolPage,
    button,
    muted,
    row,
    subtitle,
)

from . import ai_review, logic
from .findings import unlink

PRIVACY = (
    "Ao clicar no botão abaixo, o texto da caixa, como estiver, é enviado à API da DeepSeek e sai "
    "deste computador. Parâmetros de link, e-mails e números longos já foram trocados, mas a "
    "limpeza não reconhece tudo: apague nomes, endereços, senhas e o que mais for pessoal."
)
MAX_SHOWN = 30  # links listados
LEVELS = {1: "Leve", 2: "Médio", 3: "Grave"}
_FINDING_COLORS = {1: "", 2: "warn", 3: "error"}
_VERDICT_COLORS = {
    logic.NOTHING: "busy",  # nem verde nem "ok": a falta de indício não tranquiliza
    logic.SOME: "warn",
    logic.SUSPECT: "error",
    logic.STRONG: "error",
}
_log = logging.getLogger(__name__)


class PlainText(QPlainTextEdit):
    """Texto de fora, para ler e copiar: não vira HTML nem link, e quebra em qualquer ponto."""

    def __init__(self, text: str) -> None:
        super().__init__()
        self.setReadOnly(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setStyleSheet(
            "QPlainTextEdit { background: transparent; border: none; padding: 0; }"
            "QPlainTextEdit#domain { font-size: 18px; font-weight: 600; }"
        )
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setTabChangesFocus(True)
        self.document().setDocumentMargin(0)
        self.setPlainText(text)
        self._fit()

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        self._fit()

    def wheelEvent(self, event: Any) -> None:
        event.ignore()  # quem rola é a página

    def _fit(self) -> None:
        lines = int(self.document().size().height())  # neste widget, a altura vem em linhas
        height = max(1, lines) * self.fontMetrics().lineSpacing() + 4
        if self.height() != height:
            self.setFixedHeight(height)


def _analyze_file(path: Path) -> logic.Analysis:
    with path.open("rb") as file:
        return logic.analyze_email(file.read(logic.MAX_BYTES + 1))  # um a mais: basta para recusar


class SuspectPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.result: logic.Analysis | None = None
        self._task: asyncio.Task | None = None

        source = Card("O que analisar")
        self.link = QLineEdit()
        self.link.setPlaceholderText("Cole o link aqui, sem abrir: https://…")
        self.link.setAccessibleName("Link a analisar")
        self.link.textChanged.connect(self.reset)
        self.link.returnPressed.connect(self.analyze_link)
        self.run_button = button("Analisar link", "primary", "search")
        self.run_button.clicked.connect(self.analyze_link)
        self.drop = FileDropArea(
            "Ou arraste um e-mail salvo em .eml, ou clique para escolher", ["eml"]
        )
        self.drop.files_selected.connect(lambda paths: self.analyze_file(paths[0]))
        self.status = StatusLabel()
        source.body.addWidget(self.link)
        source.body.addLayout(row(self.run_button))
        source.body.addWidget(self.drop)
        source.body.addWidget(
            muted(
                "A análise é feita neste computador, sem internet. O link não é aberto, e do "
                "e-mail nada é desenhado, baixado nem executado."
            )
        )
        source.body.addWidget(self.status)
        self.body.addWidget(source)

        self.result_card = Card("Análise local")
        self.verdict = StatusLabel()
        self.verdict.setProperty("role", "heading")
        self.advice = StatusLabel()
        self.result_card.body.addWidget(self.verdict)
        self.result_card.body.addWidget(self.advice)
        self.details = QWidget()
        self.result_card.body.addWidget(self.details)
        self.result_card.hide()
        self.body.addWidget(self.result_card)

        self.ai_card = Card("Segunda opinião da IA (opcional)")
        self.ai_card.body.addWidget(
            muted(
                "A IA pode notar o que a análise local não vê, mas também erra. O resultado acima "
                "não muda. Nada é enviado antes de você ver o texto e mandar."
            )
        )
        self.prepare_button = button("Preparar texto para a IA")
        self.prepare_button.clicked.connect(self.prepare_ai)
        self.ai_card.body.addLayout(row(self.prepare_button))
        self.outgoing = QPlainTextEdit()
        self.outgoing.setAccessibleName("Texto que será enviado à IA")
        self.outgoing.setTabChangesFocus(True)
        self.outgoing.setMinimumHeight(220)
        self.outgoing.hide()
        self.ai_card.body.addWidget(self.outgoing)
        self.ai = AIPanel(ctx, PRIVACY, "Enviar este texto à DeepSeek")
        self.ai.run_button.clicked.connect(self.ask_ai)
        self.ai.hide()
        self.ai_card.body.addWidget(self.ai)
        self.opinion = StatusLabel()
        self.ai_card.body.addWidget(self.opinion)
        self.ai_card.hide()
        self.body.addWidget(self.ai_card)
        self.body.addStretch(1)

    def apply_params(self, params: dict[str, Any]) -> None:
        """Só preenche: analisar continua sendo um clique."""
        if isinstance(params.get("url"), str):
            self.link.setText(params["url"])

    def shutdown(self) -> None:
        self.ai.shutdown()
        self._stop()

    def _stop(self) -> None:
        task, self._task = self._task, None
        if task is not None and not task.get_loop().is_closed():
            task.cancel()

    def reset(self) -> None:
        """Um resultado antigo ao lado de outro link enganaria."""
        self._stop()
        self.ai.cancel()
        self.result = None
        self.result_card.hide()
        self.ai_card.hide()
        self.outgoing.clear()
        self.outgoing.hide()
        self.ai.hide()
        self.ai.status.clear()
        self.ai.show_usage(None)
        self.opinion.clear()
        self.run_button.setEnabled(True)
        self.status.clear()

    def analyze_link(self) -> asyncio.Task | None:
        if self._task is not None:
            return None
        self.reset()
        return self._start(logic.analyze_link, self.link.text())

    def analyze_file(self, path: Path) -> asyncio.Task:
        self.link.clear()
        self.reset()
        return self._start(_analyze_file, path)

    def _start(self, function: Any, value: Any) -> asyncio.Task:
        self.run_button.setEnabled(False)
        self.status.show_message("Analisando…", "busy")

        def finish(show: Any) -> Any:
            def callback(outcome: Any) -> None:
                if self._task is task:  # outra análise pode ter começado
                    self._task = None
                    self.run_button.setEnabled(True)
                    self.status.clear()
                    show(outcome)

            return callback

        self._task = task = self.ctx.run_async(
            asyncio.to_thread(function, value), finish(self._show), finish(self._failed)
        )
        return task

    def _failed(self, error: Exception) -> None:
        if isinstance(error, logic.InputError):
            message = str(error)
        elif isinstance(error, OSError):
            message = "Não foi possível ler o arquivo."
        else:
            # Só o tipo: a mensagem do erro pode trazer o texto analisado.
            _log.error("Falha inesperada na análise: %s", type(error).__name__)
            message = "Não foi possível concluir a análise. Isso não diz nada sobre o conteúdo."
        self.status.show_message(message, "error")

    def _show(self, result: logic.Analysis) -> None:
        self.result = result
        self.verdict.show_message(result.verdict, _VERDICT_COLORS[result.verdict])
        self.advice.show_message(
            logic.advice(result.verdict), "warn" if result.verdict == logic.NOTHING else ""
        )
        details = QWidget()
        layout = QVBoxLayout(details)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(6)

        def add(title: str, *texts: str) -> None:
            layout.addSpacing(6)
            layout.addWidget(subtitle(title))
            for text in texts:
                layout.addWidget(PlainText(unlink(text)))

        if result.kind == "link":
            if result.domain:
                add("Quem controla o link", result.domain)
                layout.itemAt(layout.count() - 1).widget().setObjectName("domain")
            add("Link analisado", result.subject)
        else:
            add("Assunto", result.subject or "(sem assunto)")
            add("Remetente", result.sender or "(sem remetente)")
        if result.findings:
            layout.addSpacing(6)
            layout.addWidget(subtitle("Indícios"))
        for item in result.findings:
            title = StatusLabel()
            title.show_message(f"{LEVELS[item.level]}: {item.title}", _FINDING_COLORS[item.level])
            layout.addSpacing(4)
            layout.addWidget(title)
            layout.addWidget(muted(item.explanation))
            layout.addWidget(PlainText(unlink(f"Encontrado: {item.evidence}")))
        if result.kind == "email" and result.links:
            shown = list(result.links[:MAX_SHOWN])
            if len(result.links) > MAX_SHOWN:
                shown.append(f"… e mais {len(result.links) - MAX_SHOWN}, também analisados")
            add("Links do e-mail", "\n".join(shown))
        if result.attachments:
            add("Anexos, que não foram abertos", "\n".join(result.attachments))
        for note in (*result.warnings, f"Limites: {logic.LIMITS}"):
            layout.addSpacing(4)
            layout.addWidget(muted(note))
        self.result_card.body.replaceWidget(self.details, details)
        self.details.deleteLater()
        self.details = details
        self.result_card.show()
        self.ai_card.show()

    def prepare_ai(self) -> None:
        """Mostra o texto, já sem o que se sabe reconhecer como pessoal. Não envia."""
        if self.result is None:
            return
        self.outgoing.setPlainText(ai_review.prepare(self.result))
        self.outgoing.show()
        self.ai.show()

    def ask_ai(self) -> asyncio.Task | None:
        if self.result is None or not self.ai.run_button.isEnabled():
            return None
        self.opinion.clear()
        text = self.outgoing.toPlainText()
        try:
            ai_review.check_outgoing(text)
        except logic.InputError as error:
            self.ai.status.show_message(str(error), "error")
            return None
        local = self.result.verdict

        def show(opinion: ai_review.Opinion) -> None:
            self.ai.show_usage(opinion.usage)
            raised = ai_review.combined(local, opinion) != local
            self.opinion.show_message(ai_review.render(local, opinion), "warn" if raised else "")

        return self.ai.start(lambda: ai_review.review(self.ctx.ai, self.ctx.ai_model, text), show)


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    from .cli import deepseek_client

    context = StandaloneContext("link_suspeito", ai=deepseek_client())
    raise SystemExit(run_page(SuspectPage, context, title="Link suspeito"))
