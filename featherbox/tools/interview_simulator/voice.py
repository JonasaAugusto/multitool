"""Resposta falada: quando há fala, a gravação e o texto, tudo neste computador (sem Qt)."""

from __future__ import annotations

import math

SAMPLE_RATE = 16000
FRAME_SAMPLES = 512  # o detector analisa quadros de 32 ms
FRAME_SECONDS = FRAME_SAMPLES / SAMPLE_RATE

# Medido com sons curtos: uma tosse chega a 0,99, mas só por 0,13 s; "Sim." passa de 0,3 s.
_SPEECH = 0.8
_SPEECH_FRAMES = math.ceil(0.2 / FRAME_SECONDS)
_MARGIN = math.ceil(0.5 / FRAME_SECONDS)
_NEARBY = math.ceil(2.0 / FRAME_SECONDS)


class SpeechTracker:
    """Diz quando a fala começou e terminou, a partir da probabilidade de cada quadro de 32 ms.

    Só conta como fala a voz mantida por 0,2 s seguidos: tosse, espirro e batida não começam nem
    adiam o fim. ``silence``: segundos sem fala que encerram a resposta; 0 desliga esse fim.
    """

    def __init__(self, silence: float = 4.0) -> None:
        self.has_speech = False
        self._limit = math.ceil(silence / FRAME_SECONDS) if silence > 0 else 0
        self._frames = 0
        self._run = 0  # quadros seguidos com voz até agora
        self._last_speech = 0  # fala confirmada: é dela que se conta o silêncio
        self._start = self._end = -_NEARBY - 1  # trecho a guardar
        self._finished = False

    def feed(self, probability: float) -> str:
        """Recebe um quadro e devolve "começou", "terminou" ou vazio, uma vez cada."""
        frame = self._frames
        self._frames += 1
        if probability > _SPEECH:  # NaN não passa: conta como silêncio
            self._run += 1
            # Um "é" curto não confirma fala, mas perto dela entra no trecho, para não ser cortado.
            if frame - self._end <= _NEARBY:
                self._end = frame
            elif not self.has_speech:
                self._start = self._end = frame
            if self._run >= _SPEECH_FRAMES:
                self._last_speech = self._end = frame
                if not self.has_speech:
                    self.has_speech = True
                    return "começou"
            return ""
        self._run = 0
        if (
            self.has_speech
            and self._limit
            and not self._finished
            and frame - self._last_speech >= self._limit
        ):
            self._finished = True
            return "terminou"
        return ""

    @property
    def span(self) -> tuple[int, int] | None:
        """Quadros [início, fim) da fala, com 0,5 s de margem; None se não houve fala."""
        if not self.has_speech:
            return None
        return max(0, self._start - _MARGIN), min(self._frames, self._end + 1 + _MARGIN)
