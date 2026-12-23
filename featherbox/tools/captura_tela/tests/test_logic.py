import math

import pytest
from PIL import Image

from .. import logic
from ..logic import (
    Arrow,
    CaptureError,
    History,
    Rect,
    Redaction,
    Screen,
    Shape,
    Text,
    compose,
    physical_rect,
)


def test_dragging_in_any_direction_gives_the_same_area():
    expected = Rect(10, 20, 30, 40)
    corners = [(10, 20, 40, 60), (40, 60, 10, 20), (40, 20, 10, 60), (10, 60, 40, 20)]
    assert {Rect.between(*corner) for corner in corners} == {expected}


def test_area_is_limited_to_the_image():
    assert Rect(-5, -5, 10, 10).clipped(100, 50) == Rect(0, 0, 5, 5)
    assert Rect(95, 45, 10, 10).clipped(100, 50) == Rect(95, 45, 5, 5)
    assert Rect(3, 4, 5, 6).clipped(100, 50) == Rect(3, 4, 5, 6)
    assert Rect(100, 0, 5, 5).clipped(100, 50) is None
    assert Rect(-5, 0, 5, 5).clipped(100, 50) is None


@pytest.mark.parametrize(
    "create",
    [
        lambda: Rect(0, 0, 0, 5),
        lambda: Rect(0, 0, 5, -1),
        lambda: Rect(0.5, 0, 5, 5),
        lambda: Rect(logic.MAX_COORDINATE + 1, 0, 5, 5),
        lambda: Rect.between(3, 3, 3, 9),
        lambda: Arrow(1, 1, 1, 1),
        lambda: Arrow(1, 1, 2, 2, width=0),
        lambda: Arrow(1, 1, 2, 2, width=65),
        lambda: Shape("estrela", Rect(0, 0, 5, 5)),
        lambda: Shape("elipse", Rect(0, 0, 5, 5), width=65),
        lambda: Text(0, 0, " \n"),
        lambda: Text(0, 0, "a" * 501),
        lambda: Text(0, 0, "a", size=7),
        lambda: Text(0, 0, "a", size=401),
        lambda: Redaction(Rect(0, 0, 5, 5), color="#00000080"),
        lambda: Redaction(Rect(0, 0, 5, 5), color="#000000\n"),
        lambda: Text(0, 0, "a", color="red"),
    ],
)
def test_invalid_annotations_are_refused(create):
    with pytest.raises(CaptureError):
        create()


def test_limits_are_accepted():
    Arrow(1, 1, 2, 2, width=64)
    Text(-5, 0, "a\n" * 250, size=400, color="#ABCDEF")


def test_undo_and_redo():
    history = History()
    assert history.items == () and not history.undo() and not history.redo()
    history.add("a")
    history.add("b")
    assert history.undo() and history.items == ("a",)
    assert history.redo() and history.items == ("a", "b")
    assert not history.redo()


def test_adding_after_undo_drops_the_old_branch():
    history = History()
    for item in "abc":
        history.add(item)
    history.undo()
    history.undo()
    history.add("d")
    assert history.items == ("a", "d")
    assert not history.redo()
    assert history.undo() and history.items == ("a",)


def test_clear_can_be_undone():
    history = History()
    history.clear()
    assert not history.undo()  # limpar o que já está vazio não cria um passo
    history.add("a")
    history.clear()
    assert history.items == ()
    assert history.undo() and history.items == ("a",)


def test_number_of_annotations_is_limited(monkeypatch):
    monkeypatch.setattr(logic, "MAX_ITEMS", 2)
    history = History()
    history.add("a")
    history.add("b")
    with pytest.raises(CaptureError, match="até 2"):
        history.add("c")
    assert history.items == ("a", "b")


# -- escala ---------------------------------------------------------------
SCALES = [1.0, 1.25, 1.5, 1.75, 2.0]


def coded(width, height, screen=0):
    """Imagem em que cada pixel diz de que tela, coluna e linha veio."""
    image = Image.new("RGB", (width, height))
    image.putdata([(x, y, 50 + screen) for y in range(height) for x in range(width)])
    return image


@pytest.mark.parametrize(
    ("scale", "start", "end"),
    [(1.0, 100, 200), (1.25, 125, 250), (1.5, 150, 300), (2.0, 200, 400)],
)
def test_selection_from_100_to_200_in_each_scale(scale, start, end):
    size = end - start
    expected = Rect(start, start, size, size)
    assert physical_rect(scale, 100, 100, 200, 200, 1000, 1000) == expected
    assert physical_rect(scale, 200, 200, 100, 100, 1000, 1000) == expected
    assert physical_rect(scale, 200, 100, 100, 200, 1000, 1000) == expected


