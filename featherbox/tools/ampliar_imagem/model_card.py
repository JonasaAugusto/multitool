"""Cartão dos modelos: o que cada um é, de onde vem, e o download, que só começa por clique."""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QProgressBar

from featherbox_kit.download import (
    DownloadCancelled,
    ModelError,
    Progress,
    downloaded_bytes,
    format_bytes,
)
from featherbox_kit.qt.widgets import Card, StatusLabel, button, dialogs, muted, row

from . import model

_log = logging.getLogger(__name__)
NAMES = {"rapido": "Rápida", "maximo": "Qualidade máxima"}
MODEL_NAMES = {"rapido": "modelo rápido", "maximo": "modelo de qualidade máxima"}


class _Row:
    """As peças de um modelo."""

    def __init__(self, card: ModelCard, quality: str) -> None:
        chosen = model.MODELS[quality]
        self.status = StatusLabel()
        self.download = button(
            f"Baixar {MODEL_NAMES[quality]} ({format_bytes(chosen.file.size)})",
            icon="cloud",
        )
        self.download.clicked.connect(lambda: card.start(quality))
        self.stop = button("Interromper download", icon="stop")
        self.stop.clicked.connect(card.stop)
        self.remove = button("Remover modelo", "danger")
        self.remove.setAccessibleName(f"Remover {MODEL_NAMES[quality]}")
        self.remove.clicked.connect(lambda: card.remove(quality))
        card.body.addWidget(self.status)
        card.body.addWidget(muted(chosen.license_note))
        card.body.addLayout(row(self.download, self.stop, self.remove))


class ModelCard(Card):
    changed = Signal()  # um modelo chegou ou saiu, ou um download começou ou parou

    def __init__(self, ctx: Any) -> None:
        super().__init__("Modelos")
        self.ctx = ctx
        self.downloading = ""  # qualidade em download
        self.in_use = ""  # qualidade que a ampliação está usando
        self.task: asyncio.Task | None = None
        self._cancel = threading.Event()
        self._progress = Progress()
        self.body.addWidget(
            muted(
                "Cada qualidade usa um modelo, baixado uma única vez e só quando você clicar. "
                "Depois disso, tudo roda neste computador, sem internet."
            )
        )
        self.rows = {quality: _Row(self, quality) for quality in model.MODELS}
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setAccessibleName("Andamento do download")
        self.bar.hide()
        self.message = StatusLabel()
        self.body.addWidget(self.bar)
        self.body.addWidget(self.message)
        self._timer = QTimer(self)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._tick)
        self.refresh()

    def has(self, quality: str) -> bool:
        return model.locate(self.ctx.models_dir, quality) is not None

    def refresh(self) -> None:
        for quality, parts in self.rows.items():
            chosen = model.MODELS[quality]
            name, ready = NAMES[quality], self.has(quality)
            partial = downloaded_bytes(self.ctx.models_dir / chosen.folder, (chosen.file,))
            if ready:
                parts.status.show_message(f"{name}: pronto para usar.", "ok")
            elif self.downloading == quality:
                parts.status.show_message(f"{name}: baixando.", "busy")
            elif partial:
                parts.status.show_message(
                    f"{name}: download pela metade ({format_bytes(partial)} de "
                    f"{format_bytes(chosen.file.size)}). Clique em baixar para continuar.",
                    "warn",
                )
            else:
                parts.status.show_message(f"{name}: ainda não baixado.")
            parts.download.setVisible(not ready and self.downloading != quality)
            parts.download.setEnabled(not self.downloading)
            parts.stop.setVisible(self.downloading == quality)
            parts.remove.setVisible(bool(partial) and self.downloading != quality)
            parts.remove.setEnabled(self.in_use != quality)

    def set_in_use(self, quality: str) -> None:
        self.in_use = quality
        self.refresh()

    def start(self, quality: str) -> None:
        if self.downloading:
            return
        self.downloading = quality
        self._cancel = threading.Event()
        self._progress = Progress(total=model.MODELS[quality].file.size)
        self.bar.setValue(0)
        self.bar.show()
        self.message.show_message("Conectando…", "busy")
        self.task = self.ctx.run_async(
            asyncio.to_thread(
                model.download, self.ctx.models_dir, quality, self._progress, self._cancel
            ),
            lambda _: self._finished(None),
            self._finished,
        )
        self._timer.start()
        self.refresh()
        self.changed.emit()

    def stop(self) -> None:
        self._cancel.set()

    def _tick(self) -> None:
        progress = self._progress
        self.bar.setValue(int(progress.fraction * 1000))
        self.message.show_message(
            f"{progress.stage or 'Conectando…'} {format_bytes(progress.done)} de "
            f"{format_bytes(progress.total)}",
            "busy",
        )

    def _finished(self, error: Exception | None) -> None:
        self.downloading, self.task = "", None
        self._timer.stop()
        self.bar.hide()
        if error is None:
            self.message.show_message("Modelo baixado e conferido.", "ok")
        elif isinstance(error, DownloadCancelled):
            self.message.show_message(
                "Download interrompido. A parte já baixada foi mantida para continuar depois."
            )
        elif isinstance(error, ModelError):
            self.message.show_message(str(error), "error")
        else:
            _log.error("Falha inesperada no download: %s", type(error).__name__)
            self.message.show_message(
                "Não foi possível gravar o modelo. Confira o espaço em disco e tente de novo.",
                "error",
            )
        self.refresh()
        self.changed.emit()

    def remove(self, quality: str) -> None:
        if self.in_use == quality or self.downloading == quality:
            return
        if not dialogs.confirm(
            self,
            "Remover modelo",
            f"Apagar o {MODEL_NAMES[quality]}? Para usá-lo de novo, será preciso baixar outra vez.",
            "Remover",
        ):
            return
        model.remove(self.ctx.models_dir, quality)
        self.message.clear()
        self.refresh()
        self.changed.emit()

    def shutdown(self) -> None:
        self._cancel.set()
        self._timer.stop()
