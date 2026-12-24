"""Cartão que escolhe e lê o documento. Nada aqui fala com a IA."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QLineEdit, QProgressBar

from featherbox_kit.net import NetError, parse_url
from featherbox_kit.qt.widgets import Card, FileDropArea, StatusLabel, button, muted, row

from . import fetch, source
from .logic import SummaryError
from .pages import Cancelled, Document

NOTICE = (
    "O arquivo é lido neste computador, sem enviar nada à IA. Com um link, este computador acessa "
    "o site informado."
)


class ReadingCard(Card):
    changed = Signal(object)  # o Document lido, ou None quando a origem muda

    def __init__(self, ctx: Any) -> None:
        super().__init__("Documento")
        self.ctx = ctx
        self.path: Path | None = None
        self.source: source.Source | None = None
        self.task: asyncio.Task | None = None
        self._cancel = threading.Event()
        self._progress = (0, 0)

        self.drop = FileDropArea("Arraste um PDF aqui ou clique para escolher", extensions=["pdf"])
        self.drop.files_selected.connect(lambda paths: self.set_file(paths[0]))
        self.body.addWidget(self.drop)
        self.file_label = muted("Nenhum arquivo escolhido.")
        self.body.addWidget(self.file_label)
        self.clear_button = button("Remover arquivo")
        self.clear_button.clicked.connect(lambda: self.set_file(None))
        self.body.addLayout(row(self.clear_button))
        self.url = QLineEdit()
        self.url.setPlaceholderText("ou cole um link público: https://exemplo.com/artigo")
        self.url.setAccessibleName("Link do documento")
        self.url.textEdited.connect(self._url_edited)
        self.body.addWidget(self.url)
        self.body.addWidget(muted(NOTICE))
        self.read_button = button("Ler documento", "primary", "file")
        self.read_button.clicked.connect(self.read)
        self.cancel_button = button("Cancelar leitura", icon="stop")
        self.cancel_button.clicked.connect(self.cancel)
        self.body.addLayout(row(self.read_button, self.cancel_button))
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.body.addWidget(self.bar)
        self.status = StatusLabel()
        self.body.addWidget(self.status)

        self._timer = QTimer(self)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self._poll)
        self._show_state()

    @property
    def document(self) -> Document | None:
        return self.source.document if self.source else None

    @property
    def busy(self) -> bool:
        return self.task is not None

    # -- origem ------------------------------------------------------------------
    def set_file(self, path: Path | None) -> None:
        """Um arquivo é lido assim que é escolhido; um link espera o clique."""
        self._forget()
        self.path = Path(path) if path else None
        self.file_label.setText(self.path.name if self.path else "Nenhum arquivo escolhido.")
        if self.path:
            self.url.clear()
            self.read()
        self._show_state()

    def set_url(self, url: str) -> None:
        self.set_file(None)
        self.url.setText(url)

    def _url_edited(self, text: str) -> None:
        if self.path is not None or self.source is not None or self.busy:
            self._forget()
            self.path = None
            self.file_label.setText("Nenhum arquivo escolhido.")
            self._show_state()

    def _forget(self) -> None:
        self._stop()
        had = self.source is not None
        self.source = None
        self.status.clear()
        if had:
            self.changed.emit(None)

    # -- leitura -------------------------------------------------------------------
    def read(self) -> None:
        if self.busy:
            return
        path, url = self.path, self.url.text().strip()
        if path is None:
            try:
                if not url:
                    raise SummaryError("Escolha um PDF ou cole um link.")
                parse_url(url)
            except (SummaryError, NetError) as error:
                self.status.show_message(str(error), "error")
                return
        self._forget()
        cancel = self._cancel

        async def load() -> source.Source:
            options = {"cancel": cancel, "on_progress": self._report(cancel)}
            if path is not None:
                return await asyncio.to_thread(source.read_path, path, **options)
            download = await fetch.fetch(url)
            return await asyncio.to_thread(source.read_download, download, **options)

        self._start(load(), self._read, "Lendo o documento…")

    def _read(self, found: source.Source) -> None:
        self.source = found
        self.status.show_message(self._describe(found.document), "ok")
        self.changed.emit(found.document)

    def _describe(self, document: Document) -> str:
        if not document.paged:
            return "Texto lido."
        count = len(document.pages)
        return "1 página lida." if count == 1 else f"{count} páginas lidas."

    # -- trabalho em segundo plano -----------------------------------------------------
    def _report(self, cancel: threading.Event) -> Callable[[int, int], None]:
        def report(done: int, total: int) -> None:  # vem de outra thread
            if not cancel.is_set():
                self._progress = (done, total)

        return report

    def _start(
        self, work: Coroutine[Any, Any, Any], on_done: Callable[[Any], None], text: str
    ) -> None:
        self._progress = (0, 0)
        self._stage = text
        self.status.show_message(text, "busy")

        def finish(then: Callable[[Any], None]) -> Callable[[Any], None]:
            def finished(value: Any) -> None:
                if self.task is task:  # outra origem já pode ter tomado o lugar
                    self._end()
                    then(value)
                    self._show_state()

            return finished

        self.task = task = self.ctx.run_async(work, finish(on_done), finish(self._failed))
        self._timer.start()
        self._show_state()

    def _failed(self, error: Exception) -> None:
        if isinstance(error, Cancelled):
            self.status.show_message("Leitura cancelada.")
        elif isinstance(error, SummaryError | NetError):
            self.status.show_message(str(error), "error")
        else:
            self.status.show_message(f"Erro inesperado ({type(error).__name__}).", "error")

    def _poll(self) -> None:
        done, total = self._progress
        self.bar.setRange(0, total)
        self.bar.setValue(done)
        if total and not self._cancel.is_set():
            self.status.show_message(f"{self._stage} {done} de {total} páginas.", "busy")

    def cancel(self) -> None:
        if self.busy:
            self._stop()
            self.status.show_message("Leitura cancelada.")
            self._show_state()

    def _end(self) -> None:
        self.task = None
        self._timer.stop()

    def _stop(self) -> None:
        """Abandona o que estiver em curso; o resultado que ainda chegar é ignorado."""
        self._cancel.set()
        self._cancel = threading.Event()
        task, self.task = self.task, None
        self._timer.stop()
        if task is not None and not task.get_loop().is_closed():
            task.cancel()

    def shutdown(self) -> None:
        self._stop()

    def _show_state(self) -> None:
        self.read_button.setEnabled(not self.busy)
        self.cancel_button.setVisible(self.busy)
        self.bar.setVisible(self.busy)
        self.clear_button.setEnabled(self.path is not None)
