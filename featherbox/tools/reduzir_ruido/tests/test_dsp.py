"""Reconstrução, sincronia e leitura por blocos, com um passo falso no lugar do modelo."""

from __future__ import annotations

import tracemalloc
from collections import deque

import numpy as np
import pytest

from .. import dsp


def delayed(gain=1.0):
    """Devolve o quadro de 4 quadros atrás, que é o atraso do modelo."""
    past = deque([np.zeros((1, 1, dsp.BINS, 2), np.float32)] * (dsp.DELAY // dsp.HOP))

    def step(spec, state):
        past.append(spec * gain)  # a multiplicação já copia
        return past.popleft(), state + 1

    return step


def enhance(signal, step=None, progress=None):
    position, sizes, pieces = 0, [], []

    def read(count):
        nonlocal position
        sizes.append(count)
        position += count
        return signal[position - count : position]

    report = (progress if progress is not None else []).append
    dsp.enhance(read, pieces.append, len(signal), step or delayed(), np.zeros(1), report)
    assert max(sizes, default=0) <= dsp.RATE
    return np.concatenate([np.empty(0, np.float32), *pieces])


def test_window_reconstructs_without_scale():
    window = dsp.window()
    np.testing.assert_allclose(window[: dsp.HOP] ** 2 + window[dsp.HOP :] ** 2, 1, atol=1e-6)


def test_output_equals_input_from_start_to_end():
    signal = np.random.default_rng(1).uniform(-0.9, 0.9, 150_123).astype(np.float32)
    progress = []
    result = enhance(signal, progress=progress)
    assert result.shape == signal.shape
    assert np.abs(result - signal).max() < 1e-4
    assert progress == sorted(progress) and progress[-1] == 1


@pytest.mark.parametrize("position", [0, 50_000, 95_999])
def test_pulse_stays_in_place(position):
    signal = np.zeros(96_000, np.float32)
    signal[position] = 0.8
    result = enhance(signal)
    assert np.abs(result).argmax() == position
    assert result[position] == pytest.approx(0.8, abs=1e-4)


@pytest.mark.parametrize(
    "size", [0, 1, 479, 480, 961, 45_599, 45_600, 45_601, 48_000, 48_001, 96_000]
)
def test_same_number_of_samples(size):
    signal = np.full(size, 0.5, np.float32)
    result = enhance(signal)
    assert result.shape == (size,)
    np.testing.assert_allclose(result, signal, atol=1e-4)


def test_invalid_samples_become_silence():
    signal = np.zeros(5_000, np.float32)
    signal[[100, 200, 300]] = np.nan, np.inf, -np.inf
    assert np.abs(enhance(signal)).max() < 1e-6


def test_output_is_limited():
    signal = np.full(5_000, 0.9, np.float32)
    signal[1_000] = 1e30
    result = enhance(signal, delayed(gain=-3))
    assert result.min() == -1 and result.max() <= 1


def test_model_with_invalid_output_is_an_error():
    with pytest.raises(ValueError, match="valores inválidos"):
        enhance(np.zeros(5_000, np.float32), delayed(gain=np.nan))


def test_short_read_is_an_error():
    with pytest.raises(ValueError, match="incompleta"):
        dsp.enhance(lambda n: np.zeros(n - 1), print, 5_000, delayed(), np.zeros(1), print)


def test_memory_does_not_grow_with_duration():
    def peak(seconds):
        written = 0

        def write(piece):
            nonlocal written
            written += piece.size

        def skip(spec, state):  # só a conta de memória interessa aqui
            return spec, state

        tracemalloc.start()
        try:
            total = seconds * dsp.RATE
            dsp.enhance(
                lambda n: np.zeros(n, np.float32), write, total, skip, np.zeros(1), lambda _: None
            )
            assert written == total
            return tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()

    short, long = peak(5), peak(600)
    assert long < short + 200_000  # 10 minutos ocupariam 115 MB


def test_frames_follow_the_reference():
    """O modelo espera quadros centrados, em ordem e sem escala; o passo falso não perceberia."""
    signal = np.random.default_rng(3).uniform(-0.9, 0.9, 5_000).astype(np.float32)
    frames = []

    def step(spec, state):
        frames.append(spec[0, 0].copy())
        return spec, state

    enhance(signal, step)
    padded = np.concatenate([np.zeros(480), signal, np.zeros(960)])
    n = np.arange(960)
    window = np.sin(np.pi / 2 * np.sin(np.pi * (n + 0.5) / 960) ** 2)
    for index in range(11):
        piece = padded[index * 480 : index * 480 + 960] * window
        for frequency in (0, 1, 37, 480):
            expected = np.sum(piece * np.exp(-2j * np.pi * frequency * n / 960))
            assert complex(*frames[index][frequency]) == pytest.approx(expected, abs=1e-3)
