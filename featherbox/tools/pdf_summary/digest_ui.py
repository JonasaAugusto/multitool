"""Cartão do resumo: prévia, envio e o que voltou."""

from __future__ import annotations

import asyncio
from typing import Any

from PySide6.QtWidgets import QLineEdit

from featherbox_kit.outgoing import Sending
from featherbox_kit.qt.widgets import button, row

from . import digest as parts
from .ai_card import AICard
from .logic import MAX_FOCUS_CHARS
from .merge import Merged, MergeRequest, merge, prepare_merge
from .pages import Document
from .proof import ranges
from .report import to_markdown
from .spending import Limited


class DigestCard(AICard):
    def __init__(self, ctx: Any) -> None:
        super().__init__(ctx, "Resumo", "Resumir", "resumo", "O resumo aparece aqui.")
        self.request: parts.Request | None = None  # guarda as partes já pagas
        self.result: parts.Digest | None = None
        self.merged: Merged | None = None
        self._joining = False
        self._key: tuple[Any, ...] = ()
        self._origin = 0  # muda a cada arquivo ou link; o OCR do mesmo arquivo não conta
        self._sending: tuple[parts.Request, tuple[Any, ...]] | None = None

        self.focus = QLineEdit()
        self.focus.setPlaceholderText("Foco do resumo (opcional): prazos, requisitos, riscos…")
        self.focus.setAccessibleName("Foco do resumo")
        self.focus.setMaxLength(MAX_FOCUS_CHARS)
        self.focus.textChanged.connect(self._withdraw)
        self.body.addWidget(self.focus)
        self.panel.cancel_button.clicked.connect(self._cancelled)  # depois do cancelamento
        self.body.addWidget(self.panel)
        self.retry_button = button("")
        self.retry_button.clicked.connect(self.retry)
        self.join_button = button("Juntar em um resumo só")
        self.join_button.clicked.connect(self.join)
        self.body.addLayout(row(self.retry_button, self.join_button))
        self._add_output()
        self._show_actions()

    def set_document(self, document: Document | None) -> None:
        super().set_document(document)
        if document is None:
            self._origin += 1
            self.request = self.result = self.merged = self._sending = None
            self._joining = False
            self._show_actions()

    def _show_actions(self) -> None:
        """Refazer e juntar só aparecem quando há o que pedir."""
        idle = self._sending is None and not self._joining
        result = self.result
        self.retry_button.setVisible(bool(result and result.missing))
        self.join_button.setVisible(bool(result and len(result.parts) > 1))
        for item in (self.retry_button, self.join_button):
            item.setEnabled(idle)
        if result and result.missing:
            numbers = {n for first, last in result.missing for n in range(first, last + 1)}
            word = "página" if result.paged else "parte"
            many = "s" if len(numbers) > 1 else ""
            what = "Tentar de novo" if self.request.errors else "Pedir"
            self.retry_button.setText(f"{what} a{many} {word}{many} {ranges(numbers)}")

    # -- prévia ----------------------------------------------------------------------
    def propose(self) -> None:
        """Mostra o que sairia. Se o último resumo parou no meio, só o que falta."""
        if not self._has_document():
            return
        document, focus = self.document, self.focus.text().strip()
        personal = self.panel.mask_personal
        key = (document, focus, personal)
        old = self.request if key == self._key else None

        def build() -> parts.Request:
            if old is not None and old.pending:
                return old
            return parts.prepare_digest(document, focus, personal=personal)

        again = old is not None and not old.pending
        self._prepare(build, lambda *ready: self._preview_parts(*ready, key, again))

    def retry(self) -> None:
        """Só as partes que faltam no resumo mostrado, mesmo que o foco tenha mudado depois."""
        request, key = self.request, self._key
        if request is not None and request.pending:
            self._prepare(lambda: request, lambda *ready: self._preview_parts(*ready, key))

    def join(self) -> None:
        """Junta as partes num resumo único: é outro pedido, com a própria prévia."""
        result = self.result
        if result is None or len(result.parts) < 2:
            return
        self._prepare(lambda: prepare_merge(result), self._preview_merge)

    def _preview_parts(
        self, request: parts.Request, sending: Sending, key: tuple[Any, ...], again: bool = False
    ) -> None:
        client, model = Limited(self.ctx.ai), self.ctx.ai_model

        def send() -> Any:
            self._sending = request, key
            self._show_actions()
            return parts.digest(client, model, request, on_progress=self._progress)

        self.panel.propose(sending, send, self._received, self._failed, model=model)
        lines = []
        if request.replies:
            ready, total = len(request.replies), len(request.parts)
            lines.append(f"{ready} de {total} partes já chegaram e não serão pedidas de novo.")
        if again:
            lines.append("O resumo já está completo: enviar de novo refaz e cobra tudo outra vez.")
        lines += [f"Atenção: {note}" for note in request.document.warnings]
        self._explain(sending, lines)

    def _preview_merge(self, request: MergeRequest, sending: Sending) -> None:
        client, model = Limited(self.ctx.ai), self.ctx.ai_model

        def send() -> Any:
            self._joining = True
            self._show_actions()
            return merge(client, model, request)

        self.panel.propose(sending, send, self._merged, self._failed, model=model)
        self._explain(sending, ["As partes continuam no resultado."])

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
            self._show_actions()
            return
        self.request, self.result, self._key = request, result, key
        self.merged = None
        saved = self._show_result()
        if result.missing:
            self.panel.status.show_message(result.warnings[-1], "warn")
        elif saved:
            self.panel.status.show_message("Resumo pronto (ainda não salvo).", "ok")

    def _merged(self, merged: Merged) -> None:
        self.panel.show_usage(merged.usage, merged.model)
        self.merged, self._joining = merged, False
        if self._show_result():
            self.panel.status.show_message("Partes juntadas (ainda não salvo).", "ok")

    def _failed(self, error: Exception) -> None:
        self._collect("")

    def _cancelled(self) -> None:
        self._collect("Cancelado. O que já tinha chegado está abaixo.")

    def _collect(self, text: str) -> None:
        """Mostra as partes que chegaram antes do cancelamento ou da falha."""
        sent, self._sending, self._joining = self._sending, None, False
        self._show_actions()
        if sent is None or not sent[0].replies:
            return
        request, key = sent
        origin = self._origin

        def done(result: parts.Digest) -> None:
            if self._origin == origin and self._sending is None:
                self.request, self.result, self._key = request, result, key
                self.merged = None
                self.panel.show_usage(result.usage, result.model)
                self._show_result()
                if text:
                    left = result.warnings[-1] if result.missing else ""
                    self.panel.status.show_message(f"{text} {left}".strip(), "warn")

        self.ctx.run_async(asyncio.to_thread(parts.assemble, request), done, self._show_error)

    def _show_result(self) -> bool:
        self.output.show_digest(self.result, self.merged)
        self._show_actions()
        return self._publish(to_markdown(self.result, self.request.document.source, self.merged))
