"""Espectro conferido contra a definição e pela ida e volta, com sinais gerados na hora."""

from __future__ import annotations

import tracemalloc

import numpy as np
import pytest

from ..engine import EngineError
from ..spectrum import Transform, forward, inverse

WINDOWED = Transform(size=2_048, hop=441, hann=True, scale=1.0)
PLAIN = Transform(size=4_096, hop=1_024, hann=False, scale=1 / 64)
BOTH = pytest.mark.parametrize("transform", [WINDOWED, PLAIN], ids=["hann", "sem-janela"])


def noise(samples: int, seed: int = 1) -> np.ndarray:
    return np.random.default_rng(seed).uniform(-1, 1, (2, samples)).astype(np.float32)


@pytest.mark.parametrize(
    ("transform", "samples", "shape"),
    [(WINDOWED, 352_800, (2, 1_025, 801)), (PLAIN, 486_400, (2, 2_049, 476))],
    ids=["hann", "sem-janela"],
)
def test_full_block_there_and_back(transform, samples, shape):
    audio = noise(samples)
    original = audio.copy()
    spec = forward(audio, transform)
    assert spec.shape == shape
    assert spec.dtype == np.complex64
    back = inverse(spec, transform, samples)
    assert back.shape == audio.shape
    assert back.dtype == np.float32
    error = np.abs(back - audio)
    assert error.max() <= 1e-5
    assert error[:, [0, -1]].max() <= 1e-5
    assert np.array_equal(audio, original)


@BOTH
@pytest.mark.parametrize("extra", [1, 2, 440, 441, 1_023, 1_024, 5_555])
def test_any_length_comes_back_with_the_same_samples(transform, extra):
    audio = noise(transform.size // 2 + extra)
    back = inverse(forward(audio, transform), transform, audio.shape[1])
    assert back.shape == audio.shape
    assert np.abs(back - audio).max() <= 1e-5


@pytest.mark.parametrize("hann", [True, False])
def test_same_as_the_definition(hann):
    transform = Transform(size=16, hop=3, hann=hann, scale=0.25)
    audio = noise(50)
    spec = forward(audio, transform)
    assert spec.shape == (2, 9, 17)
    for channel in range(2):
        for frame in range(17):
            for k in range(9):
                value = 0j
                for n in range(16):
                    position = abs(frame * 3 - 8 + n)  # espelho no começo
                    if position > 49:
                        position = 2 * 49 - position  # espelho no fim
                    weight = 0.5 - 0.5 * np.cos(2 * np.pi * n / 16) if hann else 1.0
                    turn = np.exp(-2j * np.pi * k * n / 16)
                    value += float(audio[channel, position]) * weight * turn
                assert abs(spec[channel, k, frame] - 0.25 * value) <= 1e-6


@BOTH
def test_channels_do_not_mix(transform):
    audio = noise(20_000)
    audio[1] = 0
    spec = forward(audio, transform)
    assert np.abs(spec[0]).max() > 0
    assert not spec[1].any()
    assert not inverse(spec, transform, 20_000)[1].any()


@BOTH
def test_audio_shorter_than_half_a_window(transform):
    samples = transform.size // 2
    with pytest.raises(EngineError, match="curto"):
        forward(noise(samples), transform)
    with pytest.raises(EngineError, match="curto"):
        inverse(np.zeros((2, transform.bins, 1), np.complex64), transform, samples)


def test_wrong_shapes_are_refused():
    with pytest.raises(ValueError, match="dois canais"):
        forward(noise(20_000)[:1], WINDOWED)
    with pytest.raises(ValueError, match="não corresponde"):
        inverse(forward(noise(20_000), WINDOWED), WINDOWED, 21_000)


@pytest.mark.parametrize("change", [(15, 3, 1.0), (16, 0, 1.0), (16, 5, 1.0), (16, 4, 0.0)])
def test_impossible_transform_is_refused(change):
    size, hop, scale = change
    with pytest.raises(ValueError):
        Transform(size, hop, True, scale)


@BOTH
def test_memory_does_not_grow_block_after_block(transform):
    """Faixa longa: quem chama trata um bloco por vez, e nada fica para trás."""
    samples = 100_000
    peaks = []
    forward(noise(samples), transform)  # tabelas da FFT já carregadas
    tracemalloc.start()
    try:
        for seed in range(8):
            tracemalloc.reset_peak()
            inverse(forward(noise(samples, seed), transform), transform, samples)
            peaks.append(tracemalloc.get_traced_memory()[1])
        left = tracemalloc.get_traced_memory()[0]
    finally:
        tracemalloc.stop()
    assert max(peaks) <= peaks[0] * 1.05
    assert left < 200_000
