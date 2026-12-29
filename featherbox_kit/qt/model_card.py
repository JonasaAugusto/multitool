"""Cartão de um modelo: o que é, quanto pesa, licença e origem. Só baixa quando o usuário clica."""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QProgressBar

from ..download import DownloadCancelled, ModelError, Progress, format_bytes
from .widgets import Card, StatusLabel, button, dialogs, muted, row

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ModelOffer:
    """O que mostrar antes do download. ``origin`` é texto puro: "huggingface.co/autor/nome".

    ``shared``: o mesmo arquivo serve a outras ferramentas, e quem for remover precisa saber.
    """

    title: str
    size: int
    license: str
    origin: str
    shared: bool = False


@dataclass(frozen=True)
class Words:
    """Os textos que mudam quando o que se baixa não é um modelo."""

    download: str = "Baixar modelo"
    remove: str = "Remover modelo"
    ready: str = "Modelo pronto para usar."
    busy: str = "Baixando o modelo."
    missing: str = "Modelo ainda não baixado."
    done: str = "Modelo baixado e verificado."
    failed: str = "Não foi possível baixar o modelo. Confira o espaço em disco e tente de novo."
    ask_remove: str = "Apagar o modelo baixado pelo app? Para usá-lo de novo será preciso baixar."
    ask_remove_shared: str = (
        " Este modelo é o mesmo para todas as ferramentas que o usam: nenhuma delas vai "
        "funcionar com ele até o próximo download."
    )
    locked: str = "Não foi possível apagar o modelo. Feche o que estiver usando e tente de novo."


class ModelCard(Card):
    """``ctx`` só precisa de ``run_async``. ``download`` roda em outra thread e bloqueia.

    ``partial_bytes`` conta o que está na pasta do app, completo ou não: é o que ``remove`` apaga.
    """

    ready_changed = Signal(bool)
    words = Words()

    def __init__(
        self,
        ctx: Any,
        offer: ModelOffer,
        *,
        is_ready: Callable[[], bool],
        partial_bytes: Callable[[], int],
        download: Callable[[Progress, threading.Event], Any],
        remove: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(offer.title)
        self.ctx = ctx
        self.offer = offer
        self.ready = False
        self._is_ready = is_ready
        self._partial_bytes = partial_bytes
        self._download = download
        self._remove = remove
        self._downloading = False
        self._closed = False
        self._cancel = threading.Event()
        self._progress = Progress()

        self.status = StatusLabel()
        self.details = muted(
            f"Baixado uma única vez de {offer.origin} (licença {offer.license}), só quando você "
            "clicar. Depois disso, funciona neste computador, sem internet."
        )
        self.download_button = button(
            f"{self.words.download} ({format_bytes(offer.size)})", "primary", "cloud"
        )
        self.stop_button = button("Interromper download", icon="stop")
        self.remove_button = button(self.words.remove, "danger")
        for widget, action in (
            (self.download_button, "Baixar"),
            (self.stop_button, "Interromper download"),
            (self.remove_button, "Remover"),
        ):
            widget.setAccessibleName(f"{action}: {offer.title}")
        self.download_button.clicked.connect(self.start)
        self.stop_button.clicked.connect(self.stop)
        self.remove_button.clicked.connect(self.remove)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setAccessibleName(f"Andamento do download: {offer.title}")
        self.bar.hide()
        self.message = StatusLabel()
        for widget in (self.status, self.details, self.bar, self.message):
            self.body.addWidget(widget)
        self.body.addLayout(row(self.download_button, self.stop_button, self.remove_button))
        self._timer = QTimer(self)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._tick)
        self.refresh()

    def refresh(self) -> None:
        """Relê o disco: outra ferramenta pode ter baixado ou removido o mesmo modelo."""
        ready = self._is_ready()
        partial = self._partial_bytes()
        if ready:
            self.status.show_message(self.words.ready, "ok")
        elif self._downloading:
            self.status.show_message(self.words.busy, "busy")
        elif partial:
            self.status.show_message(
                f"Download incompleto: {format_bytes(partial)} de "
                f"{format_bytes(self.offer.size)}. Clique em baixar para continuar.",
                "warn",
            )
        else:
            self.status.show_message(self.words.missing, "warn")
        self.download_button.setVisible(not ready and not self._downloading)
        self.stop_button.setVisible(self._downloading)
        self.stop_button.setEnabled(not self._cancel.is_set())
        self.remove_button.setVisible(
            self._remove is not None and partial > 0 and not self._downloading
        )
        if ready != self.ready:
            self.ready = ready
            self.ready_changed.emit(ready)

    def start(self) -> None:
        if self._downloading or self._closed:
            return
        self._downloading = True
        self._cancel = threading.Event()
        self._progress = Progress(total=self.offer.size)
        self.bar.setValue(0)
        self.bar.show()
        self.message.show_message("Conectando…", "busy")
        self.ctx.run_async(
            asyncio.to_thread(self._download, self._progress, self._cancel),
            lambda _: self._finished(None),
            self._finished,
        )
        self._timer.start()
        self.refresh()

    def stop(self) -> None:
        self._cancel.set()
        self.stop_button.setEnabled(False)

    def remove(self) -> None:
        if self._remove is None or self._downloading:
            return
        question = self.words.ask_remove
        if self.offer.shared:
            question += self.words.ask_remove_shared
        if not dialogs.confirm(self, self.words.remove, question, "Remover"):
            return
        self.message.clear()
        try:
            self._remove()
        except OSError as error:
            _log.error("Falha ao remover o modelo: %s", type(error).__name__)
            self.message.show_message(self.words.locked, "error")
        self.refresh()

    def shutdown(self) -> None:
        """Cancela o download; o que já foi baixado fica para a retomada."""
        self._closed = True
        self._cancel.set()
        self._timer.stop()

    def _tick(self) -> None:
        progress = self._progress
        self.bar.setValue(int(progress.fraction * 1000))
        self.message.show_message(
            f"{progress.stage or 'Conectando…'} {format_bytes(progress.done)} de "
            f"{format_bytes(progress.total)}",
            "busy",
        )

    def _finished(self, error: Exception | None) -> None:
        self._downloading = False
        if self._closed:
            return
        self._timer.stop()
        self.bar.hide()
        if error is None:
            self.message.show_message(self.words.done, "ok")
        elif isinstance(error, DownloadCancelled):
            self.message.show_message(
                "Download interrompido. A parte baixada foi mantida para continuar depois."
            )
        elif isinstance(error, ModelError):
            self.message.show_message(str(error), "error")
        else:
            _log.error("Falha inesperada no download: %s", type(error).__name__)
            self.message.show_message(self.words.failed, "error")
        self.refresh()
