"""Gravar e transcrever uma resposta, com som, detector e transcrição de mentira."""

import asyncio
import builtins
import io
import queue
import threading
import time
import tracemalloc
import wave
from array import array

import pytest

from featherbox_kit.transcription import audio, model, system, worker

from .. import voice
from ..microphone import MicrophoneError
from ..voice import FRAME_BYTES, FRAME_SECONDS, record

VOICE, NOISE, QUIET = 9000, 300, 0


def sound(*parts):
    """Partes (volume, segundos), em 16 bits."""
    return b"".join(array("h", [volume]).tobytes() * round(s * 16000) for volume, s in parts)


class Source:
    """Microfone de mentira: entrega ``audio`` em blocos; no fim, para, falha ou chama ``then``."""

    def __init__(self, audio, *, then, size=2048):
        self.audio, self.then, self.size = audio, then, size
        self.position = self.closed = 0

    def read(self, timeout):
        assert not self.closed and timeout <= 1
        block = self.audio[self.position : self.position + self.size]
        self.position += len(block)
        if not block:
            if isinstance(self.then, BaseException):
                raise self.then
            self.then()
        return block

    def close(self):
        self.closed += 1


class Detector:
    """Diz que é voz quando o quadro começa alto."""

    def __init__(self):
        self.resets = 0
        self.sizes = set()

    def reset(self):
        self.resets += 1

    def probability(self, frame):
        self.sizes.add(len(frame))
        return 0.95 if abs(array("h", frame[:2])[0]) >= VOICE else 0.02


def take(*parts, then=None, detector=None, **options):
    stop = threading.Event()
    source = Source(sound(*parts), then=then or stop.set)
    recording = record(source, detector or Detector(), stop=stop, **options)
    assert source.closed == 1
    return recording


def samples_of(recording):
    with wave.open(io.BytesIO(recording.wav)) as file:
        assert (file.getnchannels(), file.getsampwidth(), file.getframerate()) == (1, 2, 16000)
        return array("h", file.readframes(file.getnframes()))


def test_keeps_only_the_useful_part():
    recording = take((NOISE, 5), (VOICE, 2), (NOISE, 10))
    assert recording.has_speech and recording.ended_by == "silêncio" and not recording.error
    assert recording.seconds == pytest.approx(3.0, abs=0.1)
    samples = samples_of(recording)
    assert len(samples) / 16000 == recording.seconds
    assert samples.count(VOICE) == 2 * 16000  # nenhuma amostra da fala se perdeu


def test_only_noise_is_thrown_away():
    recording = take((NOISE, 3), (VOICE, 0.12), (NOISE, 3))  # o do meio é uma tosse
    assert not recording.has_speech and recording.wav == b"" and recording.seconds == 0
    assert recording.ended_by == "usuário" and not recording.muted


def test_muted_microphone_is_told_apart_from_a_quiet_room():
    assert take((QUIET, 3)).muted
    assert not take((1, 3)).muted
    assert not take().muted


def test_stop_keeps_what_was_said():
    recording = take((VOICE, 1.51))
    assert recording.ended_by == "usuário" and recording.has_speech
    assert recording.seconds == pytest.approx(1.51, abs=0.001)  # sem os zeros do quadro final


def test_stop_before_the_first_block_records_nothing():
    stop = threading.Event()
    stop.set()
    source = Source(sound((VOICE, 5)), then=stop.set)
    assert not record(source, Detector(), stop=stop).has_speech
    assert source.position == 0 and source.closed == 1


def test_limit_ends_a_long_answer():
    recording = take((VOICE, 20), max_seconds=10)
    assert recording.ended_by == "limite" and recording.seconds == 10


def test_the_limit_can_not_pass_five_minutes():
    recording = take((VOICE, 301), max_seconds=9999)
    assert recording.ended_by == "limite" and recording.seconds == 300


def test_a_source_that_never_delivers_sound_also_ends(monkeypatch):
    clock = iter(range(0, 10_000, 60))
    monkeypatch.setattr(voice.time, "monotonic", lambda: next(clock))
    assert take(then=lambda: None).ended_by == "limite"


def test_memory_does_not_grow_beyond_the_audio():
    audio = sound((VOICE, 280), (NOISE, 1))
    stop = threading.Event()
    source = Source(audio, then=stop.set)
    detector = Detector()
    tracemalloc.start()
    try:
        recording = record(source, detector, stop=stop)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert recording.seconds > 279
    assert peak < 5 * len(audio)  # som, trecho útil e WAV


