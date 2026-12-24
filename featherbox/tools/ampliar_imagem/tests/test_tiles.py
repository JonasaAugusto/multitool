"""Blocos: cobertura exata, montagem igual à da imagem inteira, andamento e interrupção."""

from __future__ import annotations

import numpy as np
import pytest

from .. import tiles

REACH = 30


def blur(image):
    """Rede falsa: média móvel de 61x61, com zeros fora da imagem, e repetição em 4x."""
    side = 2 * REACH + 1
    result = np.rint(image[0] * 255).astype(np.int64)  # inteiros: sem erro de arredondamento
    for _ in range(2):  # colunas e depois linhas
        total = np.pad(result, ((0, 0), (0, 0), (REACH + 1, REACH))).cumsum(2)
        result = (total[:, :, side:] - total[:, :, :-side]).transpose(0, 2, 1)
    result = result[None] / np.float32(side * side * 255)
    return result.repeat(4, 2).repeat(4, 3).astype(np.float32)


def picture(width, height):
    return np.random.default_rng(3).integers(0, 256, (height, width, 3), np.uint8)


@pytest.mark.parametrize(
    "width, height",
    [(1, 1), (2000, 3), (3, 2000), (128, 128), (256, 128), (129, 127), (384, 385), (500, 333)],
)
@pytest.mark.parametrize("tile, overlap", [(128, 32), (96, 0), (65, 32)])
def test_every_pixel_once(width, height, tile, overlap):
    count = np.zeros((height, width), int)
    for part in tiles.grid(width, height, tile, overlap):
        left, top, right, bottom = part.used
        count[top:bottom, left:right] += 1
        first_x, first_y, last_x, last_y = part.read
        assert 0 <= first_x <= left < right <= last_x <= width and last_x - first_x <= tile
        assert 0 <= first_y <= top < bottom <= last_y <= height and last_y - first_y <= tile
        # A margem só falta onde a imagem acaba.
        assert first_x == max(0, left - overlap) and last_x >= min(width, right + overlap)
        assert first_y == max(0, top - overlap) and last_y >= min(height, bottom + overlap)
    assert (count == 1).all()


def test_image_that_fits_is_one_tile():
    [part] = tiles.grid(512, 40, 512, 32)
    assert part.read == part.used == (0, 0, 512, 40)


@pytest.mark.parametrize("size", [(0, 5, 64, 8), (5, 5, 64, 32), (5, 5, 64, -1)])
def test_invalid_grid(size):
    with pytest.raises(ValueError):
        tiles.grid(*size)


@pytest.mark.parametrize("factor", [2, 4])
@pytest.mark.parametrize("width, height", [(300, 211), (1, 1), (700, 3), (128, 64)])
def test_same_as_the_whole_image(factor, width, height):
    image = picture(width, height)
    whole = tiles.upscale(image, blur, factor, tile=1000, overlap=32)
    parts = tiles.upscale(image, blur, factor, tile=128, overlap=32)
    assert parts.shape == (height * factor, width * factor, 3) and parts.dtype == np.uint8
    np.testing.assert_array_equal(parts, whole)


def test_comparison_notices_a_seam():
    """Sem margem suficiente, a mesma comparação precisa falhar."""
    image = picture(300, 211)
    whole = tiles.upscale(image, blur, 4, tile=1000, overlap=32)
    parts = tiles.upscale(image, blur, 4, tile=128, overlap=8)
    assert (parts != whole).any()


@pytest.mark.parametrize("factor", [2, 4])
def test_channels_and_values(factor):
    """O que a rede recebe e devolve: RGB nesta ordem, de 0 a 1, com limite e arredondamento."""
    image = np.zeros((2, 3, 3), np.uint8)
    image[:] = (10, 128, 250)
    seen = []

    def network(piece):
        seen.append(piece)
        output = piece.repeat(4, 2).repeat(4, 3)
        output[0, 0] = -0.2
        output[0, 1] = 100.6 / 255
        output[0, 2] = 1.3
        return output

    result = tiles.upscale(image, network, factor, tile=64, overlap=8)
    assert seen[0].dtype == np.float32 and seen[0].shape == (1, 3, 2, 3)
    np.testing.assert_allclose(seen[0][0, :, 1, 2] * 255, (10, 128, 250), rtol=1e-6)
    assert (result == (0, 101, 255)).all()


def test_half_size_is_the_mean_of_four():
    corner = np.array([[0, 40], [80, 200]], np.float32) / 255
    result = tiles.upscale(
        np.zeros((1, 1, 3), np.uint8),
        lambda piece: np.tile(corner, (1, 3, 2, 2)),
        2,
        tile=64,
        overlap=8,
    )
    assert (result == 80).all()


def test_remaining_time_comes_from_the_tiles_done(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(tiles.time, "monotonic", lambda: clock[0])

    def network(piece):
        clock[0] += piece.shape[2] * piece.shape[3] / 100
        return piece.repeat(4, 2).repeat(4, 3)

    reports = []
    tiles.upscale(
        picture(300, 211),
        network,
        4,
        tile=128,
        overlap=16,
        report=lambda *values: reports.append(values),
    )
    assert reports[0] == (0.0, None)
    assert reports[-1] == (1.0, 0.0)
    fractions = [fraction for fraction, _ in reports]
    assert fractions == sorted(fractions)
    # Ritmo constante: em qualquer ponto, a previsão acerta o que falta.
    for fraction, remaining in reports[1:]:
        assert remaining == pytest.approx(clock[0] * (1 - fraction))


def test_stops_between_tiles():
    calls = []

    def network(piece):
        calls.append(1)
        return piece.repeat(4, 2).repeat(4, 3)

    with pytest.raises(tiles.Stopped):
        tiles.upscale(
            picture(300, 211), network, 4, tile=128, overlap=16, stopped=lambda: len(calls) == 2
        )
    assert len(calls) == 2


@pytest.mark.parametrize(
    "network, text",
    [
        (lambda piece: piece, "compatível"),
        (lambda piece: np.full_like(piece.repeat(4, 2).repeat(4, 3), np.nan), "inválidos"),
    ],
)
def test_useless_output_is_an_error(network, text):
    with pytest.raises(tiles.NetworkError, match=text):
        tiles.upscale(picture(5, 5), network, 4, tile=64, overlap=8)


def test_only_two_or_four():
    with pytest.raises(ValueError):
        tiles.upscale(picture(5, 5), blur, 3, tile=64, overlap=8)
