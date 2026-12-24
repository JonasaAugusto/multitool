"""Responder falando: liga o microfone por clique, mostra que ele está ligado e entrega o texto.

O painel nunca envia nada. O texto sai em ``text_ready`` e quem conversa com a IA é a tela.
"""

from __future__ import annotations

import asyncio
import logging
import math
import threading
import time
from functools import partial
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSize, QTimer, Signal
from PySide6.QtGui import QHideEvent, QTextCursor
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from featherbox_kit.download import downloaded_bytes, total_size
from featherbox_kit.qt import icons, theme
from featherbox_kit.qt.model_card import ModelCard, ModelOffer
from featherbox_kit.qt.widgets import Card, StatusLabel, button, muted, row, subtitle
from featherbox_kit.transcription import model as whisper

from . import microphone, voice
from .voice_session import VoiceSession

_log = logging.getLogger(__name__)

PRIVACY = (
    "O microfone só liga quando você clica, e a faixa “Microfone ligado” fica na tela até ele "
    "desligar. O som vira texto neste computador: não é gravado em arquivo nem enviado. O texto "
    "entra na sua resposta, para você corrigir antes de enviar."
)
NO_SPEECH = "Não ouvi fala. Sua resposta escrita continua como estava."
MUTED = "O microfone só mandou silêncio: ele pode estar mudo ou bloqueado. Nada foi transcrito."
STILL_ON = "O microfone pode continuar ligado"
MISSING = "Para responder falando, baixe os modelos que faltam, logo abaixo. São gratuitos."
_ICON, _FOLDER = "microphone.svg", Path(__file__).parent
_SILENCES = (2, 3, 4, 5, 7, 10)
_OFF_TIMEOUT = 1.0  # segundos que o fechamento da tela espera pelo desligamento


class _DeviceBox(QComboBox):
    """Microfones ligados agora: a lista é refeita ao abrir. Só consulta, não liga nenhum."""

    def __init__(self) -> None:
        super().__init__()
        self.setAccessibleName("Microfone")
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(16)
        self._devices: list[microphone.Device | None] = [None]
        self.addItem("Padrão do Windows")

    def showPopup(self) -> None:
        self.reload()
        super().showPopup()

    def reload(self) -> None:
        chosen = self.device
        try:
            found = microphone.devices()
        except microphone.MicrophoneError:
            found = []  # o motivo aparece ao tentar gravar
        same = [d for d in found if d == chosen] or [
            d for d in found if chosen is not None and d.name == chosen.name
        ]
        names = ["Padrão do Windows", *(d.name for d in found)]
        self._devices = [None, *found]
        if chosen is not None and not same:  # continua escolhido: outro nunca toma o lugar dele
            self._devices.append(chosen)
            names.append(f"{chosen.name} (desconectado)")
        self.clear()
        self.addItems(names)
        self.setCurrentIndex(self._devices.index(same[0] if same else chosen))

    @property
    def device(self) -> microphone.Device | None:
        return self._devices[max(0, self.currentIndex())]


class _OnAir(QWidget):
    """A faixa de microfone ligado: ícone, palavras, tempo e volume."""

    def __init__(self) -> None:
        super().__init__()
        self._since = 0.0
        self._icon = QLabel()
        self.title = subtitle("")
        self.title.setWordWrap(False)
        self.clock = QLabel()
        self.clock.setAccessibleName("Tempo de gravação")
        self.level = QProgressBar()
        self.level.setAccessibleName("Volume do microfone")
        self.level.setRange(0, 100)
        self.level.setTextVisible(False)
        self.level.setFixedHeight(10)
        self.level.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._tick)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        for widget in (self._icon, self.title, self.clock):
            layout.addWidget(widget)
        layout.addWidget(self.level, 1)
        self.hide()

    def turn_on(self) -> None:
        self._show("Microfone ligado", theme.current().danger)
        self._since = time.monotonic()
        self.level.setValue(0)
        self._tick()
        self._timer.start()
        self.clock.show()
        self.level.show()

    def turn_off(self) -> None:
        self._timer.stop()
        self.hide()

    def warn(self) -> None:
        self._timer.stop()
        self.clock.hide()
        self.level.hide()
        self._show(STILL_ON, theme.current().warn)

    def set_level(self, peak: float) -> None:
        # Em decibéis: a fala comum quase não moveria uma barra linear.
        decibels = 20 * math.log10(peak) if peak > 0 else -60
        self.level.setValue(round(max(0.0, 1 + decibels / 60) * 100))

    def _show(self, text: str, color: str) -> None:
        self._icon.setPixmap(icons.pixmap(_ICON, color, 24, _FOLDER))
        self._icon.setFixedSize(QSize(24, 24))
        self.title.setText(text)
        self.show()

    def _tick(self) -> None:
        seconds = int(time.monotonic() - self._since)
        self.clock.setText(f"{seconds // 60}:{seconds % 60:02} de {voice.MAX_SECONDS // 60}:00")


