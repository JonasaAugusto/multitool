"""Transcrição da gravação com modelo de mentira: sem rede, sem GPU e sem as pastas do usuário."""

import json
import multiprocessing
import os
import subprocess
import threading
import time
from pathlib import Path

import pytest

from featherbox_kit import media
from featherbox_kit.download import ModelFile
from featherbox_kit.programs import find_program
from featherbox_kit.transcription import audio as decoder

from .. import audio

FFMPEG = find_program("ffmpeg")
FIND_TOOLS = media.find_tools
needs_ffmpeg = pytest.mark.skipif(
    not (FFMPEG and find_program("ffprobe")), reason="ffmpeg não instalado"
)
FILES = (ModelFile("config.json", 2, "0" * 64), ModelFile("model.bin", 3, "0" * 64))
SEGMENTS = [(0.0, 4.5, "Bom dia."), (4.5, 9.25, "Vamos começar."), (12.0, 20.0, "Primeiro item.")]


def answer(queue, options, segments, duration=60.0):
    for segment in segments:
        queue.put(("segment", segment))
    language = options["language"]
    value = {"segments": segments, "language": language, "duration": duration, "device": "cpu"}
    queue.put(("done", value))


def talking(queue, options):
    assert options["language"] == "pt"
    answer(queue, options, SEGMENTS)


def _forty(queue):
    queue.put(("stage", "Transcrevendo…"))
    for number in range(40):
        queue.put(("segment", (number * 10.0, number * 10.0 + 9, f"Fala {number}.")))


def fails_after_forty(queue, options):
    _forty(queue)
    queue.put(("error", "Memória insuficiente no computador."))


def dies_after_forty(queue, options):
    _forty(queue)
    queue.close()
    queue.join_thread()
    os._exit(9)


def sleeps_after_forty(queue, options):
    _forty(queue)
    time.sleep(60)


def gpu_fails_then_cpu(queue, options):
    _forty(queue)
    queue.put(("restart", "A GPU falhou; continuando na CPU (bem mais lento)…"))
    queue.put(("segment", (0.0, 9.0, "Fala 0.")))
    queue.put(("error", "Memória insuficiente no computador."))


def long_pause(queue, options):
    """Fala até 0:10 e de 3:00 a 3:10, numa gravação de 5 minutos."""
    answer(queue, options, [(0.0, 10.0, "Um."), (180.0, 190.0, "Dois.")], 300.0)


def short_pause(queue, options):
    answer(queue, options, [(50.0, 60.0, "Um."), (120.0, 130.0, "Dois.")], 190.0)


def repeats(queue, options):
    times = int(options["language"])
    words = ["Obrigado.", "obrigado", "Obrigado!"]
    segments = [(i * 5.0, i * 5.0 + 5, words[i % 3]) for i in range(times)]
    answer(queue, options, [*segments, (times * 5.0, times * 5.0 + 5, "Outra.")], 60.0)


def many_pauses(queue, options):
    answer(queue, options, [(i * 100.0, i * 100.0 + 1, f"Fala {i}.") for i in range(100)], 9901.0)


def silent(queue, options):
    answer(queue, options, [])


def explains(queue, options):
    queue.put(("error", json.dumps(options)))


def reads_file(queue, options):
    """Lê a gravação como o processo de verdade; só o modelo é de mentira."""
    try:
        samples = decoder.decode(options["ffmpeg"], Path(options["source"]))
    except decoder.AudioError as error:
        queue.put(("error", str(error)))
        return
    seconds = len(samples) / decoder.SAMPLE_RATE
    answer(queue, options, [(0.0, seconds, "Som lido.")], seconds)


def sleeps(queue, options):
    queue.put(("stage", "Transcrevendo…"))
    time.sleep(60)


def put_model(models: Path) -> Path:
    folder = models / audio.model.FOLDER
    folder.mkdir(parents=True)
    for file in FILES:
        (folder / file.name).write_bytes(b"x" * file.size)
    return folder


