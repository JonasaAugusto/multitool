"""O que os cartões de resumo e de pergunta têm em comum: prévia, resultado e arquivo."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Any

from PySide6.QtGui import QGuiApplication

from featherbox_kit.ai import AIError, require_key
from featherbox_kit.files import FileError
from featherbox_kit.outgoing import Sending
from featherbox_kit.qt.ai_panel import AIPanel
from featherbox_kit.qt.widgets import Card, SaveButton, button, muted, row

from .logic import SummaryError
from .pages import Document
from .result_view import ResultView
from .spending import highest_cost

PRIVACY = (
    "O botão mostra o texto exato, quantos pedidos são e o custo máximo estimado. Só o “Enviar "
    "agora” manda o texto à API da DeepSeek, fora deste computador. Não use documentos sigilosos."
)
PROOF = (
    "O trecho citado foi procurado no documento: isso mostra que ele existe, não que a IA o "
    "entendeu. Confira prazos e valores no original."
)


class AICard(Card):
    """``stem`` começa o nome do arquivo, que não diz o título: pode ser sensível."""

    def __init__(self, ctx: Any, title: str, action: str, stem: str, placeholder: str) -> None:
        super().__init__(title)
        self.ctx = ctx
        self.document: Document | None = None
        self._stem = stem
        self._text = ""  # em Markdown, para copiar e salvar
        self._ticket = 0  # muda quando a prévia em preparo deixa de valer
        self._preparing = False
        self.panel = AIPanel(ctx, PRIVACY, action, maskable=True)
        self.panel.run_button.clicked.connect(self.propose)
        self.panel.mask_changed.connect(self._withdraw)
        self.output = ResultView(title, placeholder)
        self.copy_button = button("Copiar")
        self.copy_button.setEnabled(False)
        self.copy_button.clicked.connect(lambda: QGuiApplication.clipboard().setText(self._text))
        self.save_button = SaveButton(ctx)
        self.save_button.saved.connect(
            lambda path: self.panel.status.show_message(f"Salvo em {path}", "ok")
        )

    def _add_output(self) -> None:
        self.body.addWidget(self.output)
        self.body.addLayout(row(self.copy_button, self.save_button))
        self.body.addWidget(muted(f"{PROOF} {self.ctx.unsaved_note}"))

    def propose(self) -> None:
        raise NotImplementedError

    def set_document(self, document: Document | None) -> None:
        """None: a origem mudou, e o resultado anterior não vale mais."""
        self._withdraw()
        self.document = document
        if document is None:
            self.panel.cancel()
            self.panel.status.clear()
            self.panel.show_usage(None)
            self._text = ""
            self.output.clear()
            self.copy_button.setEnabled(False)
            self.save_button.set_artifact(None)

    def _withdraw(self) -> None:
        self._ticket += 1
        self.panel.withdraw()
        if self._preparing:
            self._preparing = False
            self.panel.status.clear()

    # -- prévia ----------------------------------------------------------------------
    def _has_document(self) -> bool:
        if self.document is None:
            self.panel.status.show_message("Escolha e leia um documento antes.", "error")
        return self.document is not None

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
                self._preparing = False
                show(*ready)

        def failed(error: Exception) -> None:
            if ticket == self._ticket:
                self._preparing = False
                self._show_error(error)

        self._preparing = True
        self.panel.status.show_message("Preparando a prévia…", "busy")
        self.ctx.run_async(asyncio.to_thread(work), done, failed)

    def _explain(self, sending: Sending, lines: list[str]) -> None:
        """Acrescenta à prévia aberta o custo máximo e o que mais for preciso saber."""
        cost = highest_cost(sending, self.ctx.ai_model)
        self.panel.summary.setText("\n".join([self.panel.summary.text(), cost, *lines]))

    def _show_error(self, error: Exception) -> None:
        expected = isinstance(error, SummaryError)
        text = str(error) if expected else f"Erro inesperado ({type(error).__name__})."
        self.panel.status.show_message(text, "error")

    # -- resultado ---------------------------------------------------------------------
    def _publish(self, text: str, *, whole: bool = True) -> bool:
        """Deixa o Markdown pronto para copiar e salvar."""
        self._text = text
        self.copy_button.setEnabled(True)
        stem = self._stem if whole else f"{self._stem}-parcial"
        name = f"{stem}-{time.strftime('%Y%m%d-%H%M%S')}.md"
        try:
            artifact = self.ctx.files.create(name, text.encode("utf-8", "replace"))
        except (FileError, OSError):
            self.save_button.set_artifact(None)
            self.panel.status.show_message("Pronto, mas o arquivo não pôde ser criado.", "warn")
            return False
        self.save_button.set_artifact(artifact)
        return True

    def shutdown(self) -> None:
        self._ticket += 1
        self.panel.shutdown()