class SpokenText:
    """O trecho falado dentro da caixa de resposta. Acompanha o que a pessoa edita em volta."""

    def __init__(self, box: QPlainTextEdit) -> None:
        self._box = box
        self._start = self._end = QTextCursor(box.document())

    @property
    def exists(self) -> bool:
        return self._end.position() > self._start.position()

    def put(self, text: str, *, replace: bool) -> None:
        """No fim da resposta ou, com ``replace``, no lugar do último trecho falado."""
        cursor = QTextCursor(self._box.document())
        cursor.beginEditBlock()
        if replace and self.exists:
            cursor.setPosition(self._start.position())
            cursor.setPosition(self._end.position(), QTextCursor.MoveMode.KeepAnchor)
            cursor.removeSelectedText()
        else:
            cursor.movePosition(QTextCursor.MoveOperation.End)
            before = self._box.toPlainText()
            if before and not before[-1].isspace():
                cursor.insertText("\n" if before.strip() else "")
        start = cursor.position()
        cursor.insertText(text)
        cursor.endEditBlock()
        self._start = QTextCursor(self._box.document())
        self._start.setPosition(start)
        self._end = QTextCursor(self._box.document())
        self._end.setPosition(cursor.position())
        self._end.setKeepPositionOnInsert(True)  # o que for escrito depois não é fala
        self._box.setTextCursor(cursor)


