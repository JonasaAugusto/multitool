"""Recorte antes e depois, com imagens geradas na hora."""

from __future__ import annotations

import io
import threading

import numpy as np
import pytest
from PIL import Image

from .. import compare
from ..images import UpscaleError
from ..logic import Cancelled


def opened(data):
    return np.asarray(Image.open(io.BytesIO(data)))


@pytest.fixture
def pair(tmp_path):
    """Quatro cores, uma em cada canto; a ampliada é a própria imagem repetida 4x."""
    pixels = np.zeros((150, 200, 3), np.uint8)
    pixels[:75, :100], pixels[:75, 100:] = (250, 0, 0), (0, 250, 0)
    pixels[75:, :100], pixels[75:, 100:] = (0, 0, 250), (250, 250, 0)
    source, enlarged = tmp_path / "a.png", tmp_path / "a-4x.png"
    Image.fromarray(pixels).save(source)
    Image.fromarray(pixels.repeat(4, 0).repeat(4, 1)).save(enlarged)
    return source, enlarged


@pytest.mark.parametrize(
    "center, color, box",
    [
        ((0, 0), (250, 0, 0), (0, 0, 0.1, 0.1)),
        ((1, 0), (0, 250, 0), (0.9, 0, 1, 0.1)),
        ((0.25, 0.75), (0, 0, 250), (0.2, 0.7, 0.3, 0.8)),
        ((1, 1), (250, 250, 0), (0.9, 0.9, 1, 1)),
    ],
)
def test_both_sides_show_the_same_place(pair, center, color, box):
    before, after, overview, found = compare.build(*pair, center, (80, 60), 100)
    assert found == pytest.approx(box)
    for picture in (opened(before), opened(after)):
        assert picture.shape == (60, 80, 3)
        assert (picture == color).all()
    assert opened(overview).shape == (75, 100, 3)


def test_middle_keeps_the_borders_aligned(pair):
    before, after, _, _ = compare.build(*pair, (0.5, 0.5), (80, 60), 100)
    before, after = opened(before).astype(int), opened(after).astype(int)
    away = np.ones((60, 80), bool)
    away[24:36], away[:, 34:46] = False, False  # a borda suavizada da ampliação comum
    np.testing.assert_array_equal(before[away], after[away])


def test_small_image_and_transparency(tmp_path):
    source, enlarged = tmp_path / "a.webp", tmp_path / "b.webp"
    Image.new("RGBA", (10, 6), (0, 0, 0, 0)).save(source)
    Image.new("RGBA", (20, 12), (0, 0, 0, 0)).save(enlarged)
    before, after, _, box = compare.build(source, enlarged, (0.5, 0.5), (340, 255), 100)
    assert box == (0, 0, 1, 1)
    assert (opened(before) == 200).all() and opened(after).shape == (12, 20, 3)


def test_runs_in_another_process(pair):
    found = compare.view(*pair, center=(0, 0), size=(80, 60))
    assert (opened(found.after) == (250, 0, 0)).all()


def test_missing_file_and_cancel(pair, tmp_path):
    with pytest.raises(UpscaleError, match="comparação") as caught:
        compare.view(pair[0], tmp_path / "segredo.png")
    assert "segredo" not in str(caught.value)
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(Cancelled):
        compare.view(*pair, cancel=cancel)