@pytest.fixture
def models(tmp_path, monkeypatch):
    """Pasta da ferramenta no app; o modelo está na pasta comum, a da transcrição."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "dados"))
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "cache"))
    monkeypatch.setattr(audio.model, "FILES", FILES)
    monkeypatch.setattr(audio.system, "detect_gpu", lambda: None)
    base = tmp_path / "dados" / "Featherbox" / "models"
    put_model(base / "transcricao")
    return base / "ata_reuniao"


@pytest.fixture
def source(tmp_path):
    file = tmp_path / "reunião de teste.m4a"
    file.write_bytes(b"x")
    return file


def info(path, duration=60.0, kinds=("audio",)):
    streams = tuple(
        media.Stream(i, kind, "aac", 0.0, 0, 0, 0, "", False, False, 1, 16000, "")
        for i, kind in enumerate(kinds)
    )
    return media.Info(path, "mp4", 0.0, duration, 1, streams)


@pytest.fixture
def recording(monkeypatch, source):
    """Gravação que o ffprobe entenderia; ``recording(...)`` muda duração e faixas."""

    def describe(**changes):
        monkeypatch.setattr(media, "probe", lambda tools, path, cancel=None: info(path, **changes))
        return source

    monkeypatch.setattr(media, "find_tools", lambda: media.Tools("ffmpeg", "ffprobe"))
    describe()
    return describe


def make(path, *arguments):
    subprocess.run([FFMPEG, "-v", "error", "-y", *arguments, str(path)], check=True, timeout=60)
    return path


def tone(seconds):
    return ["-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=16000:duration={seconds}"]


def test_segments_become_timed_lines(models, recording, source):
    status = audio.Status()
    result = audio.transcribe(source, models, status=status, target=talking)
    lines = result.transcript.lines
    assert [(line.start, line.end, line.text) for line in lines] == SEGMENTS
    assert not any(line.speaker for line in lines)
    assert result.transcript.source == source.name and result.transcript.kind == "audio"
    assert result.complete and result.duration == result.covered == 60.0
    assert not result.transcript.warnings and status.segments == SEGMENTS
    assert source.read_bytes() == b"x"


def test_engine_gets_the_shared_model_and_the_options(models, recording, source):
    with pytest.raises(audio.AudioError) as error:
        audio.transcribe(source, models, language="en", target=explains)
    options = json.loads(str(error.value))
    shared = models.parent / "transcricao"
    assert options["model"] == str(shared / "large-v3")
    assert options["cuda_dirs"] == [str(shared / "cuda")]
    assert options["source"] == str(source) and options["language"] == "en"
    assert options["device"] == "cpu" and options["task"] == "transcribe"


def test_each_missing_piece_says_what_to_do(models, recording, source, tmp_path, monkeypatch):
    def message():
        with pytest.raises(audio.AudioError) as error:
            audio.transcribe(source, models, target=talking)
        return str(error.value)

    recording(kinds=("video",))
    no_sound = message()
    recording()
    monkeypatch.setattr(audio.model, "FILES", (ModelFile("outro.bin", 3, "0" * 64),))
    no_model = message()
    with pytest.raises(audio.ModelMissing):
        audio.transcribe(source, models, target=talking)
    monkeypatch.setattr(media, "find_tools", FIND_TOOLS)
    monkeypatch.setattr(media, "find_program", lambda name: None)
    no_ffmpeg = message()
    assert "faixa de áudio" in no_sound and "Escolha" in no_sound
    assert "baixar" in no_model and "MIT" in no_model and "3 B" in no_model
    assert media.INSTALL_FFMPEG in no_ffmpeg


def test_long_recording_is_refused_before_the_model(models, recording, monkeypatch):
    monkeypatch.setattr(audio, "_engine", lambda _: pytest.fail("não deveria chegar ao modelo"))
    with pytest.raises(audio.AudioError, match="limite de 4 horas. Divida"):
        audio.transcribe(recording(duration=5 * 3600), models, target=talking)


def test_three_hours_are_accepted(models, recording):
    result = audio.transcribe(recording(duration=3 * 3600), models, target=fails_after_forty)
    assert len(result.transcript.lines) == 40


def test_recording_without_speech(models, recording, source):
    with pytest.raises(audio.AudioError, match="Nenhuma fala"):
        audio.transcribe(source, models, target=silent)


def test_cancel_before_the_first_line_ends_the_process(models, recording, source):
    cancel, status = threading.Event(), audio.Status()

    def stop():
        while status.stage != "Transcrevendo…":
            time.sleep(0.05)
        assert multiprocessing.active_children()
        cancel.set()

    waiter = threading.Thread(target=stop, daemon=True)
    waiter.start()
    started = time.monotonic()
    with pytest.raises(audio.AudioCancelled):
        audio.transcribe(source, models, status=status, cancel=cancel, target=sleeps)
    waiter.join(5)
    assert not multiprocessing.active_children() and time.monotonic() - started < 40


@pytest.mark.parametrize(
    ("target", "reason"),
    [
        (fails_after_forty, "Memória insuficiente"),
        (dies_after_forty, "encerrou sem resposta"),
        (gpu_fails_then_cpu, "Memória insuficiente"),
    ],
)
def test_failure_in_the_middle_keeps_what_was_done(models, recording, target, reason):
    result = audio.transcribe(recording(duration=3600.0), models, target=target)
    assert not result.complete and len(result.transcript.lines) == 40
    assert result.covered == 399.0 and result.duration == 3600.0
    warning = result.transcript.warnings[0]
    assert "00:06:39 de 01:00:00" in warning and reason in warning


def test_long_pause_is_reported_with_its_times(models, recording, source):
    (warning,) = audio.transcribe(source, models, target=long_pause).transcript.warnings
    assert "00:00:10 a 00:03:00, 00:03:10 a 00:05:00" in warning and "60 segundos" in warning


def test_pause_of_exactly_a_minute_is_normal(models, recording, source):
    assert not audio.transcribe(source, models, target=short_pause).transcript.warnings


def test_many_pauses_make_one_short_warning(models, recording, source):
    (warning,) = audio.transcribe(source, models, target=many_pauses).transcript.warnings
    assert warning.count(" a 0") == audio.MAX_LISTED and "e mais 89" in warning


@pytest.mark.parametrize("times", [4, 5])
def test_repeated_phrase_is_reported_and_kept(models, recording, source, times):
    transcript = audio.transcribe(source, models, language=str(times), target=repeats).transcript
    assert len(transcript.lines) == times + 1
    assert len(transcript.warnings) == (times >= 5)
    if times == 5:
        assert "00:00:00 a 00:00:25" in transcript.warnings[0]


def test_file_shorter_than_it_says_is_reported(models, recording):
    result = audio.transcribe(recording(duration=600.0), models, target=talking)
    assert "00:10:00" in result.transcript.warnings[0]
    assert "00:01:00" in result.transcript.warnings[0] and result.duration == 60.0


def test_cancel_in_the_middle_keeps_what_was_done(models, recording):
    cancel, status = threading.Event(), audio.Status()

    def stop():
        while len(status.segments) < 40:
            time.sleep(0.05)
        cancel.set()

    threading.Thread(target=stop, daemon=True).start()
    result = audio.transcribe(
        recording(), models, status=status, cancel=cancel, target=sleeps_after_forty
    )
    assert not result.complete and len(result.transcript.lines) == 40
    assert result.covered == 399.0 and "cancelada" in result.transcript.warnings[0]
    assert not multiprocessing.active_children()


@needs_ffmpeg
@pytest.mark.parametrize("name", ["voz.wav", "voz.mp3", "vídeo.mkv"])
def test_reads_real_audio_and_video_without_touching_it(models, tmp_path, name):
    picture = ["-f", "lavfi", "-i", "color=size=64x64:rate=5:duration=2"]
    file = make(tmp_path / name, *(picture if name.endswith("mkv") else []), *tone(2))
    before = file.read_bytes()
    result = audio.transcribe(file, models, target=reads_file)
    assert result.complete and result.duration == pytest.approx(2, abs=0.2)
    assert file.read_bytes() == before
    assert not [p for p in tmp_path.iterdir() if p.is_file() and p != file]


@needs_ffmpeg
def test_unknown_duration_goes_on_with_a_warning(models, tmp_path):
    """Como a gravação feita no navegador: sem duração no cabeçalho."""
    file = make(tmp_path / "navegador.webm", *tone(3), "-c:a", "libopus", "-live", "1")
    with pytest.raises(media.MediaError, match="duração"):
        media.probe(media.find_tools(), file)
    result = audio.transcribe(file, models, target=reads_file)
    assert result.complete and result.duration == pytest.approx(3, abs=0.2)
    assert "não informa a duração" in result.transcript.warnings[0]


@needs_ffmpeg
def test_unknown_duration_still_has_the_limit(models, tmp_path, monkeypatch):
    file = make(tmp_path / "navegador.webm", *tone(30), "-c:a", "libopus", "-live", "1")
    monkeypatch.setattr(audio, "MAX_SECONDS", 10)
    with pytest.raises(audio.AudioError, match="limite"):
        audio.transcribe(file, models, target=reads_file)


@needs_ffmpeg
def test_hostile_or_broken_files_are_refused(models, tmp_path):
    secret = make(tmp_path / "outro.wav", *tone(1))
    playlist = tmp_path / "lista.mp3"
    playlist.write_text(f"ffconcat version 1.0\nfile '{secret.name}'\n", "utf-8")
    broken = tmp_path / "quebrado.mp3"
    broken.write_bytes("isto não é áudio".encode())
    empty = tmp_path / "vazio.mp3"
    empty.touch()
    for file, reason in (
        (playlist, "corrompido"),
        (broken, "corrompido"),
        (empty, "vazio"),
        (tmp_path / "sumiu.mp3", "não foi encontrado"),
    ):
        with pytest.raises(audio.AudioError, match=reason):
            audio.transcribe(file, models, target=reads_file)
