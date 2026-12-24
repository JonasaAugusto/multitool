"""Regra de fala e modelo do detector, com probabilidades e modelo de mentira."""

import hashlib
import math
import os
import random
import struct
import threading
from pathlib import Path

import pytest

from featherbox_kit import inference
from featherbox_kit.download import ModelFile, Progress

from .. import voice
from ..voice import FRAME_BYTES, FRAME_SECONDS, SpeechTracker


def frames(seconds):
    return round(seconds / FRAME_SECONDS)


def feed(tracker, *parts):
    """Partes (probabilidade, segundos); devolve [(aviso, segundo em que saiu)]."""
    events = []
    clock = getattr(tracker, "clock", 0)
    for probability, seconds in parts:
        for _ in range(frames(seconds)):
            clock += 1
            if event := tracker.feed(probability):
                events.append((event, round(clock * FRAME_SECONDS, 1)))
    tracker.clock = clock
    return events


COUGH = (0.99, 0.13)
SPEECH = (0.9, 1.5)


@pytest.mark.parametrize("seconds", [0.03, 0.06, 0.13])  # espirro, riso e tosse, como medidos
def test_short_noises_are_not_speech(seconds):
    tracker = SpeechTracker()
    assert feed(tracker, *[(0.0, 1), (0.99, seconds)] * 20, (0.0, 10)) == []
    assert not tracker.has_speech and tracker.span is None


def test_keyboard_and_knocks_are_not_speech():
    tracker = SpeechTracker()
    assert feed(tracker, (0.3, 60)) == []
    assert tracker.span is None


def test_the_shortest_answer_measured_is_speech():
    tracker = SpeechTracker()
    assert feed(tracker, (0.0, 1), (0.9, 0.32), (0.0, 1)) == [("começou", 1.2)]
    assert tracker.has_speech


def test_ends_after_the_silence_and_says_it_once():
    tracker = SpeechTracker()
    events = feed(tracker, SPEECH, (0.0, 20))
    assert [event for event, _ in events] == ["começou", "terminou"]
    assert events[1][1] == pytest.approx(5.5, abs=0.1)


def test_cough_does_not_delay_the_end():
    clean = feed(SpeechTracker(), SPEECH, (0.0, 5))
    coughing = feed(SpeechTracker(), SPEECH, (0.0, 3), COUGH, (0.0, 2))
    assert coughing == clean


def test_pause_in_the_middle_of_a_sentence_does_not_end():
    tracker = SpeechTracker()
    events = feed(tracker, *[SPEECH, (0.0, 3)] * 5)
    assert [event for event, _ in events] == ["começou"]


def test_voice_coming_back_at_the_last_moment_is_not_cut():
    tracker = SpeechTracker()
    events = feed(tracker, SPEECH, (0.0, 3.9), SPEECH, (0.0, 1))
    assert [event for event, _ in events] == ["começou"]


def test_zero_silence_turns_the_automatic_end_off():
    assert [event for event, _ in feed(SpeechTracker(0), SPEECH, (0.0, 60))] == ["começou"]


def test_span_has_half_a_second_of_margin():
    tracker = SpeechTracker()
    feed(tracker, (0.0, 3), SPEECH, (0.0, 3))
    start, end = tracker.span
    assert start * FRAME_SECONDS == pytest.approx(2.5, abs=0.05)
    assert end * FRAME_SECONDS == pytest.approx(5.0, abs=0.05)


def test_span_does_not_go_past_the_audio():
    tracker = SpeechTracker()
    feed(tracker, SPEECH)
    assert tracker.span == (0, frames(1.5))


def test_short_words_near_the_speech_are_kept():
    tracker = SpeechTracker(0)
    feed(tracker, COUGH, (0.0, 10), (0.9, 0.1), (0.0, 1), SPEECH, (0.0, 1.5), (0.9, 0.1), (0.0, 30))
    start, end = tracker.span
    assert start * FRAME_SECONDS == pytest.approx(9.6, abs=0.1)  # a tosse de antes fica de fora
    assert end * FRAME_SECONDS == pytest.approx(14.8, abs=0.1)


def test_broken_probability_counts_as_silence():
    tracker = SpeechTracker()
    assert feed(tracker, (math.nan, 5)) == []
    assert [event for event, _ in feed(tracker, SPEECH, (math.nan, 5))] == ["começou", "terminou"]


# -- modelo --------------------------------------------------------------------
class FakeSession:
    """No lugar do onnxruntime: anota as entradas e soma 1 ao estado a cada quadro."""

    def __init__(self):
        self.inputs = []

    def run(self, names, inputs):
        import numpy as np

        assert names == ["output", "stateN"]
        self.inputs.append(inputs)
        return [np.array([[0.75]], dtype=np.float32), inputs["state"] + 1]


