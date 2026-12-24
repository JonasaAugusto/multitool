"""Janela que mostra, como imagem, a página do PDF citada pela IA."""

from __future__ import annotations

import asyncio
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QDialog, QLabel, QScrollArea, QVBoxLayout, QWidget

from featherbox_kit.qt.widgets import StatusLabel, button, muted, row

from .logic import SummaryError
from .pages import render_page
from .proof import Citation

WIDTH = 900
MARKED = "O trecho está marcado em amarelo. Leia o que vem antes e depois dele."
FROM_OCR = (
    "Sem destaque: é texto reconhecido por OCR, que pode ter erro. Procure o trecho na imagem."
)
NOT_MARKED = "O trecho não pôde ser marcado nesta página. Procure-o na imagem."


class PageView(QDialog):
    def __init__(self, ctx: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._wanted: tuple[bytes, Citation, bool] | None = None
        self._drawing = False
        layout = QVBoxLayout(self)
        self.quote = muted("")
        self.quote.setTextFormat(Qt.TextFormat.PlainText)
        self.quote.setWordWrap(True)
        layout.addWidget(self.quote)
        self.status = StatusLabel()
        layout.addWidget(self.status)
        self.image = QLabel()
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(self.image)
        layout.addWidget(self.scroll, 1)
        self.close_button = button("Fechar")
        self.close_button.clicked.connect(self.reject)
        layout.addLayout(row(self.close_button))
        self.finished.connect(self._closed)
        room = self.screen().availableGeometry()
        self.resize(min(WIDTH + 80, room.width() - 80), min(860, room.height() - 80))

    def show_citation(self, pdf: bytes, citation: Citation, from_ocr: bool) -> None:
        """Desenha fora da interface, uma página por vez; só o último pedido aparece."""
        self._wanted = (pdf, citation, from_ocr)
        self.setWindowTitle(citation.place[:1].upper() + citation.place[1:])
        self.quote.setText(f"Trecho citado: “{citation.quote}”")
        self.image.clear()
        self.status.show_message("Abrindo a página…", "busy")
        self.show()
        self.raise_()
        self.activateWindow()
        self._draw()

    def _draw(self) -> None:
        if self._drawing or self._wanted is None:
            return
        self._drawing = True
        wanted = self._wanted
        pdf, citation, from_ocr = wanted

        def done(found: tuple[bytes, bool]) -> None:
            self._drawing = False
            if self._wanted is wanted:
                self._wanted = None
                self._show_image(*found, from_ocr)
            self._draw()

        def failed(error: Exception) -> None:
            self._drawing = False
            if self._wanted is wanted:
                self._wanted = None
                expected = isinstance(error, SummaryError)
                text = str(error) if expected else f"Erro inesperado ({type(error).__name__})."
                self.status.show_message(text, "error")
            self._draw()

        quote = "" if from_ocr else citation.quote
        work = asyncio.to_thread(render_page, pdf, citation.page, quote, width=WIDTH)
        self.ctx.run_async(work, done, failed)

    def _show_image(self, png: bytes, marked: bool, from_ocr: bool) -> None:
        picture = QPixmap()
        if not picture.loadFromData(png, "PNG"):
            self.status.show_message("Não foi possível mostrar a página.", "error")
            return
        self.image.setPixmap(picture)
        self.image.setAccessibleName(self.windowTitle())
        self.scroll.verticalScrollBar().setValue(0)
        if marked:
            self.status.show_message(MARKED, "ok")
        else:
            self.status.show_message(FROM_OCR if from_ocr else NOT_MARKED, "warn")

    def _closed(self) -> None:
        self._wanted = None
        self.image.clear()

    def forget(self) -> None:
        """O documento mudou ou a tela vai fechar."""
        self._wanted = None
        self.reject()
