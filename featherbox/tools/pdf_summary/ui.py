"""Tela do resumidor de PDF ou link: ler, ver a prévia e só então enviar."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from featherbox_kit.qt.widgets import ToolPage

from .digest_ui import DigestCard
from .pages import Document
from .reading_ui import ReadingCard


class PdfSummaryPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.reading = ReadingCard(ctx)
        self.digest = DigestCard(ctx)
        self.reading.changed.connect(self._document_changed)
        for card in (self.reading, self.digest):
            self.body.addWidget(card)
        self.body.addStretch(1)

    def apply_params(self, params: dict[str, Any]) -> None:
        """Só preenche os campos: nada é baixado nem enviado sem clique."""
        if isinstance(params.get("url"), str):
            self.reading.set_url(params["url"])
        if isinstance(params.get("foco"), str):
            self.digest.focus.setText(params["foco"])

    def set_file(self, path: Path | None) -> None:
        self.reading.set_file(path)

    def _document_changed(self, document: Document | None) -> None:
        self.digest.set_document(document)

    def shutdown(self) -> None:
        self.reading.shutdown()
        self.digest.shutdown()


if __name__ == "__main__":
    from featherbox_kit.deepseek import DeepSeekModel
    from featherbox_kit.qt.host import StandaloneContext, run_page

    from .cli import deepseek_client

    context = StandaloneContext(
        "pdf_summary", ai=deepseek_client(), ai_model=str(DeepSeekModel.FLASH)
    )
    raise SystemExit(run_page(PdfSummaryPage, context, title="Resumidor de PDF ou link"))
