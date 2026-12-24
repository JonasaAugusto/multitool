"""Contrato do motor e catálogo, sem internet e sem modelo real."""

from __future__ import annotations

import pickle
from pathlib import Path

import numpy as np
import pytest

from ..engine import EngineError, Layout
from . import fake_engine

BLOCK = np.linspace(-1, 1, 2 * fake_engine.LAYOUT.segment, dtype=np.float32).reshape(2, -1)


@pytest.mark.parametrize(
    ("segment", "step", "fade"),
    [(100, 0, 10), (100, -1, 10), (100, 101, 10), (100, 50, 51), (100, 50, -1), (0, 0, 0)],
)
def test_layout_refuses_impossible_values(segment, step, fade):
    with pytest.raises(ValueError):
        Layout(segment, step, fade)


def test_layout_accepts_the_limits():
    assert Layout(100, 100, 50).normalize is False
    assert Layout(100, 1, 0, normalize=True).normalize


@pytest.mark.parametrize(
    ("load", "gains"),
    [
        (fake_engine.load_same, [1.0] * 5),
        (fake_engine.load_half, [0.5] * 5),
        (fake_engine.load_varying, [1.0, 0.25, 0.75, 0.5, 1.0]),
    ],
)
def test_fake_engine_modes(load, gains):
    engine = load(Path("nada"))
    for gain in gains:
        output = engine.vocals(BLOCK)
        assert output.dtype == np.float32
        assert np.array_equal(output, BLOCK * np.float32(gain))


def test_fake_engine_fails():
    with pytest.raises(EngineError):
        fake_engine.load_failing(Path("nada")).vocals(BLOCK)


def test_fake_engine_refuses_block_out_of_contract():
    with pytest.raises(AssertionError):
        fake_engine.load_same(Path("nada")).vocals(BLOCK[:, :-1])


@pytest.mark.parametrize("mode", ["same", "half", "varying", "failing"])
def test_loaders_can_reach_another_process(mode):
    load = getattr(fake_engine, f"load_{mode}")
    assert pickle.loads(pickle.dumps(load)) is load
