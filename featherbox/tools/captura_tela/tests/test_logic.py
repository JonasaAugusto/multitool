import pytest

from .. import logic
from ..logic import Arrow, CaptureError, History, Rect, Redaction, Shape, Text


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
