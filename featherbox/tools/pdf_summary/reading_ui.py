"""Cartão que escolhe e lê o documento. Nada aqui fala com a IA."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable, Coroutine
from dataclasses import replace
from pathlib import Path
from typing import Any

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QLineEdit, QPlainTextEdit, QProgressBar

from featherbox_kit.net import NetError, parse_url
from featherbox_kit.qt.widgets import Card, FileDropArea, StatusLabel, button, muted, row

from . import fetch, source
from .logic import SummaryError
from .pages import Cancelled, Document, pages_to_ocr, read_scans
from .report import numbered_text
from .saving import SaveText

NOTICE = (
    "O arquivo é lido neste computador, sem enviar nada à IA. Com um link, este computador acessa "
    "o site informado."
)
SHOWN_CHARS = 200_000  # mais que isso deixaria a caixa lenta; o arquivo salvo tem tudo


class ReadingCard(Card):
    changed = Signal(object)  # o Document lido, também depois do OCR; None quando a origem muda

    def __init__(self, ctx: Any) -> None:
        super().__init__("Documento")
        self.ctx = ctx
        self.may_forget: Callable[[], bool] = lambda: True  # a página pergunta o que se perderia
        self._read_url = ""
        self.path: Path | None = None
        self.source: source.Source | None = None
        self.task: asyncio.Task | None = None
        self._cancel = threading.Event()
        self._progress = (0, 0)
        self._stage, self._started = "", 0.0
        self._keeps = self._cancelling = False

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
        self.notes = StatusLabel()
        self.body.addWidget(self.notes)
        self.ocr_button = button("", icon="text")
        self.ocr_button.clicked.connect(self.recognize)
        self.text_button = button("Ver texto")
        self.text_button.clicked.connect(self._toggle_text)
        self.save_button = SaveText(ctx, self._text_file, "Salvar texto")
        self.save_button.saved.connect(
            lambda path: self.status.show_message(f"Salvo em {path}", "ok")
        )
        self.body.addLayout(row(self.ocr_button, self.text_button, self.save_button))
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setAccessibleName("Texto lido do documento")
        self.text.setMinimumHeight(220)
        self.body.addWidget(self.text)
        self._hide_text()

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
        if not self.may_forget():
            return
        self._forget()
        self.path = Path(path) if path else None
        self.file_label.setText(self.path.name if self.path else "Nenhum arquivo escolhido.")
        if self.path:
            self.url.clear()
            self.read()
        self._show_state()

    def set_url(self, url: str) -> None:
        if not self.may_forget():
            return
        self._forget()
        self.path = None
        self.file_label.setText("Nenhum arquivo escolhido.")
        self.url.setText(url)
        self._show_state()

    def _url_edited(self, text: str) -> None:
        if self.path is not None or self.source is not None or self.busy:
            if not self.may_forget():
                self.url.setText("" if self.path else self._read_url)
                return
            self._forget()
            self.path = None
            self.file_label.setText("Nenhum arquivo escolhido.")
            self._show_state()

    def _forget(self) -> None:
        self._stop()
        had = self.source is not None
        self.source = None
        self.status.clear()
        self._hide_text()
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
        if not self.may_forget():
            return
        self._forget()
        self._read_url = "" if path else url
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
        self._hide_text()
        self.status.show_message(self._describe(found.document), "ok")
        self.changed.emit(found.document)

    def recognize(self) -> None:
        """OCR das páginas digitalizadas, neste computador. Cancelar guarda as que já saíram."""
        found = self.source
        if self.busy or found is None or not (numbers := pages_to_ocr(found.document)):
            return
        cancel = self._cancel
        report = self._report(cancel)

        async def work() -> source.Source:
            with self.ctx.files.temp_dir() as folder:
                document = await asyncio.to_thread(
                    read_scans,
                    found.pdf,
                    found.document,
                    numbers,
                    folder,
                    cancel=cancel,
                    on_progress=report,
                )
            return replace(found, document=document)

        self._start(work(), self._recognized, "Reconhecendo o texto…", keeps=True)

    def _recognized(self, found: source.Source) -> None:
        before = len(pages_to_ocr(self.source.document))
        left = len(pages_to_ocr(found.document))
        self._read(found)
        if left:
            what = "Reconhecimento cancelado" if self._cancelling else "Reconhecimento incompleto"
            self.status.show_message(
                f"{what}: {before - left} de {before} páginas prontas foram guardadas.", "warn"
            )

    def _describe(self, document: Document) -> str:
        if not document.paged:
            return "Texto lido."
        count, scans = len(document.pages), len(pages_to_ocr(document))
        text = "1 página" if count == 1 else f"{count} páginas"
        if scans:
            text += f", {scans} digitalizada{'s' if scans > 1 else ''}"
        return f"{text}."

    # -- texto lido --------------------------------------------------------------------
    def _toggle_text(self) -> None:
        if not self.text.isHidden():
            self._hide_text()
            return
        text = numbered_text(self.document)
        if len(text) > SHOWN_CHARS:
            text = text[:SHOWN_CHARS] + "\n\n[A tela mostra só o começo. “Salvar texto” traz tudo.]"
        self.text.setPlainText(text)
        self.text.show()
        self.text_button.setText("Ocultar texto")

    def _hide_text(self) -> None:
        self.text.clear()
        self.text.hide()
        self.text_button.setText("Ver texto")

    def _text_file(self) -> tuple[str, str]:
        return f"texto-{time.strftime('%Y%m%d-%H%M%S')}.txt", numbered_text(self.document)

    # -- trabalho em segundo plano -----------------------------------------------------
    def _report(self, cancel: threading.Event) -> Callable[[int, int], None]:
        def report(done: int, total: int) -> None:  # vem de outra thread
            if not cancel.is_set():
                self._progress = (done, total)

        return report

    def _start(
        self,
        work: Coroutine[Any, Any, Any],
        on_done: Callable[[Any], None],
        text: str,
        *,
        keeps: bool = False,
    ) -> None:
        """``keeps``: cancelar espera o trabalho parar e fica com o que ele já fez."""
        self._progress = (0, 0)
        self._stage, self._keeps, self._cancelling = text, keeps, False
        self._started = time.monotonic()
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
        if total and not self._cancelling:
            text = f"{self._stage} {done} de {total} páginas."
            self.status.show_message(f"{text}{self._time_left(done, total)}", "busy")

    def _time_left(self, done: int, total: int) -> str:
        """Pelo ritmo desta leitura, e só depois de algumas páginas."""
        spent = time.monotonic() - self._started
        if not self._keeps or done < min(3, total) or done >= total or spent < 1:
            return ""
        seconds = spent / done * (total - done)
        if seconds < 60:
            return " Falta menos de 1 minuto."
        return f" Faltam cerca de {round(seconds / 60)} min."

    def cancel(self) -> None:
        if not self.busy:
            return
        if self._keeps:
            self._cancelling = True
            self._cancel.set()
            self.cancel_button.setEnabled(False)
            self.status.show_message("Cancelando; as páginas prontas ficam guardadas…", "busy")
        else:
            self._stop()
            self.status.show_message("Leitura cancelada.")
            self._show_state()

    def _end(self) -> None:
        self.task = None
        self._timer.stop()
        if self._cancel.is_set():
            self._cancel = threading.Event()

    def _stop(self) -> None:
        """Abandona o que estiver em curso; o resultado que ainda chegar é ignorado."""
        self._cancel.set()
        self._cancel = threading.Event()
        task, self.task = self.task, None
        self._timer.stop()
        # O OCR para pelo aviso acima e então apaga as imagens dele: a tarefa espera por isso.
        if task is not None and not self._keeps and not task.get_loop().is_closed():
            task.cancel()

    def shutdown(self) -> None:
        self._stop()

    def _show_state(self) -> None:
        self.read_button.setEnabled(not self.busy)
        self.cancel_button.setVisible(self.busy)
        self.cancel_button.setEnabled(True)
        self.bar.setVisible(self.busy)
        self.clear_button.setEnabled(self.path is not None)
        document = self.document
        scans = len(pages_to_ocr(document)) if document else 0
        what = "a página digitalizada" if scans == 1 else f"as {scans} páginas digitalizadas"
        self.ocr_button.setText(f"Ler {what} neste computador")
        self.ocr_button.setVisible(bool(scans))
        self.ocr_button.setEnabled(not self.busy)
        for widget in (self.text_button, self.save_button):
            widget.setEnabled(document is not None)
        if document and document.warnings:
            self.notes.show_message("\n".join(document.warnings), "warn")
        else:
            self.notes.clear()
