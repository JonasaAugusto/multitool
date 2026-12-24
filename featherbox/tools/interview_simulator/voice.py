"""Resposta falada: quando há fala, a gravação e o texto, tudo neste computador (sem Qt)."""

from __future__ import annotations

import asyncio
import hashlib
import math
import os
import shutil
import threading
import time
import wave
from array import array
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import partial
from io import BytesIO
from pathlib import Path
from typing import Any

from featherbox_kit.download import (
    ModelFile,
    Progress,
    fetch,
    format_bytes,
    is_complete,
    total_size,
)
from featherbox_kit.transcription import cuda, model, runner, system
from featherbox_kit.transcription.runner import Status

from .microphone import MicrophoneError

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

MAX_SECONDS = 300
_WAIT = 0.25  # segundos: o máximo que o botão de parar espera por um bloco de som

# Medido com sons curtos: uma tosse chega a 0,99, mas só por 0,13 s; "Sim." passa de 0,3 s.
_SPEECH = 0.8
_SPEECH_FRAMES = math.ceil(0.2 / FRAME_SECONDS)
_MARGIN = math.ceil(0.5 / FRAME_SECONDS)
_NEARBY = math.ceil(2.0 / FRAME_SECONDS)


class VoiceError(Exception):
    """A resposta falada não pôde ser usada. A mensagem pode ser mostrada ao usuário."""


class ModelMissing(VoiceError):
    """Falta baixar um modelo. Baixar é decisão do usuário."""


class VoiceCancelled(VoiceError):
    """Interrompido por quem pediu."""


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


# -- gravação ------------------------------------------------------------------
@dataclass(frozen=True)
class Recording:
    """Uma resposta, só na memória. Sem fala, o som é descartado e ``wav`` vem vazio."""

    wav: bytes = field(repr=False)  # fora do repr para nunca ir parar num log
    seconds: float  # duração do trecho útil
    has_speech: bool
    ended_by: str  # "usuário" | "silêncio" | "limite" | "erro"
    error: str = ""  # o que mostrar quando ended_by é "erro"
    muted: bool = False  # chegou som, mas só zeros: microfone mudo ou bloqueado


def record(
    source: Any,
    detector: Any,
    *,
    stop: threading.Event,
    max_seconds: float = MAX_SECONDS,
    silence: float = 4.0,
    on_level: Callable[[float], None] | None = None,
) -> Recording:
    """Grava uma resposta e fecha ``source`` em qualquer saída. Bloqueia: rode em outra thread.

    ``source`` é o ``Microphone``; ``detector``, o ``Detector``. ``stop`` encerra; ``on_level``
    recebe o volume de cada bloco, de 0 a 1, na thread da gravação. Erro no meio não joga fora o
    que já foi dito: volta em ``error``, com ``ended_by="erro"``.
    """
    tracker = SpeechTracker(silence)
    audio = bytearray()
    limit = int(min(max_seconds, MAX_SECONDS) * SAMPLE_RATE) * 2  # no máximo 9,6 MB
    heard = False
    ended_by, error = "usuário", ""
    try:
        try:
            detector.reset()
            analyzed = 0
            deadline = time.monotonic() + limit / (SAMPLE_RATE * 2) + 5  # se o som vier devagar
            while not stop.is_set():
                block = source.read(_WAIT)[: limit - len(audio)]
                audio += block
                level = _level(block)
                heard = heard or level > 0
                if on_level is not None and block:
                    on_level(level)
                full = len(audio) >= limit or time.monotonic() > deadline
                event = ""
                while len(audio) - analyzed >= FRAME_BYTES and event != "terminou":
                    frame = bytes(audio[analyzed : analyzed + FRAME_BYTES])
                    event = tracker.feed(detector.probability(frame))
                    analyzed += FRAME_BYTES
                if event == "terminou" or full:
                    ended_by = "silêncio" if event == "terminou" else "limite"
                    break
            if ended_by != "silêncio" and len(audio) > analyzed:
                tracker.feed(detector.probability(bytes(audio[analyzed:])))
        finally:
            source.close()
    except (MicrophoneError, VoiceError) as problem:
        ended_by, error = "erro", str(problem)
    except Exception as problem:  # o que já foi dito vale mais que o motivo exato
        ended_by = "erro"
        error = f"A gravação parou por um erro inesperado ({type(problem).__name__})."
    muted = bool(audio) and not heard
    if tracker.span is None:
        return Recording(b"", 0.0, False, ended_by, error, muted)
    start, end = tracker.span
    useful = bytes(audio[start * FRAME_BYTES : end * FRAME_BYTES])
    seconds = len(useful) / (SAMPLE_RATE * 2)
    return Recording(_to_wav(useful), seconds, True, ended_by, error)


