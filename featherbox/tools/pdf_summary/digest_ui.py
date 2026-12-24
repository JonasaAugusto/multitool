"""Cartão do resumo: prévia, envio e o que voltou."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Any

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QLineEdit, QPlainTextEdit

from featherbox_kit.ai import AIError, require_key
from featherbox_kit.files import FileError
from featherbox_kit.outgoing import Sending
from featherbox_kit.qt.ai_panel import AIPanel
from featherbox_kit.qt.widgets import Card, SaveButton, button, muted, row

from . import digest as parts
from .logic import MAX_FOCUS_CHARS, SummaryError
from .pages import Document
from .report import to_markdown
from .spending import Limited, highest_cost

PRIVACY = (
    "O botão mostra o texto exato, quantos pedidos são e o custo máximo estimado. Só o “Enviar "
    "agora” manda o texto à API da DeepSeek, fora deste computador. Não use documentos sigilosos."
)
PROOF = (
    "O trecho citado foi procurado no documento: isso mostra que ele existe, não que a IA o "
    "entendeu. Confira prazos e valores no original."
)


class DigestCard(Card):
    def __init__(self, ctx: Any) -> None:
        super().__init__("Resumo")
        self.ctx = ctx
        self.document: Document | None = None
        self.request: parts.Request | None = None  # guarda as partes já pagas
        self.result: parts.Digest | None = None
        self._key: tuple[Any, ...] = ()
        self._origin = 0  # muda a cada arquivo ou link; o OCR do mesmo arquivo não conta
        self._ticket = 0  # muda quando a prévia em preparo deixa de valer
        self._sending: tuple[parts.Request, tuple[Any, ...]] | None = None

        self.focus = QLineEdit()
        self.focus.setPlaceholderText("Foco do resumo (opcional): prazos, requisitos, riscos…")
        self.focus.setAccessibleName("Foco do resumo")
        self.focus.setMaxLength(MAX_FOCUS_CHARS)
        self.focus.textChanged.connect(self._withdraw)
        self.body.addWidget(self.focus)
        self.panel = AIPanel(ctx, PRIVACY, "Resumir", maskable=True)
        self.panel.run_button.clicked.connect(self.propose)
        self.panel.cancel_button.clicked.connect(self._cancelled)  # depois do cancelamento
        self.panel.mask_changed.connect(self._withdraw)
        self.body.addWidget(self.panel)
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setPlaceholderText("O resumo aparece aqui.")
        self.output.setMinimumHeight(320)
        self.body.addWidget(self.output)
        self.copy_button = button("Copiar")
        self.copy_button.setEnabled(False)
        self.copy_button.clicked.connect(
            lambda: QGuiApplication.clipboard().setText(self.output.toPlainText())
        )
        self.save_button = SaveButton(ctx)
        self.save_button.saved.connect(
            lambda path: self.panel.status.show_message(f"Salvo em {path}", "ok")
        )
        self.body.addLayout(row(self.copy_button, self.save_button))
        self.body.addWidget(muted(f"{PROOF} {ctx.unsaved_note}"))

    def set_document(self, document: Document | None) -> None:
        """None: a origem mudou, e o resumo anterior não vale mais."""
        self._withdraw()
        self.document = document
        if document is None:
            self._origin += 1
            self.panel.cancel()
            self.panel.status.clear()
            self.panel.show_usage(None)
            self.request = self.result = self._sending = None
            self.output.clear()
            self.copy_button.setEnabled(False)
            self.save_button.set_artifact(None)

    def _withdraw(self) -> None:
        self._ticket += 1
        self.panel.withdraw()

    # -- prévia ----------------------------------------------------------------------
    def propose(self) -> None:
        """Mostra o que sairia. Se o último resumo parou no meio, só o que falta."""
        document, focus = self.document, self.focus.text().strip()
        if document is None:
            self.panel.status.show_message("Escolha e leia um documento antes.", "error")
            return
        personal = self.panel.mask_personal
        key = (document, focus, personal)
        old = self.request if key == self._key else None

        def prepare() -> parts.Request:
            if old is not None and old.pending:
                return old
            return parts.prepare_digest(document, focus, personal=personal)

        self._prepare(prepare, key)

    def _prepare(self, build: Callable[[], parts.Request], key: tuple[Any, ...]) -> None:
        try:
            require_key(self.ctx.ai)
        except AIError as error:
            self.panel.status.show_message(str(error), "error")
            return
        self._withdraw()
        ticket = self._ticket

        def work() -> tuple[parts.Request, Sending]:
            request = build()
            return request, request.preview()

        def done(ready: tuple[parts.Request, Sending]) -> None:
            if ticket == self._ticket:
                self._show_preview(*ready, key)

        def failed(error: Exception) -> None:
            if ticket == self._ticket:
                expected = isinstance(error, SummaryError)
                text = str(error) if expected else f"Erro inesperado ({type(error).__name__})."
                self.panel.status.show_message(text, "error")

        self.panel.status.show_message("Preparando a prévia…", "busy")
        self.ctx.run_async(asyncio.to_thread(work), done, failed)

    def _show_preview(self, request: parts.Request, sending: Sending, key: tuple) -> None:
        client, model = Limited(self.ctx.ai), self.ctx.ai_model

        def send() -> Any:
            self._sending = request, key
            return parts.digest(client, model, request, on_progress=self._progress)

        self.panel.propose(sending, send, self._received, self._failed, model=model)
        lines = [self.panel.summary.text(), highest_cost(sending, model)]
        if request.replies:
            ready, total = len(request.replies), len(request.parts)
            lines.append(f"{ready} de {total} partes já chegaram e não serão pedidas de novo.")
        lines += [f"Atenção: {note}" for note in request.document.warnings]
        self.panel.summary.setText("\n".join(lines))

    # -- resposta --------------------------------------------------------------------
    def _progress(self, done: int, total: int) -> None:
        self.panel.status.show_message(f"{done} de {total} partes prontas…", "busy")

    def _received(self, result: parts.Digest) -> None:
        (request, key), self._sending = self._sending, None
        self.panel.show_usage(result.usage, result.model)
        if not result.parts:
            reason = next(iter(request.errors.values()), "A IA não respondeu.")
            self.panel.status.show_message(reason, "error")
            if self.result is None:  # para um novo clique pedir só o que falta
                self.request, self._key = request, key
            return
        self.request, self.result, self._key = request, result, key
        saved = self._show_result()
        if result.missing:
            self.panel.status.show_message(result.warnings[-1], "warn")
        elif saved:
            self.panel.status.show_message("Resumo pronto (ainda não salvo).", "ok")

    def _failed(self, error: Exception) -> None:
        self._collect("")

    def _cancelled(self) -> None:
        self._collect("Cancelado. O que já tinha chegado está abaixo.")

    def _collect(self, text: str) -> None:
        """Mostra as partes que chegaram antes do cancelamento ou da falha."""
        sent, self._sending = self._sending, None
        if sent is None or not sent[0].replies:
            return
        request, key = sent
        origin = self._origin

        def done(result: parts.Digest) -> None:
            if self._origin == origin and self._sending is None:
                self.request, self.result, self._key = request, result, key
                self.panel.show_usage(result.usage, result.model)
                self._show_result()
                if text:
                    self.panel.status.show_message(f"{text} {result.warnings[-1]}", "warn")

        self.ctx.run_async(asyncio.to_thread(parts.assemble, request), done, self._unexpected)

    def _unexpected(self, error: Exception) -> None:
        self.panel.status.show_message(f"Erro inesperado ({type(error).__name__}).", "error")

    def _show_result(self) -> bool:
        text = to_markdown(self.result, self.request.document.source)
        self.output.setPlainText(text)
        self.copy_button.setEnabled(True)
        # O nome não inclui o título, que pode ser sensível.
        name = f"resumo-{time.strftime('%Y%m%d-%H%M%S')}.md"
        try:
            artifact = self.ctx.files.create(name, text.encode("utf-8", "replace"))
        except (FileError, OSError):
            self.save_button.set_artifact(None)
            self.panel.status.show_message(
                "Resumo pronto, mas o arquivo não pôde ser criado.", "warn"
            )
            return False
        self.save_button.set_artifact(artifact)
        return True

    def shutdown(self) -> None:
        self._ticket += 1
        self.panel.shutdown()
