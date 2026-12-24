"""Tela da separação de voz: testar e ouvir um trecho, separar a música inteira e salvar."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSignalBlocker, QTime
from PySide6.QtWidgets import QComboBox, QLabel, QTimeEdit

from featherbox_kit.download import ModelError, downloaded_bytes
from featherbox_kit.files import FileError
from featherbox_kit.media import Info, format_time
from featherbox_kit.qt.model_card import ModelCard, ModelOffer
from featherbox_kit.qt.widgets import (
    Card,
    FileDropArea,
    StatusLabel,
    ToolPage,
    button,
    muted,
    row,
)

from . import audio, catalog, logic

_log = logging.getLogger(__name__)
SAMPLE_SECONDS = 20
_EXTENSIONS = (
    *("mp3", "wav", "flac", "m4a", "aac", "ogg", "opus", "wma", "aiff", "aif"),
    *("mp4", "m4v", "mov", "mkv", "webm", "avi"),
)


def _explain(error: Exception) -> str:
    """Mensagem para o usuário; de um erro inesperado, só o tipo vai para o log."""
    if isinstance(error, logic.SeparationError | audio.AudioError | ModelError | FileError):
        return str(error)
    _log.error("Falha inesperada na separação de voz: %s", type(error).__name__)
    if isinstance(error, OSError):
        return "Não foi possível ler ou gravar. Confira o espaço em disco e o acesso à pasta."
    return "Erro inesperado. Tente de novo."


def _clock(seconds: float) -> str:
    return format_time(seconds).partition(",")[0]  # sem os milésimos


async def _in_thread(cancel: threading.Event, function: Callable[..., Any], /, *args, **options):
    """Roda fora da tela. Se a tarefa for encerrada, só sai depois que a função parar."""
    work = asyncio.ensure_future(asyncio.to_thread(function, *args, **options))
    try:
        return await asyncio.shield(work)
    except asyncio.CancelledError:
        cancel.set()
        with contextlib.suppress(Exception):
            await work
        raise


class SeparationPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.model = catalog.CHOSEN
        self.model_card: ModelCard | None = None
        self.info: Info | None = None
        self._reading: threading.Event | None = None  # cancela a leitura em andamento

        self._build_model()
        self._build_music()
        self.body.addStretch(1)
        self._update()

    # -- montagem -------------------------------------------------------------
    def _build_model(self) -> None:
        model, ctx = self.model, self.ctx
        if model is None:
            card = Card("Modelo de separação")
            notice = StatusLabel()
            notice.show_message(logic.NOT_CHOSEN, "warn")
            card.body.addWidget(notice)
            self.body.addWidget(card)
            return
        card = self.model_card = ModelCard(
            ctx,
            ModelOffer(
                model.title,
                model.file.size,
                "descrita abaixo",
                f"huggingface.co/{model.repository}",
            ),
            is_ready=lambda: catalog.locate(model, ctx.models_dir) is not None,
            partial_bytes=lambda: downloaded_bytes(ctx.models_dir / model.folder, (model.file,)),
            download=lambda progress, cancel: catalog.download(
                model, ctx.models_dir, progress, cancel
            ),
            remove=lambda: catalog.remove(model, ctx.models_dir),
        )
        notes = muted(
            f"Licença: {model.license_note}\n"
            f"Dados de treino: {model.data_note}\n"
            f"Qualidade: {model.quality_note}"
        )
        # Antes do botão de baixar, para ser lido antes do clique.
        card.body.insertWidget(card.body.indexOf(card.details) + 1, notes)
        card.ready_changed.connect(lambda _ready: self._update())
        self.body.addWidget(card)

    def _build_music(self) -> None:
        card = Card("Música")
        self.drop = FileDropArea(
            "Arraste uma música ou um vídeo aqui ou clique para escolher", _EXTENSIONS
        )
        self.drop.files_selected.connect(lambda paths: self.open_file(paths[0]))
        self.file_label = muted("Nenhum arquivo escolhido. O original nunca é alterado.")
        self.file_status = StatusLabel()
        self.track = QComboBox()
        self.track.setAccessibleName("Faixa de som")
        self.track.currentIndexChanged.connect(self._update)
        self.track_note = muted("O arquivo tem mais de uma faixa de som. Só a escolhida é usada.")
        self.quality = StatusLabel()
        self.quality.show_message(logic.QUALITY_NOTE, "warn")
        self.start = QTimeEdit()
        self.start.setDisplayFormat("HH:mm:ss")
        self.start.setAccessibleName("Início do trecho, em horas, minutos e segundos")
        self.start.timeChanged.connect(self._update)
        start_label = QLabel(f"Trecho de {SAMPLE_SECONDS} s a partir de")
        start_label.setBuddy(self.start)
        self.test_button = button("Testar um trecho", "primary", "play")
        self.whole_button = button("Separar a música inteira", icon="play")
        self.hint = muted("")
        for widget in (
            *(self.drop, self.file_label, self.file_status, self.track, self.track_note),
            self.quality,
        ):
            card.body.addWidget(widget)
        card.body.addLayout(row(start_label, self.start))
        card.body.addLayout(row(self.test_button, self.whole_button))
        card.body.addWidget(self.hint)
        self.music_card = card
        self.body.addWidget(card)

    # -- arquivo --------------------------------------------------------------
    def open_file(self, path: Path) -> None:
        """Lê só as informações do arquivo. Nada é separado."""
        path = Path(path)
        self._abandon()
        self.info = None
        self.file_label.setText(path.name)
        self.file_status.show_message("Lendo o arquivo…", "busy")
        reading = self._reading = threading.Event()

        def done(info: Info) -> None:
            if self._reading is reading:
                self._reading = None
                self._show_file(path, info)

        def failed(error: Exception) -> None:
            if self._reading is reading:
                self._reading = None
                self.file_status.show_message(_explain(error), "error")
                self._update()

        self.ctx.run_async(_in_thread(reading, audio.read_info, path, cancel=reading), done, failed)
        self._update()

    def _show_file(self, path: Path, info: Info) -> None:
        self.info = info
        self.file_status.clear()
        self.file_label.setText(f"{path.name}\nDuração: {_clock(info.duration)}.")
        with QSignalBlocker(self.track), QSignalBlocker(self.start):
            self.track.clear()
            for number, stream in enumerate(info.audios, 1):
                language = f", {stream.language}" if stream.language else ""
                channels = f"{stream.channels} canais" if stream.channels > 1 else "1 canal"
                self.track.addItem(f"Faixa {number}{language}, {channels}")
            last = min(max(0, math.ceil(info.duration) - 1), 24 * 3600 - 1)
            self.start.setTime(QTime(0, 0))
            self.start.setMaximumTime(QTime(0, 0).addSecs(last))
        self._update()

    # -- estado ---------------------------------------------------------------
    def _problem(self) -> str:
        """Por que ainda não dá para separar; vazio se der."""
        if self.model is None:
            return "Sem um modelo definido, não há como separar."
        if self.info is None:
            return "Lendo o arquivo…" if self._reading else "Escolha uma música para começar."
        if not self.model_card.ready:
            return "Falta o modelo: baixe-o no cartão acima."
        return ""

    def _update(self) -> None:
        problem = self._problem()
        several = self.info is not None and len(self.info.audios) > 1
        self.drop.setEnabled(self.model is not None)
        self.track.setVisible(several)
        self.track_note.setVisible(several)
        self.start.setEnabled(self.info is not None)
        self.test_button.setEnabled(not problem)
        self.whole_button.setEnabled(False)
        self.hint.setText(problem)
        self.hint.setVisible(bool(problem))

    def on_show(self) -> None:
        if self.model_card is not None:
            self.model_card.refresh()
        self._update()

    # -- encerramento ---------------------------------------------------------
    def _abandon(self) -> None:
        """Cancela sem esperar: o que ainda vier será descartado."""
        if self._reading is not None:
            self._reading.set()
            self._reading = None

    def shutdown(self) -> None:
        self._abandon()
        if self.model_card is not None:
            self.model_card.shutdown()