def test_partly_touched_pixels_are_included():
    # 101 * 1,25 = 126,25 e 199 * 1,25 = 248,75
    assert physical_rect(1.25, 101, 101, 199, 199, 1000, 1000) == Rect(126, 126, 123, 123)


def test_floating_point_noise_does_not_add_a_pixel():
    assert 100 * 1.1 > 110
    assert physical_rect(1.1, 0, 0, 100, 100, 1000, 1000) == Rect(0, 0, 110, 110)


@pytest.mark.parametrize("scale", SCALES)
def test_every_selection_takes_the_right_pixels(scale):
    """Todo pixel tocado entra e nenhum outro, em todas as seleções de um monitor pequeno."""
    logical = 20
    physical = math.ceil(logical * scale)
    image = coded(physical, physical)
    for start in range(logical):
        for end in range(start + 3, logical + 1):
            touched = [p for p in range(physical) if p + 1 > start * scale and p < end * scale]
            rect = physical_rect(scale, start, end, end, start, physical, physical)
            piece = image.crop((rect.x, rect.y, rect.right, rect.bottom))
            assert piece.size == (len(touched), len(touched))
            assert piece.getpixel((0, 0)) == (touched[0], touched[0], 50)
            last = len(touched) - 1
            assert piece.getpixel((last, last)) == (touched[-1], touched[-1], 50)


def test_selection_never_leaves_the_image():
    assert physical_rect(1.25, -10, -10, 5000, 5000, 1366, 768) == Rect(0, 0, 1366, 768)


@pytest.mark.parametrize(
    "arguments",
    [
        (1.0, 10, 10, 10, 10),
        (1.0, 10, 10, 12, 50),
        (1.0, 10, 10, 50, 12),
        (1.5, -50, 10, -10, 50),
        (1.5, 900, 10, 990, 50),
        (0, 10, 10, 50, 50),
        (float("nan"), 10, 10, 50, 50),
        (1.0, float("inf"), 10, 50, 50),
    ],
)
def test_empty_or_invalid_selection_is_refused(arguments):
    with pytest.raises(CaptureError):
        physical_rect(*arguments, 100, 100)


@pytest.mark.parametrize("right", SCALES)
@pytest.mark.parametrize("left", SCALES)
def test_monitors_with_different_scales_stay_aligned(left, right):
    """O secundário fica à esquerda (x negativo) e mais abaixo; cada pixel vai para o seu lugar."""
    first = coded(round(16 * right), round(12 * right), screen=1)
    second = coded(round(20 * left), round(8 * left), screen=2)
    parts = [
        (Screen("principal", 0, 0, 16, 12, right), first),
        (Screen("secundário", -second.width, 5, 20, 8, left), second),
    ]
    image = compose(parts)
    height = max(first.height, 5 + second.height)
    assert image.mode == "RGB" and image.size == (first.width + second.width, height)
    expected = Image.new("RGB", image.size)
    for y in range(height):
        for x in range(image.width):
            if x < second.width and 5 <= y < 5 + second.height:
                expected.putpixel((x, y), (x, y - 5, 52))
            elif x >= second.width and y < first.height:
                expected.putpixel((x, y), (x - second.width, y, 51))
    assert image.tobytes() == expected.tobytes()


def test_rounded_logical_size_is_accepted():
    # 1366 / 1,25 = 1092,8: o Windows informa 1092 ou 1093
    for width in (1092, 1093):
        screen = Screen("tela", 0, 0, width, 10, 1.25)
        assert compose([(screen, Image.new("RGB", (1366, 12)))]).size == (1366, 12)


def test_misaligned_captures_are_refused():
    image = Image.new("RGB", (30, 30))
    with pytest.raises(CaptureError, match="escala"):  # veio no tamanho lógico
        compose([(Screen("tela", 0, 0, 30, 30, 1.5), image)])
    with pytest.raises(CaptureError, match="posições"):
        compose([(Screen("a", 0, 0, 30, 30, 1.0), image), (Screen("b", 29, 0, 30, 30, 1.0), image)])
    with pytest.raises(CaptureError):
        compose([])


def test_huge_composition_is_refused_before_using_memory():
    image = Image.new("RGB", (10, 10))
    far = [Screen("a", 0, 0, 10, 10, 1.0), Screen("b", 900_000, 900_000, 10, 10, 1.0)]
    with pytest.raises(CaptureError, match="200 milhões"):
        compose([(screen, image) for screen in far])


def test_invalid_screen_is_refused():
    with pytest.raises(CaptureError):
        Screen("tela", 0, 0, 0, 10, 1.0)
    with pytest.raises(CaptureError):
        Screen("tela", 0, 0, 10, 10, 0)
