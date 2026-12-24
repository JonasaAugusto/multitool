"""Cartão de perguntas: mostra as páginas que vão, e só envia depois da prévia."""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QComboBox, QLineEdit

from featherbox_kit.outgoing import Sending
from featherbox_kit.qt.widgets import muted

from .ai_card import AICard
from .pages import Document
from .questions import (
    MAX_QUESTION,
    Answer,
    QuestionRequest,
    all_pages,
    answer,
    prepare_question,
)
from .report import answer_markdown
from .source import page_numbers
from .spending import Limited

_CHOSEN, _ALL, _THESE = "escolhidas", "todas", "estas"


class QuestionCard(AICard):
    def __init__(self, ctx: Any) -> None:
        super().__init__(ctx, "Perguntas", "Perguntar", "resposta", "A resposta aparece aqui.")
        self.answer: Answer | None = None
        self.question = QLineEdit()
        self.question.setPlaceholderText("Pergunta sobre o documento: qual é a multa por atraso?")
        self.question.setAccessibleName("Pergunta")
        self.question.setMaxLength(MAX_QUESTION)
        self.question.textChanged.connect(self._withdraw)
        self.body.addWidget(self.question)
        self.scope = QComboBox()
        self.scope.setAccessibleName("Páginas que vão com a pergunta")
        self.scope.addItem("Enviar só as páginas com as palavras da pergunta", _CHOSEN)
        self.scope.addItem("Enviar o documento inteiro", _ALL)
        self.scope.addItem("Enviar estas páginas:", _THESE)
        self.scope.currentIndexChanged.connect(self._scope_changed)
        self.body.addWidget(self.scope)
        self.pages = QLineEdit()
        self.pages.setPlaceholderText("3, 10-14")
        self.pages.setAccessibleName("Números das páginas")
        self.pages.textChanged.connect(self._withdraw)
        self.pages.hide()
        self.body.addWidget(self.pages)
        self.body.addWidget(
            muted("Cada pergunta é um pedido novo: a IA não lembra das anteriores nem do resumo.")
        )
        self.body.addWidget(self.panel)
        self._add_output()

    def set_document(self, document: Document | None) -> None:
        super().set_document(document)
        if document is None:
            self.answer = None

    def _scope_changed(self) -> None:
        self._withdraw()
        self.pages.setVisible(self.scope.currentData() == _THESE)

    def propose(self) -> None:
        if not self._has_document():
            return
        document, question = self.document, self.question.text()
        scope, typed = self.scope.currentData(), self.pages.text()
        personal = self.panel.mask_personal

        def build() -> QuestionRequest:
            pages = None
            if scope == _ALL:
                pages = all_pages(document)
            elif scope == _THESE:
                pages = page_numbers(typed)
            return prepare_question(document, question, pages=pages, personal=personal)

        self._prepare(build, self._preview)

    def _preview(self, request: QuestionRequest, sending: Sending) -> None:
        client, model = Limited(self.ctx.ai), self.ctx.ai_model

        def received(found: Answer) -> None:
            self._received(request, found)

        self.panel.propose(sending, lambda: answer(client, model, request), received, model=model)
        notes = [f"Atenção: {note}" for note in request.document.warnings]
        self._explain(sending, [f"Vai para a IA: {request.label}.", *notes])

    def _received(self, request: QuestionRequest, found: Answer) -> None:
        self.panel.show_usage(found.usage, found.model)
        self.answer = found
        self.output.show_answer(request.question, found, request.document.paged)
        source = request.document.source
        if self._publish(answer_markdown(request.question, found, source)):
            text = "Resposta pronta (ainda não salva)." if found.found else "Não encontrado."
            self.panel.status.show_message(text, "ok" if found.found else "warn")