def _level(block: bytes) -> float:
    samples = array("h", block[: len(block) // 2 * 2])
    return max(max(samples), -min(samples)) / 32768 if samples else 0.0


def _to_wav(samples: bytes) -> bytes:
    stream = BytesIO()
    with wave.open(stream, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(SAMPLE_RATE)
        file.writeframes(samples)
    return stream.getvalue()


# -- texto da resposta ---------------------------------------------------------
async def transcribe_answer(
    recording: Recording,
    models_dir: Path,
    *,
    language: str = "pt",
    status: Status | None = None,
    cancel: threading.Event | None = None,
    target: Callable[..., None] | None = None,
) -> str:
    """O texto da resposta, pelo Whisper deste computador. Vazio se não houve fala.

    O som vai pela memória ao processo da transcrição: nenhum arquivo é criado e a memória volta
    no fim. Levanta ``ModelMissing``, ``VoiceCancelled`` ou ``VoiceError``; a gravação continua com
    quem chamou, que pode tentar de novo. ``target`` troca o processo nos testes. O programa que
    chama precisa de ``if __name__ == "__main__":``.
    """
    if not recording.has_speech:
        return ""
    cancel = cancel or threading.Event()
    work = partial(target or _transcribe_in_memory, wav=recording.wav)
    try:
        return await asyncio.to_thread(_transcribe, work, models_dir, language, status, cancel)
    except asyncio.CancelledError:
        cancel.set()  # a thread não para sozinha: é isto que encerra o processo
        raise


def _transcribe(
    work: Callable[..., None],
    models_dir: Path,
    language: str,
    status: Status | None,
    cancel: threading.Event,
) -> str:
    shared = model.shared_dir(models_dir)
    found = model.locate(shared)
    if found is None:
        raise ModelMissing(
            "Para transformar a fala em texto neste computador é preciso baixar uma vez o modelo "
            f"Whisper large-v3 ({format_bytes(total_size(model.FILES))}, licença MIT)."
        )
    libraries = (cuda.folder(shared),)
    device = system.choose_device("auto", system.detect_gpu(), system.has_cuda_libraries(libraries))
    try:
        result = runner.transcribe(
            Path("resposta.wav"),  # só um nome: o som vai em ``work``
            found[0],
            ffmpeg="",
            device=device.device,
            compute_type=device.compute_type,
            language=language,
            cpu_fallback=True,
            cuda_dirs=libraries,
            status=status,
            cancel=cancel,
            target=work,
        )
    except runner.Cancelled:
        raise VoiceCancelled("Transcrição cancelada.") from None
    except runner.TranscriptionError as error:
        raise VoiceError(str(error)) from None
    return " ".join(text.strip() for _, _, text in result.segments if text.strip())


def _transcribe_in_memory(queue: Any, options: dict[str, Any], *, wav: bytes) -> None:
    """No processo separado: a transcrição do kit, com o som da memória no lugar do arquivo."""
    from featherbox_kit.transcription import audio, worker

    # O kit só lê arquivo. A troca vale apenas neste processo, que acaba com a transcrição.
    audio.decode = lambda ffmpeg, source: _samples(wav)
    worker.run(queue, options)


def _samples(wav: bytes) -> Any:
    import numpy as np

    with wave.open(BytesIO(wav)) as file:
        data = file.readframes(file.getnframes())
    return np.frombuffer(data, dtype="<i2") / np.float32(32768)
