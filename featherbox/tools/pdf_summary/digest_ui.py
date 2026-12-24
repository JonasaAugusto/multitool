"""Cartão do resumo: prévia, envio e o que voltou."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Any

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QLineEdit

from featherbox_kit.ai import AIError, require_key
from featherbox_kit.files import FileError
from featherbox_kit.outgoing import Sending
from featherbox_kit.qt.ai_panel import AIPanel
from featherbox_kit.qt.widgets import Card, SaveButton, button, muted, row

from . import digest as parts
from .logic import MAX_FOCUS_CHARS, SummaryError
from .merge import Merged, MergeRequest, merge, prepare_merge
from .pages import Document
from .proof import ranges
from .report import to_markdown
from .result_view import ResultView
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
        self.merged: Merged | None = None
        self._text = ""  # em Markdown, para copiar e salvar
        self._joining = False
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
        self.retry_button = button("")
        self.retry_button.clicked.connect(self.retry)
        self.join_button = button("Juntar em um resumo só")
        self.join_button.clicked.connect(self.join)
        self.body.addLayout(row(self.retry_button, self.join_button))
        self.output = ResultView("Resumo", "O resumo aparece aqui.")
        self.body.addWidget(self.output)
        self.copy_button = button("Copiar")
        self.copy_button.setEnabled(False)
        self.copy_button.clicked.connect(lambda: QGuiApplication.clipboard().setText(self._text))
        self.save_button = SaveButton(ctx)
        self.save_button.saved.connect(
            lambda path: self.panel.status.show_message(f"Salvo em {path}", "ok")
        )
        self.body.addLayout(row(self.copy_button, self.save_button))
        self.body.addWidget(muted(f"{PROOF} {ctx.unsaved_note}"))
        self._show_actions()

    def set_document(self, document: Document | None) -> None:
        """None: a origem mudou, e o resumo anterior não vale mais."""
        self._withdraw()
        self.document = document
        if document is None:
            self._origin += 1
            self.panel.cancel()
            self.panel.status.clear()
            self.panel.show_usage(None)
            self.request = self.result = self.merged = self._sending = None
            self._text = ""
            self.output.clear()
            self.copy_button.setEnabled(False)
            self.save_button.set_artifact(None)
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

    def _prepare(self, build: Callable[[], Any], show: Callable[[Any, Sending], None]) -> None:
        """Monta o pedido fora da interface; ``show`` só é chamada se a entrada não mudou."""
        try:
            require_key(self.ctx.ai)
        except AIError as error:
            self.panel.status.show_message(str(error), "error")
            return
        self._withdraw()
        ticket = self._ticket

        def work() -> tuple[Any, Sending]:
            request = build()
            return request, request.preview()

        def done(ready: tuple[Any, Sending]) -> None:
            if ticket == self._ticket:
                show(*ready)

        def failed(error: Exception) -> None:
            if ticket == self._ticket:
                expected = isinstance(error, SummaryError)
                text = str(error) if expected else f"Erro inesperado ({type(error).__name__})."
                self.panel.status.show_message(text, "error")

        self.panel.status.show_message("Preparando a prévia…", "busy")
        self.ctx.run_async(asyncio.to_thread(work), done, failed)

    def _preview_parts(
        self, request: parts.Request, sending: Sending, key: tuple[Any, ...], again: bool = False
    ) -> None:
        client, model = Limited(self.ctx.ai), self.ctx.ai_model

        def send() -> Any:
            self._sending = request, key
            self._show_actions()
            return parts.digest(client, model, request, on_progress=self._progress)

        self.panel.propose(sending, send, self._received, self._failed, model=model)
        lines = [highest_cost(sending, model)]
        if request.replies:
            ready, total = len(request.replies), len(request.parts)
            lines.append(f"{ready} de {total} partes já chegaram e não serão pedidas de novo.")
        if again:
            lines.append("O resumo já está completo: enviar de novo refaz e cobra tudo outra vez.")
        self._explain(lines + [f"Atenção: {note}" for note in request.document.warnings])

    def _preview_merge(self, request: MergeRequest, sending: Sending) -> None:
        client, model = Limited(self.ctx.ai), self.ctx.ai_model

        def send() -> Any:
            self._joining = True
            self._show_actions()
            return merge(client, model, request)

        self.panel.propose(sending, send, self._merged, self._failed, model=model)
        self._explain([highest_cost(sending, model), "As partes continuam no resultado."])

    def _explain(self, lines: list[str]) -> None:
        self.panel.summary.setText("\n".join([self.panel.summary.text(), *lines]))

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
                    self.panel.status.show_message(f"{text} {result.warnings[-1]}", "warn")

        self.ctx.run_async(asyncio.to_thread(parts.assemble, request), done, self._unexpected)

    def _unexpected(self, error: Exception) -> None:
        self.panel.status.show_message(f"Erro inesperado ({type(error).__name__}).", "error")

    def _show_result(self) -> bool:
        self._text = text = to_markdown(self.result, self.request.document.source, self.merged)
        self.output.show_digest(self.result, self.merged)
        self._show_actions()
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
