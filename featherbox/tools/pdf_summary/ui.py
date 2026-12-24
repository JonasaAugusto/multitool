"""Tela do resumidor de PDF ou link: ler, ver a prévia e só então enviar."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from featherbox_kit.qt.widgets import ToolPage

from .digest_ui import DigestCard
from .page_view import PageView
from .pages import Document
from .proof import Citation
from .question_ui import QuestionCard
from .reading_ui import ReadingCard


class PdfSummaryPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.reading = ReadingCard(ctx)
        self.digest = DigestCard(ctx)
        self.questions = QuestionCard(ctx)
        self.reading.changed.connect(self._document_changed)
        self.reading.may_forget = self.digest.may_forget
        self.viewer = PageView(ctx, self)
        for card in (self.digest, self.questions):
            card.output.opened.connect(self.show_page)
        for card in (self.reading, self.digest, self.questions):
            self.body.addWidget(card)
        self.body.addStretch(1)

    def apply_params(self, params: dict[str, Any]) -> None:
        """Só preenche os campos: nada é baixado nem enviado sem clique."""
        if isinstance(params.get("url"), str):
            self.reading.set_url(params["url"])
        if isinstance(params.get("foco"), str):
            self.digest.focus.setText(params["foco"])
        if isinstance(params.get("pergunta"), str):
            self.questions.question.setText(params["pergunta"])

    def set_file(self, path: Path | None) -> None:
        self.reading.set_file(path)

    def _document_changed(self, document: Document | None) -> None:
        if document is None:
            self.viewer.forget()
        for card in (self.digest, self.questions):
            card.set_document(document)

    def show_page(self, citation: Citation) -> None:
        source = self.reading.source
        if source is None or source.pdf is None:
            return
        page = next((p for p in source.document.pages if p.number == citation.page), None)
        from_ocr = page is not None and page.origin == "ocr"
        self.viewer.show_citation(source.pdf, citation, from_ocr)

    def shutdown(self) -> None:
        self.reading.shutdown()
        self.digest.shutdown()
        self.questions.shutdown()
        self.viewer.forget()


if __name__ == "__main__":
    from featherbox_kit.deepseek import DeepSeekModel
    from featherbox_kit.qt.host import StandaloneContext, run_page

    from .cli import deepseek_client

    context = StandaloneContext(
        "pdf_summary", ai=deepseek_client(), ai_model=str(DeepSeekModel.FLASH)
    )
    raise SystemExit(run_page(PdfSummaryPage, context, title="Resumidor de PDF ou link"))
