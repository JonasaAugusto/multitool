"""Uma resposta falada: abre o microfone, grava e confirma que ele desligou (sem Qt)."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from . import microphone, voice


class VoiceSession:
    """``run`` bloqueia e vai em outra thread; ``stop`` pode ser ligado de qualquer uma, a
    qualquer momento, inclusive antes de o microfone abrir.
    """

    def __init__(self, device: microphone.Device | None = None, silence: float = 4.0) -> None:
        self.stop = threading.Event()
        self.still_on = False  # o Windows não confirmou o desligamento
        self._device = device
        self._silence = silence
        self._started = threading.Event()
        self._ended = threading.Event()

    def run(self, detector: Any, on_level: Callable[[float], None]) -> voice.Recording | None:
        """A gravação, com o microfone já fechado. None se pararam antes de ele abrir."""
        # A ordem importa: ou esta thread vê ``stop``, ou ``wait_off`` vê que ela começou.
        self._started.set()
        try:
            return None if self.stop.is_set() else self._record(detector, on_level)
        finally:
            self._ended.set()

    def _record(self, detector: Any, on_level: Callable[[float], None]) -> voice.Recording:
        stuck = len(microphone._STUCK)
        try:
            source = microphone.Microphone(self._device)
        except BaseException:
            self.still_on = len(microphone._STUCK) > stuck
            raise
        try:
            return voice.record(
                source, detector, stop=self.stop, silence=self._silence, on_level=on_level
            )
        finally:
            try:
                source.close()  # record já fechou; repetir confirma, ou tenta de novo
            except microphone.MicrophoneError:
                self.still_on = True

    def wait_off(self, timeout: float) -> bool:
        """Depois de ligar ``stop``: se o microfone está desligado, esperando até ``timeout``."""
        if not self._started.is_set():
            return True  # quando começar, verá ``stop`` e não abrirá nada
        return self._ended.wait(timeout) and not self.still_on
