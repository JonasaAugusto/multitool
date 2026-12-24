"""Blocos e emenda com motor falso: a saída em fluxo é igual à conta feita de uma vez."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from ..blocks import count, separate
from ..engine import EngineError, Layout
from . import fake_engine

LAYOUT = fake_engine.LAYOUT
BORDER = LAYOUT.segment - LAYOUT.step
SEGMENT = LAYOUT.segment
DURATIONS = [
    1,
    2,
    SEGMENT // 2,
    SEGMENT // 2 + 1,
    SEGMENT - 1,
    SEGMENT,
    2 * BORDER - 1,
    2 * BORDER,
    2 * BORDER + 1,
    7 * LAYOUT.step + 1,
    9 * SEGMENT + 123,
]
# quatro blocos por trecho; passo que não divide o bloco; quase sem e sem sobreposição; sem rampa
LAYOUTS = [
    LAYOUT,
    Layout(400, 100, 40),
    Layout(401, 150, 200),
    Layout(400, 399, 40),
    Layout(400, 398, 40),
    Layout(400, 400, 40),
    Layout(400, 200, 0),
    Layout(400, 200, 1),
]


def engine_with(layout, gains=fake_engine.GAINS):
    engine = fake_engine.FakeEngine(gains)
    engine.layout = layout
    return engine


def noise(samples):
    return np.random.default_rng(3).uniform(-0.9, 0.9, (2, samples)).astype(np.float32)


def stream(audio, engine):
    """Roda em fluxo e confere leitura, ordem do andamento e tamanho."""
    samples = audio.shape[1]
    pieces, reports = [], []

    def read(start, quantity):
        assert 0 <= start and 0 < quantity and start + quantity <= samples
        assert quantity <= 2 * engine.layout.segment
        return audio[:, start : start + quantity]

    separate(read, pieces.append, samples, engine, lambda *done: reports.append(done))
    total = count(samples, engine.layout)
    assert reports == [(ready, total) for ready in range(total + 1)]
    result = np.concatenate(pieces, axis=1)
    assert result.shape == audio.shape and result.dtype == np.float32
    return result


def at_once(audio, engine):
    """A mesma receita, simples, com a música inteira na memória."""
    segment, step, fade = engine.layout.segment, engine.layout.step, engine.layout.fade
    border = segment - step
    extended = audio.astype(np.float64)
    mean, deviation = 0.0, 1.0
    if engine.layout.normalize:
        mono = extended.mean(axis=0)
        mean, deviation = mono.mean(), mono.std() or 1.0
    extended = (extended - mean) / deviation
    mirrored = audio.shape[1] > 2 * border and border > 0
    if mirrored:
        extended = np.pad(extended, ((0, 0), (border, border)), "reflect")
    length = extended.shape[1]
    starts = range(0, length, step)
    result, weights = np.zeros((2, length)), np.zeros(length)
    for start in starts:
        part = extended[:, start : start + segment]
        size = part.shape[1]
        mode = "reflect" if size > segment // 2 else "constant"
        block = np.pad(part, ((0, 0), (0, segment - size)), mode).astype(np.float32)
        window = np.ones(segment)
        if start != starts[0] and border > 1:
            window[:fade] = np.linspace(0, 1, fade)
        if start != starts[-1] and border > 1:
            window[segment - fade :] = np.linspace(1, 0, fade) if fade > 1 else 0
        result[:, start : start + size] += (engine.vocals(block) * window)[:, :size]
        weights[start : start + size] += window[:size]
    result = result / weights * deviation + mean
    return result[:, border:-border] if mirrored else result


@pytest.mark.parametrize("samples", DURATIONS)
def test_same_block_gives_the_original(samples):
    audio = noise(samples)
    result = stream(audio, fake_engine.load_same(Path()))
    np.testing.assert_allclose(result, audio, rtol=0, atol=1e-6)


@pytest.mark.parametrize("normalize", [False, True])
@pytest.mark.parametrize("layout", LAYOUTS)
@pytest.mark.parametrize("samples", [1, 99, 201, 399, 400, 401, 1_999, 40_003])
def test_same_as_everything_in_memory(layout, samples, normalize):
    layout = replace(layout, normalize=normalize)
    audio = noise(samples) * 0.3 + 0.1
    expected = at_once(audio, engine_with(layout))
    np.testing.assert_allclose(stream(audio, engine_with(layout)), expected, rtol=0, atol=1e-6)


@pytest.mark.parametrize("samples", DURATIONS)
def test_volume_is_the_same_along_the_music(samples):
    result = stream(np.ones((2, samples), np.float32), fake_engine.load_half(Path()))
    np.testing.assert_allclose(result, 0.5, rtol=0, atol=1e-6)


def test_no_click_when_blocks_differ():
    """Som constante e ganho diferente por bloco: só a rampa pode mudar o valor."""
    audio = np.ones((2, 20 * SEGMENT + 77), np.float32)
    result = stream(audio, fake_engine.load_varying(Path()))
    steepest = (max(fake_engine.GAINS) - min(fake_engine.GAINS)) / (LAYOUT.fade - 1)
    assert np.ptp(result) > 0.2  # os ganhos aparecem: o teste não passa por falta de emenda
    assert np.abs(np.diff(result)).max() <= steepest * 1.001


def test_engine_receives_the_normalized_music():
    """O volume muda ao longo da música: a média e o desvio são os da música inteira."""
    samples = 6 * SEGMENT + 5
    audio = noise(samples) * np.linspace(0.05, 0.6, samples, dtype=np.float32) + 0.2
    blocks = []

    class Recorder(fake_engine.FakeEngine):
        def vocals(self, block):
            blocks.append(block.copy())
            return super().vocals(block)

    engine = Recorder((1.0,))
    engine.layout = replace(LAYOUT, normalize=True)
    np.testing.assert_allclose(stream(audio, engine), audio, rtol=0, atol=1e-6)
    mono = audio.astype(np.float64).mean(axis=0)
    # o segundo bloco começa junto com a música: a borda tem um passo
    expected = (audio[:, :SEGMENT] - mono.mean()) / mono.std()
    np.testing.assert_allclose(blocks[1], expected, rtol=0, atol=1e-5)


@pytest.mark.parametrize("normalize", [False, True])
@pytest.mark.parametrize("value", [0.0, 0.1])
def test_silence_stays_silent(normalize, value):
    """Sem variação, inclusive com desvio constante do zero, não há por que dividir."""
    audio = np.full((2, 5 * SEGMENT + 9), value, np.float32)
    result = stream(audio, engine_with(replace(LAYOUT, normalize=normalize), (1.0,)))
    np.testing.assert_allclose(result, audio, rtol=0, atol=1e-6 if value else 0)


def test_opposite_channels_are_not_silence():
    """A média dos canais se anula, mas há som: ele não pode sumir nem virar infinito."""
    left = noise(5 * SEGMENT)[0]
    audio = np.stack([left, -left])
    result = stream(audio, engine_with(replace(LAYOUT, normalize=True), (1.0,)))
    np.testing.assert_allclose(result, audio, rtol=0, atol=1e-6)


def test_empty_music():
    calls = []
    separate(calls.append, calls.append, 0, fake_engine.load_same(Path()), calls.append)
    assert calls == [] and count(0, LAYOUT) == 0
    with pytest.raises(ValueError):
        count(-1, LAYOUT)


@pytest.mark.parametrize("value", [np.nan, np.inf, -np.inf])
def test_invalid_value_from_the_engine(value):
    class Broken(fake_engine.FakeEngine):
        def vocals(self, block):
            voice = super().vocals(block)
            if self.calls == 3:
                voice[1, 5] = value
            return voice

    with pytest.raises(EngineError, match="inválido"):
        stream(noise(5 * SEGMENT), Broken((1.0,)))


def test_wrong_shape_from_the_engine():
    class Short(fake_engine.FakeEngine):
        def vocals(self, block):
            return super().vocals(block)[:, :-1]

    with pytest.raises(EngineError, match="inválido"):
        stream(noise(5 * SEGMENT), Short((1.0,)))
