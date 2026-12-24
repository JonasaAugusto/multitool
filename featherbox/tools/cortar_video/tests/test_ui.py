"""Tela dentro do app, sem mostrar janela."""

import pytest
from PySide6.QtCore import Qt

from ..timeline import Timeline


# -- linha do tempo --
@pytest.fixture
def timeline(qtbot):
    line = Timeline()
    qtbot.addWidget(line)
    line.resize(420, 68)
    line.set_video(100.0, tuple(range(100)))
    line.set_asked((20.0, 60.0))
    moved = []
    line.start_moved.connect(lambda t: moved.append(("início", t)))
    line.end_moved.connect(lambda t: moved.append(("fim", t)))
    line.moved = moved
    return line


def test_timeline_with_the_mouse(qtbot, timeline):
    where = timeline.rect().center()
    for seconds, name in ((10, "início"), (90, "fim")):
        where.setX(round(timeline.x_of(seconds)))
        qtbot.mouseClick(timeline, Qt.MouseButton.LeftButton, pos=where)
        assert timeline.moved.pop() == (name, seconds)
        assert not timeline.moved


def test_timeline_with_the_keyboard(qtbot, timeline):
    shift, control = Qt.KeyboardModifier.ShiftModifier, Qt.KeyboardModifier.ControlModifier
    qtbot.keyClick(timeline, Qt.Key.Key_Right)
    qtbot.keyClick(timeline, Qt.Key.Key_Left, shift)
    qtbot.keyClick(timeline, Qt.Key.Key_Left, shift | control)
    assert timeline.moved == [("início", 21), ("fim", 59), ("fim", 59.9)]
    assert timeline.accessibleName() and "00:00:20,000" in timeline.accessibleDescription()


def test_timeline_joins_marks_that_do_not_fit(timeline):
    assert len(timeline.marks()) == 100
    timeline.set_video(100.0, tuple(n / 100 for n in range(10_000)))
    marks = timeline.marks()
    assert (
        100 < len(marks) < 140 and min(b - a for a, b in zip(marks, marks[1:], strict=False)) >= 3
    )
    timeline.grab()
