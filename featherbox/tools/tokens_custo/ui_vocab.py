"""Cartão de um vocabulário: o que é, de onde vem, quanto pesa e o botão que o baixa."""

from __future__ import annotations

import asyncio
import logging
import threading

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QProgressBar

from featherbox_kit.download import DownloadCancelled, ModelError, Progress, format_bytes
from featherbox_kit.qt.widgets import Card, StatusLabel, button, muted, row

from . import vocab

_POLL_MS = 300
_USES = {
    "deepseek": "Dá a contagem exata do DeepSeek Flash e do V4 Pro.",
    "o200k": (
        "Dá a contagem exata do GPT-4o, GPT-4.1 e GPT-5. Para os demais da OpenAI, Claude e "
        "Gemini, melhora a estimativa, que continua sendo estimativa."
    ),
}
_log = logging.getLogger(__name__)


class VocabularyCard(Card):
    downloaded = Signal()

    def __init__(self, ctx, vocabulary_id: str, parent=None) -> None:
        self.item = vocab.VOCABULARIES[vocabulary_id]
        super().__init__(f"Vocabulário {self.item.label}", parent)
        self.ctx = ctx
        self.task: asyncio.Task | None = None
        self._cancel = threading.Event()
        self._progress = Progress()
        self._timer = QTimer(self, interval=_POLL_MS)
        self._timer.timeout.connect(self._tick)
        self.body.addWidget(muted(_USES[vocabulary_id]))
        self.address = StatusLabel()  # dá para selecionar e copiar
        self.address.show_message(
            f"Download de {format_bytes(self.item.file.size)}, licença {self.item.license}. "
            f"Origem: {self.item.source}".replace("/", "/\u200b")
        )
        self.body.addWidget(self.address)
        self.run_button = button("Baixar")
        self.run_button.clicked.connect(self._clicked)
        self.body.addLayout(row(self.run_button))
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.hide()
        self.body.addWidget(self.bar)
        self.status = StatusLabel()
        self.body.addWidget(self.status)
        self.show_state()

    def show_state(self) -> None:
        if self.task is not None:
            return
        ready = vocab.is_ready(self.ctx.models_dir, self.item.id)
        self.run_button.setText("Conferir ou baixar de novo" if ready else "Baixar")
        if ready:
            self.status.show_message("Baixado.", "ok")
        else:
            self.status.clear()

    def _clicked(self) -> None:
        if self.task is None:
            self.start()
        else:
            self.cancel()

    def start(self) -> None:
        self._cancel = threading.Event()
        self._progress = Progress()
        self.run_button.setText("Cancelar")
        self.bar.setValue(0)
        self.bar.show()
        self.status.show_message("Baixando…", "busy")
        self._timer.start()
        self.task = self.ctx.run_async(
            asyncio.to_thread(
                vocab.download, self.ctx.models_dir, self.item.id, self._progress, self._cancel
            ),
            self._done,
            self._failed,
        )

    def cancel(self) -> None:
        self._cancel.set()
        self.run_button.setEnabled(False)
        self.run_button.setText("Cancelando…")

    def _tick(self) -> None:
        self.bar.setValue(int(self._progress.fraction * 1000))
        if self._progress.stage and not self._cancel.is_set():
            self.status.show_message(self._progress.stage, "busy")

    def _finish(self) -> None:
        self.task = None
        self._timer.stop()
        self.bar.hide()
        self.run_button.setEnabled(True)
        self.show_state()

    def _done(self, _path: object) -> None:
        self._finish()
        self.downloaded.emit()

    def _failed(self, error: Exception) -> None:
        self._finish()
        if isinstance(error, DownloadCancelled):
            text = "Interrompido. O que já foi baixado fica guardado para continuar depois."
            self.status.show_message(text, "warn")
        elif isinstance(error, ModelError):
            self.status.show_message(str(error), "error")
        else:
            _log.error("Falha inesperada no vocabulário: %s", type(error).__name__)
            self.status.show_message(f"Falha inesperada ({type(error).__name__}).", "error")

    def shutdown(self) -> None:
        self._cancel.set()
        self._timer.stop()
