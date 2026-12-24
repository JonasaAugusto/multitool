"""Regra de fala e modelo do detector, com probabilidades e modelo de mentira."""

import math

import pytest

from ..voice import FRAME_SECONDS, SpeechTracker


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