@pytest.mark.parametrize(
    ("problem", "message"),
    [
        (MicrophoneError("O microfone parou de enviar som."), "O microfone parou de enviar som."),
        (OSError("C:/segredo"), "A gravação parou por um erro inesperado (OSError)."),
    ],
)
def test_error_in_the_middle_keeps_what_was_said(problem, message):
    recording = take((VOICE, 2), then=problem)
    assert recording.ended_by == "erro" and recording.error == message
    assert recording.has_speech and recording.seconds == pytest.approx(2, abs=0.05)


def test_error_in_the_detector_or_in_the_level_closes_too():
    class Broken(Detector):
        def reset(self):
            raise voice.VoiceError("O detector falhou.")

    assert take((VOICE, 1), detector=Broken()).error == "O detector falhou."

    def level(value):
        raise RuntimeError("a tela fechou")

    assert take((VOICE, 1), on_level=level).ended_by == "erro"


def test_interruption_closes_and_goes_through():
    source = Source(b"", then=KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        record(source, Detector(), stop=threading.Event())
    assert source.closed == 1


def test_failure_to_close_does_not_lose_the_answer():
    stop = threading.Event()
    source = Source(sound((VOICE, 2)), then=stop.set)

    def close():
        raise MicrophoneError("O Windows não confirmou.")

    source.close = close
    recording = record(source, Detector(), stop=stop)
    assert recording.ended_by == "erro" and recording.error == "O Windows não confirmou."
    assert recording.has_speech


def test_two_recordings_do_not_mix():
    detector = Detector()
    first = take((VOICE, 2), detector=detector)
    second = take((-VOICE, 1), detector=detector)
    assert detector.resets == 2
    assert set(samples_of(first)) == {VOICE} and set(samples_of(second)) == {-VOICE}


def test_level_goes_from_zero_to_one():
    levels = []
    take((QUIET, 0.064), (-32768, 0.064), (16384, 0.064), on_level=levels.append)
    assert levels == [0, 1, 0.5]


def test_blocks_of_any_size_become_whole_frames():
    detector = Detector()
    stop = threading.Event()
    source = Source(sound((VOICE, 1)), then=stop.set, size=700)
    assert record(source, detector, stop=stop).seconds == 1
    assert detector.sizes == {FRAME_BYTES, 32000 % FRAME_BYTES}
    assert FRAME_SECONDS == 0.032


def test_the_audio_does_not_show_in_logs():
    assert "wav" not in repr(take((VOICE, 1)))


def test_nothing_is_written_to_disk(monkeypatch):
    def forbidden(*arguments, **options):
        raise AssertionError("a gravação não pode abrir arquivo")

    monkeypatch.setattr(builtins, "open", forbidden)
    monkeypatch.setattr(io, "open", forbidden)
    recording = take((VOICE, 1))
    assert recording.has_speech and not recording.error


# -- transcrição, num processo separado de verdade, com um motor de mentira ----
def answers(queue, options, *, wav):
    with wave.open(io.BytesIO(wav)) as file:
        seconds = file.getnframes() / file.getframerate()
    text = f" {options['language']} {seconds:.0f} s "
    segments = [(0.0, 1.0, text), (1.0, 2.0, " "), (2.0, 3.0, " fim.")]
    result = {"segments": segments, "language": "pt", "duration": seconds, "device": "cpu"}
    queue.put(("done", result))


def fails(queue, options, *, wav):
    queue.put(("error", "Memória insuficiente no computador."))


def sleeps(queue, options, *, wav):
    queue.put(("stage", "Transcrevendo…"))
    time.sleep(60)


@pytest.fixture
def models(monkeypatch, tmp_path):
    """Pasta de modelos com um Whisper de mentira; sem GPU e sem olhar as pastas do usuário."""
    monkeypatch.setattr(model, "shared_dir", lambda folder: folder)
    monkeypatch.setattr(
        model, "locate", lambda folder: (folder, "app") if folder.is_dir() else None
    )
    monkeypatch.setattr(system, "detect_gpu", lambda: None)
    folder = tmp_path / "modelos"
    folder.mkdir()
    return folder


@pytest.fixture
def answer():
    return take((NOISE, 1), (VOICE, 2), (NOISE, 1))


def files_in(folder):
    return sorted(path.name for path in folder.rglob("*"))


def test_answer_becomes_text_without_leaving_a_file(models, answer, tmp_path):
    text = asyncio.run(voice.transcribe_answer(answer, models, target=answers))
    assert text == "pt 3 s fim."
    assert files_in(tmp_path) == ["modelos"]


def test_without_speech_nothing_is_transcribed(tmp_path):
    silent = take((NOISE, 2))
    # Sem modelo na pasta: se tentasse transcrever, daria ModelMissing.
    assert asyncio.run(voice.transcribe_answer(silent, tmp_path / "nada")) == ""


def test_missing_whisper_is_explained(models, answer, tmp_path):
    with pytest.raises(voice.ModelMissing, match="baixar uma vez o modelo Whisper"):
        asyncio.run(voice.transcribe_answer(answer, tmp_path / "nada", target=answers))


def test_failure_is_explained_and_can_be_repeated(models, answer, tmp_path):
    with pytest.raises(voice.VoiceError, match="Memória insuficiente"):
        asyncio.run(voice.transcribe_answer(answer, models, target=fails))
    assert files_in(tmp_path) == ["modelos"]
    assert asyncio.run(voice.transcribe_answer(answer, models, target=answers))


def when_started(status, action):
    def wait():
        limit = time.monotonic() + 30
        while not status.stage and time.monotonic() < limit:
            time.sleep(0.02)
        action()

    threading.Thread(target=wait, daemon=True).start()


def test_cancelling_by_the_event(models, answer, tmp_path):
    status, cancel = voice.Status(), threading.Event()
    when_started(status, cancel.set)
    started = time.monotonic()
    with pytest.raises(voice.VoiceCancelled):
        asyncio.run(
            voice.transcribe_answer(answer, models, status=status, cancel=cancel, target=sleeps)
        )
    assert time.monotonic() - started < 40
    assert files_in(tmp_path) == ["modelos"]


def test_cancelling_the_task_ends_the_process(models, answer):
    async def main():
        status = voice.Status()
        task = asyncio.create_task(
            voice.transcribe_answer(answer, models, status=status, target=sleeps)
        )
        loop = asyncio.get_running_loop()
        when_started(status, lambda: loop.call_soon_threadsafe(task.cancel))
        with pytest.raises(asyncio.CancelledError):
            await task

    started = time.monotonic()
    asyncio.run(main())  # só volta quando a thread, e com ela o processo, termina
    assert time.monotonic() - started < 40


def test_the_kit_engine_receives_the_sound_from_memory(monkeypatch, answer):
    received = []

    def run(messages, options):
        received.append(audio.decode(options["ffmpeg"], options["source"]))

    monkeypatch.setattr(audio, "decode", audio.decode)  # desfaz a troca no fim do teste
    monkeypatch.setattr(worker, "run", run)
    options = {"ffmpeg": "", "source": "não existe"}
    voice._transcribe_in_memory(queue.Queue(), options, wav=answer.wav)
    (samples,) = received
    assert samples.dtype == "float32" and len(samples) == answer.seconds * 16000
    assert samples.max() == pytest.approx(VOICE / 32768)


def test_the_kit_worker_still_reads_the_sound_through_decode(monkeypatch):
    """Se o kit mudar a leitura do áudio, a troca acima deixa de valer: este teste avisa."""

    def decode(ffmpeg, source):
        raise RuntimeError("passou por aqui")

    monkeypatch.setattr(audio, "decode", decode)
    monkeypatch.setattr(worker.signal, "signal", lambda *_: None)
    messages = queue.Queue()
    worker.run(messages, {"ffmpeg": "", "source": "x"})
    assert messages.get()[0] == "stage" and messages.get() == ("error", "passou por aqui")


def test_the_real_process_starts_and_explains_a_broken_model(models, answer, tmp_path):
    """Sem trocar o processo: a pasta vazia faz o motor recusar, depois de receber o som."""
    status = voice.Status()
    with pytest.raises(voice.VoiceError) as caught:
        asyncio.run(voice.transcribe_answer(answer, models, status=status))
    assert "não existe mais" not in str(caught.value)  # o kit não procurou o arquivo
    assert status.stage.startswith("Carregando") or "No module" in str(caught.value)
    assert files_in(tmp_path) == ["modelos"]