class VoicePanel(Card):
    """``text_ready(texto, trocar)``: a fala transcrita, e se troca a anterior.

    ``busy_changed``: gravando ou transcrevendo. Quando o texto sai, o painel já está livre.
    """

    text_ready = Signal(str, bool)
    busy_changed = Signal(bool)
    _level = Signal(float)  # vem da thread da gravação

    def __init__(self, ctx: Any) -> None:
        super().__init__("Responder falando (opcional)")
        self.ctx = ctx
        self.phase = ""  # "" | "preparando" | "gravando" | "transcrevendo"
        self._session: VoiceSession | None = None
        self._discard = False  # a gravação em andamento não interessa mais
        self._replace = False
        self._pending: voice.Recording | None = None  # à espera do texto; só na memória
        self._cancel = threading.Event()
        self._job = 0  # os retornos de um trabalho abandonado são ignorados
        self._notes: list[str] = []
        self._talking = self._enabled = self._again = False
        self._stuck = self._closed = False
        self._build()
        self._level.connect(self.on_air.set_level)
        self._refresh()

    # -- montagem -------------------------------------------------------------
    def _build(self) -> None:
        self.on_air = _OnAir()
        self.speak_button = button("Responder falando")
        self.speak_button.setIcon(icons.icon(_ICON, theme.current().text, _FOLDER))
        self.speak_button.clicked.connect(lambda: self.speak())
        self.again_button = button("Gravar de novo")
        self.again_button.setAccessibleDescription("Troca só o último trecho falado.")
        self.again_button.clicked.connect(lambda: self.speak(replace=True))
        self.stop_button = button("Parar e transcrever", "primary", "stop")
        self.stop_button.clicked.connect(self.stop)
        self.retry_button = button("Transcrever de novo")
        self.retry_button.clicked.connect(self._transcribe)
        self.discard_button = button("Descartar gravação")
        self.discard_button.clicked.connect(self.cancel)
        self.devices = _DeviceBox()
        self.silence = QComboBox()
        self.silence.setAccessibleName("Quando parar sozinho")
        for seconds in _SILENCES:
            self.silence.addItem(f"Parar após {seconds} s de silêncio", seconds)
        self.silence.addItem("Parar só pelo botão", 0)
        self.silence.setCurrentIndex(_SILENCES.index(4))
        self.status = StatusLabel()
        self.controls = QWidget()
        layout = QVBoxLayout(self.controls)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(self.on_air)
        layout.addLayout(
            row(
                self.speak_button,
                self.again_button,
                self.stop_button,
                self.retry_button,
                self.discard_button,
            )
        )
        layout.addLayout(row(self.devices, self.silence))
        self.models_button = button("Modelos de voz")
        self.models_button.clicked.connect(lambda: self._show_models(self.models.isHidden()))
        self.body.addWidget(muted(PRIVACY))
        self.body.addWidget(self.controls)
        self.body.addWidget(self.status)
        self.body.addLayout(row(self.models_button))
        self.body.addWidget(self._build_models())

    def _build_models(self) -> QWidget:
        folder = self.ctx.models_dir

        def shared() -> Path:
            return whisper.shared_dir(folder)

        self.detector_card = ModelCard(
            self.ctx,
            ModelOffer(
                "Detector de voz Silero VAD",
                voice.MODEL.size,
                voice.LICENSE,
                "github.com/snakers4/silero-vad",
            ),
            is_ready=lambda: voice.locate_model(folder) is not None,
            partial_bytes=lambda: downloaded_bytes(folder / voice.FOLDER, (voice.MODEL,)),
            download=partial(voice.download_model, folder),
            remove=partial(voice.remove_model, folder),
        )
        # Sem ``remove``: apagaria o modelo também das outras ferramentas que transcrevem.
        self.whisper_card = ModelCard(
            self.ctx,
            ModelOffer(
                "Transcrição Whisper large-v3",
                total_size(whisper.FILES),
                "MIT",
                f"huggingface.co/{whisper.REPOSITORY}",
                shared=True,
            ),
            is_ready=lambda: whisper.locate(shared()) is not None,
            partial_bytes=lambda: downloaded_bytes(shared() / whisper.FOLDER, whisper.FILES),
            download=lambda progress, cancel: whisper.download(
                shared() / whisper.FOLDER, progress, cancel
            ),
        )
        self.models = QWidget()
        layout = QVBoxLayout(self.models)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        layout.addWidget(muted("O Whisper é o mesmo das outras ferramentas que transcrevem."))
        for card in (self.detector_card, self.whisper_card):
            layout.addWidget(card)
            card.ready_changed.connect(self._model_changed)
        self.models.hide()
        return self.models

    # -- para a tela ----------------------------------------------------------
    @property
    def busy(self) -> bool:
        return bool(self.phase)

    @property
    def holding(self) -> bool:
        """Se há fala ainda sem texto, que se perderia."""
        return self.busy or self._pending is not None

    def set_available(self, talking: bool, enabled: bool, again: bool) -> None:
        """``talking``: há pergunta a responder; ``again``: há um trecho falado para trocar."""
        self._talking, self._enabled, self._again = talking, enabled, again
        self._refresh()

    def reload(self) -> None:
        """Relê modelos e microfones: podem ter mudado enquanto a tela estava escondida."""
        self.detector_card.refresh()
        self.whisper_card.refresh()
        if not self.busy:
            self.devices.reload()

    def speak(self, *, replace: bool = False) -> None:
        """Só o clique chama. Confere os modelos antes de ligar o microfone."""
        if self.busy or self._closed or self._stuck or not (self._talking and self._enabled):
            return
        self.detector_card.refresh()
        self.whisper_card.refresh()
        if not (self.detector_card.ready and self.whisper_card.ready):
            self._show_models(True)
            self.status.show_message(MISSING, "warn")
            return
        self._pending = None
        self._notes = []
        self._replace = replace
        self._discard = False
        self._session = VoiceSession(self.devices.device, self.silence.currentData())
        self.status.show_message("Preparando. O microfone ainda está desligado.", "busy")
        self._set_phase("preparando")
        self._run(asyncio.to_thread(voice.load_detector, self.ctx.models_dir), self._turn_on)

    def stop(self) -> None:
        """Desliga o microfone e aproveita o que foi dito."""
        if self.phase == "preparando":
            self.cancel()
        elif self.phase == "gravando":
            self._session.stop.set()
            self.stop_button.setEnabled(False)

    def cancel(self) -> None:
        """Desliga o microfone e joga fora a fala ainda sem texto."""
        had_speech = self.holding and self.phase != "preparando"
        self._discard = True
        self._pending = None
        self._cancel.set()
        if self._session is not None:
            self._session.stop.set()
        if self.phase != "gravando":  # gravando, a faixa espera o microfone desligar
            self._job += 1
            self._set_phase("")
        if had_speech:
            self.status.show_message("Gravação descartada.")
        else:
            self.status.clear()

    def shutdown(self) -> None:
        self._closed = True
        self._job += 1
        self._pending = None
        self._cancel.set()
        session = self._session
        if session is not None:
            session.stop.set()
            if session.wait_off(_OFF_TIMEOUT) and self.phase == "gravando":
                self.on_air.turn_off()
                self.ctx.clear_signal()
        self.detector_card.shutdown()
        self.whisper_card.shutdown()

    def hideEvent(self, event: QHideEvent) -> None:
        """Outra ferramenta, janela minimizada ou fechada: ninguém vê a faixa, então desliga."""
        super().hideEvent(event)
        self.stop()

    # -- etapas ---------------------------------------------------------------
    def _run(self, work: Any, done: Any) -> None:
        self._job += 1
        job = self._job

        def deliver(callback: Any, value: Any) -> None:
            if job == self._job:
                callback(value)

        self.ctx.run_async(work, partial(deliver, done), partial(deliver, self._failed))

    def _turn_on(self, detector: Any) -> None:
        session = self._session
        self.status.clear()
        self.on_air.turn_on()  # antes de abrir o aparelho
        self.ctx.set_signal("busy", "Microfone ligado")
        self._set_phase("gravando")
        self._run(asyncio.to_thread(session.run, detector, self._level.emit), self._recorded)

    def _turned_off(self) -> None:
        if self._session is not None and self._session.still_on:
            self._stuck = True
            self.on_air.warn()
            self.ctx.set_signal("error", STILL_ON)
        elif self.phase == "gravando":
            self.on_air.turn_off()
            self.ctx.clear_signal()

    def _recorded(self, recording: voice.Recording | None) -> None:
        self._turned_off()
        if self._discard or recording is None:
            self._set_phase("")
            return
        if recording.error:
            self._notes.append(recording.error)
        if not recording.has_speech:
            self._set_phase("")
            reason = recording.error or (MUTED if recording.muted else NO_SPEECH)
            self.status.show_message(reason, "warn")
            return
        if recording.ended_by == "limite":
            self._notes.append("A gravação parou no limite de 5 minutos.")
        self._pending = recording
        self._transcribe()

    def _transcribe(self) -> None:
        if self._pending is None or self.phase == "transcrevendo" or self._closed:
            return
        self._cancel = threading.Event()
        self._discard = False
        self.status.show_message(
            "Microfone desligado. Transcrevendo neste computador; pode demorar.", "busy"
        )
        self._set_phase("transcrevendo")
        self._run(
            voice.transcribe_answer(self._pending, self.ctx.models_dir, cancel=self._cancel),
            self._transcribed,
        )

    def _transcribed(self, text: str) -> None:
        self._pending = None
        self._set_phase("")
        if not text.strip():
            self._notes.append("Não reconheci palavras. Sua resposta continua como estava.")
        self.status.show_message("\n".join(self._notes), "warn")
        if text.strip():
            self.text_ready.emit(text.strip(), self._replace)

    def _failed(self, error: Exception) -> None:
        self._turned_off()
        self._set_phase("")
        if self._discard:
            return
        if isinstance(error, voice.VoiceError | microphone.MicrophoneError):
            text = str(error)
        else:  # só o tipo: a mensagem poderia trazer o que foi dito
            _log.error("Falha inesperada na voz: %s", type(error).__name__)
            text = "Não foi possível usar a voz."
        self.status.show_message(f"{text}\nVocê pode continuar por escrito.", "error")
        self.detector_card.refresh()
        self.whisper_card.refresh()
        if isinstance(error, voice.ModelMissing):
            self._show_models(True)

    # -- estado ---------------------------------------------------------------
    def _set_phase(self, phase: str) -> None:
        before, self.phase = self.busy, phase
        self._refresh()
        if self.busy != before:
            self.busy_changed.emit(self.busy)

    def _model_changed(self) -> None:
        ready = self.detector_card.ready and self.whisper_card.ready
        if ready and self.status.text() == MISSING:
            self.status.show_message("Modelos prontos. Clique em “Responder falando”.", "ok")

    def _show_models(self, visible: bool) -> None:
        self.models.setVisible(visible)
        self.models_button.setText("Ocultar modelos de voz" if visible else "Modelos de voz")

    def _refresh(self) -> None:
        idle = not self.busy
        usable = self._enabled and not self._stuck
        self.controls.setVisible(self._talking or self.busy or self._stuck)
        self.speak_button.setVisible(idle)
        self.speak_button.setEnabled(usable)
        self.again_button.setVisible(idle and self._again)
        self.again_button.setEnabled(usable)
        self.stop_button.setVisible(self.phase == "gravando")
        self.stop_button.setEnabled(True)
        self.retry_button.setVisible(idle and self._pending is not None)
        self.retry_button.setEnabled(self._enabled)
        self.discard_button.setVisible(self.holding)
        for field in (self.devices, self.silence):
            field.setEnabled(idle)