@pytest.fixture
def session(monkeypatch):
    fake = FakeSession()
    opened = []

    def open_session(path, *, threads):
        opened.append((path.name, threads))
        return fake

    monkeypatch.setattr(inference, "open_session", open_session)
    fake.opened = opened
    return fake


@pytest.fixture
def model(monkeypatch, tmp_path):
    """Um arquivo qualquer no lugar do modelo, com tamanho e hash esperados."""
    content = b"modelo de mentira"
    file = ModelFile(voice.MODEL.name, len(content), hashlib.sha256(content).hexdigest())
    monkeypatch.setattr(voice, "MODEL", file)
    path = tmp_path / voice.FOLDER / file.name
    path.parent.mkdir()
    path.write_bytes(content)
    return path


def test_frames_reach_the_model_with_context_and_state(session, model, tmp_path):
    detector = voice.load_detector(tmp_path)
    assert session.opened == [(voice.MODEL.name, 1)]
    first = struct.pack("<512h", *range(512))
    assert detector.probability(first) == 0.75
    detector.probability(struct.pack("<h", -32768))  # incompleto: o resto é zero
    one, two = session.inputs
    assert one["input"].shape == two["input"].shape == (1, 576)
    assert one["input"].dtype == two["input"].dtype == "float32"
    assert one["sr"].dtype == "int64" and one["sr"] == 16000
    assert not one["input"][0, :64].any() and not one["state"].any()
    assert (two["input"][0, :64] == one["input"][0, -64:]).all()
    assert two["input"][0, 64] == -1 and not two["input"][0, 65:].any()
    assert (two["state"] == 1).all()

    detector.reset()
    detector.probability(first)
    assert not session.inputs[2]["input"][0, :64].any() and not session.inputs[2]["state"].any()


def test_missing_or_altered_model_is_not_opened(session, model, tmp_path):
    model.write_bytes(b"modelo de mentirA")
    with pytest.raises(voice.VoiceError, match="Baixe-o de novo"):
        voice.load_detector(tmp_path)
    voice.remove_model(tmp_path)
    with pytest.raises(voice.ModelMissing, match="baixar uma vez"):
        voice.load_detector(tmp_path)
    assert session.opened == []


def test_model_that_does_not_open_gives_a_readable_error(model, tmp_path):
    with pytest.raises(voice.VoiceError, match="corrompido ou não é compatível"):
        voice.load_detector(tmp_path)


def test_download_replaces_only_a_damaged_model(model, tmp_path, monkeypatch):
    asked = []

    def fetch(folder, sources, progress, cancel):
        asked.append((sources[0][0], (folder / voice.MODEL.name).exists()))
        return folder

    monkeypatch.setattr(voice, "fetch", fetch)
    for content in (b"modelo de mentira", b"modelo de mentirA"):
        model.write_bytes(content)
        assert voice.download_model(tmp_path, Progress(), threading.Event()) == model
    assert asked == [(voice.MODEL_URL, True), (voice.MODEL_URL, False)]


def test_models_folder_prefers_what_the_app_downloaded(model, tmp_path):
    env = {"LOCALAPPDATA": str(tmp_path)}
    own = tmp_path / "interview_simulator" / "modelos"
    assert voice.default_models_dir(env) == own and not own.exists()
    app = tmp_path / "Featherbox" / "models" / "interview_simulator"
    app.mkdir(parents=True)
    model.parent.rename(app / voice.FOLDER)
    assert voice.default_models_dir(env) == app


@pytest.mark.skipif(
    not os.environ.get("FEATHERBOX_TESTE_VAD"),
    reason="aponte FEATHERBOX_TESTE_VAD para o silero_vad_16k_op15.onnx já baixado",
)
def test_real_model_ignores_silence_noise_and_knocks():
    detector = voice.Detector(Path(os.environ["FEATHERBOX_TESTE_VAD"]))
    noise = random.Random(7)
    sounds = {
        "silêncio": [0] * 48000,
        "chiado": [noise.randint(-2000, 2000) for _ in range(48000)],
        "batidas": [
            int(noise.randint(-20000, 20000) * math.exp(-(i % 8000) / 200)) for i in range(48000)
        ],
    }
    for name, samples in sounds.items():
        detector.reset()
        tracker = SpeechTracker()
        audio = struct.pack(f"<{len(samples)}h", *samples)
        for start in range(0, len(audio), FRAME_BYTES):
            tracker.feed(detector.probability(audio[start : start + FRAME_BYTES]))
        assert not tracker.has_speech, name
