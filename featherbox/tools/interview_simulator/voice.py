"""Resposta falada: quando há fala, a gravação e o texto, tudo neste computador (sem Qt)."""

from __future__ import annotations

import hashlib
import math
import os
import shutil
import threading
from collections.abc import Mapping
from pathlib import Path

from featherbox_kit.download import ModelFile, Progress, fetch, is_complete

SAMPLE_RATE = 16000
FRAME_SAMPLES = 512  # o detector analisa quadros de 32 ms
FRAME_SECONDS = FRAME_SAMPLES / SAMPLE_RATE
FRAME_BYTES = FRAME_SAMPLES * 2  # 16 bits

# Silero VAD 6.2.3, do repositório do autor. Revisão e hash fixos: só roda o que foi testado.
_REVISION = "5cd7945676eb32225748052e2e6a0580e4686a08"
MODEL = ModelFile(
    "silero_vad_16k_op15.onnx",
    1_289_603,
    "7ed98ddbad84ccac4cd0aeb3099049280713df825c610a8ed34543318f1b2c49",
)
MODEL_URL = (
    f"https://raw.githubusercontent.com/snakers4/silero-vad/{_REVISION}"
    f"/src/silero_vad/data/{MODEL.name}"
)
LICENSE = "MIT"
FOLDER = "silero-vad-6.2.3"

# Medido com sons curtos: uma tosse chega a 0,99, mas só por 0,13 s; "Sim." passa de 0,3 s.
_SPEECH = 0.8
_SPEECH_FRAMES = math.ceil(0.2 / FRAME_SECONDS)
_MARGIN = math.ceil(0.5 / FRAME_SECONDS)
_NEARBY = math.ceil(2.0 / FRAME_SECONDS)


class VoiceError(Exception):
    """A resposta falada não pôde ser usada. A mensagem pode ser mostrada ao usuário."""


class ModelMissing(VoiceError):
    """Falta baixar um modelo. Baixar é decisão do usuário."""


# -- quando há fala ------------------------------------------------------------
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


# -- modelo do detector --------------------------------------------------------
def default_models_dir(env: Mapping[str, str] | None = None) -> Path:
    """Onde procurar e baixar o detector fora do app. Não cria a pasta.

    A do Featherbox vem primeiro, para não baixar de novo o que ele já baixou.
    """
    env = os.environ if env is None else env
    local = env.get("LOCALAPPDATA") or env.get("XDG_DATA_HOME")
    base = Path(local) if local else Path.home() / ".local" / "share"
    app = base / "Featherbox" / "models" / "interview_simulator"
    own = base / "interview_simulator" / "modelos"  # a mesma que StandaloneContext usa
    return app if locate_model(app) else own


def locate_model(models_dir: Path) -> Path | None:
    """O detector já baixado, ou None. Confere só o tamanho; o SHA-256 é de ``load_detector``."""
    folder = models_dir / FOLDER
    return folder / MODEL.name if is_complete(folder, (MODEL,)) else None


def download_model(models_dir: Path, progress: Progress, cancel: threading.Event) -> Path:
    """Baixa o detector, com retomada e SHA-256. Bloqueia: rode fora da thread da interface."""
    existing = locate_model(models_dir)
    if existing and _sha256(existing) != MODEL.sha256:
        existing.unlink()  # fetch pula arquivo de tamanho certo: o corrompido nunca seria trocado
    return fetch(models_dir / FOLDER, [(MODEL_URL, MODEL)], progress, cancel) / MODEL.name


def remove_model(models_dir: Path) -> None:
    """Apaga só a pasta do detector."""
    shutil.rmtree(models_dir / FOLDER, ignore_errors=True)


def _sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def load_detector(models_dir: Path) -> Detector:
    """Confere e abre o detector. Bloqueia; chame antes de abrir o microfone."""
    path = locate_model(models_dir)
    if path is None:
        raise ModelMissing("Para responder falando é preciso baixar uma vez o detector de voz.")
    try:
        intact = _sha256(path) == MODEL.sha256
    except OSError:
        intact = False
    if not intact:
        raise VoiceError("O detector de voz está corrompido ou foi alterado. Baixe-o de novo.")
    return Detector(path)


class Detector:
    """O Silero VAD: a probabilidade de voz em cada quadro de 32 ms. Guarda estado entre quadros."""

    def __init__(self, path: Path) -> None:
        from featherbox_kit.inference import InferenceError, open_session

        try:
            self._session = open_session(path, threads=1)
        except InferenceError as error:
            raise VoiceError(str(error)) from None
        self.reset()

    def reset(self) -> None:
        """Esquece o que ouviu. ``record`` chama no começo de cada resposta."""
        import numpy as np

        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._context = np.zeros(64, dtype=np.float32)  # o fim do quadro anterior

    def probability(self, frame: bytes) -> float:
        """``frame``: 512 amostras de 16 bits; o que faltar é completado com zeros."""
        import numpy as np

        samples = np.frombuffer(frame.ljust(FRAME_BYTES, b"\0"), dtype="<i2") / np.float32(32768)
        window = np.concatenate([self._context, samples])
        output, self._state = self._session.run(
            ["output", "stateN"],
            {
                "input": window[None, :],
                "state": self._state,
                "sr": np.array(SAMPLE_RATE, dtype=np.int64),
            },
        )
        self._context = window[-64:]
        return float(output.reshape(-1)[0])
