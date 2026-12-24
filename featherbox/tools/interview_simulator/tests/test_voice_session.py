"""Abrir e desligar o microfone, com um de mentira. Nenhum teste abre o real."""

import threading

import pytest

from .. import microphone
from ..microphone import Device, MicrophoneError
from ..voice_session import VoiceSession
from .test_record import NOISE, VOICE, Detector, Source, sound


@pytest.fixture
def opened(monkeypatch):
    """Os microfones abertos. ``on_open`` roda durante a abertura; ``audio`` é o som."""

    class Opened(list):
        audio = sound((VOICE, 1), (NOISE, 10))
        on_open = staticmethod(lambda: None)
        close_error = None

    state = Opened()

    class Fake(Source):
        def __init__(self, device):
            state.on_open()
            super().__init__(state.audio, then=lambda: None)
            self.device = device
            state.append(self)

        def close(self):
            super().close()
            if state.close_error:
                raise state.close_error

    monkeypatch.setattr(microphone, "Microphone", Fake)
    return state


def test_records_from_the_chosen_device_and_turns_it_off(opened):
    session = VoiceSession(Device(3, "Fone"), silence=2)
    levels = []
    recording = session.run(Detector(), levels.append)
    assert recording.has_speech and recording.ended_by == "silêncio"
    assert opened[0].device == Device(3, "Fone") and opened[0].closed
    assert max(levels) > 0.2 and session.wait_off(0) and not session.still_on


def test_stopped_before_starting_never_opens(opened):
    session = VoiceSession()
    session.stop.set()
    assert session.wait_off(0)
    assert session.run(Detector(), print) is None and opened == []


def test_stopped_while_the_device_opens_also_turns_it_off(opened):
    session = VoiceSession()
    opened.on_open = session.stop.set
    assert not session.run(Detector(), print).has_speech
    assert opened[0].closed and opened[0].position == 0


def test_wait_off_waits_for_the_device(opened):
    session, opening, release = VoiceSession(), threading.Event(), threading.Event()

    def slow():
        opening.set()
        release.wait(5)

    opened.on_open = slow
    thread = threading.Thread(target=session.run, args=(Detector(), print))
    thread.start()
    assert opening.wait(5)
    session.stop.set()
    assert not session.wait_off(0.01)
    release.set()
    assert session.wait_off(5) and opened[0].closed
    thread.join(5)


def test_refused_device_is_an_error_and_is_not_on(opened):
    def refuse():
        raise MicrophoneError("em uso")

    opened.on_open = refuse
    session = VoiceSession()
    with pytest.raises(MicrophoneError, match="em uso"):
        session.run(Detector(), print)
    assert session.wait_off(0)


def test_unconfirmed_close_is_told_and_keeps_the_answer(opened):
    opened.close_error = MicrophoneError("não confirmou")
    session = VoiceSession(silence=2)
    recording = session.run(Detector(), print)
    assert recording.has_speech and recording.error == "não confirmou"
    assert session.still_on and not session.wait_off(0)


def test_failed_opening_that_leaves_the_device_stuck_is_told(opened, monkeypatch):
    stuck = []
    monkeypatch.setattr(microphone, "_STUCK", stuck)

    def fail():
        stuck.append("memória")
        raise MicrophoneError("não confirmou")

    opened.on_open = fail
    session = VoiceSession()
    with pytest.raises(MicrophoneError):
        session.run(Detector(), print)
    assert session.still_on
