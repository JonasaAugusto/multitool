"""Captura, seleção e editor com telas simuladas: nenhum teste lê a tela real."""

from __future__ import annotations

import pytest
from PIL import Image
from PySide6.QtCore import QEvent, QPointF, QRect, Qt
from PySide6.QtGui import QMouseEvent, QPixmap
from PySide6.QtWidgets import QApplication

from .. import logic, overlay, render, screens


def coded(width: int, height: int, blue: int = 7) -> Image.Image:
    """Cada pixel guarda a própria posição."""
    image = Image.new("RGB", (width, height))
    image.putdata(
        [(x % 256, y % 256, blue + x // 256) for y in range(height) for x in range(width)]
    )
    return image


class FakeScreen:
    """Como o QScreen no Windows: posição física e tamanho lógico."""

    def __init__(self, name: str, x: int, y: int, image: Image.Image, scale: float) -> None:
        self._name, self.image, self._scale = name, image, scale
        width, height = image.size
        self._area = QRect(x, y, round(width / scale), round(height / scale))

    def name(self) -> str:
        return self._name

    def geometry(self) -> QRect:
        return self._area

    def devicePixelRatio(self) -> float:  # noqa: N802
        return self._scale


@pytest.fixture(autouse=True)
def monitors(monkeypatch):
    """Dois monitores simulados, de escalas diferentes. Troque os itens da lista no teste."""
    fakes = [
        FakeScreen("A", 0, 0, coded(300, 200, 10), 1.0),
        FakeScreen("B", -240, 30, coded(240, 180, 90), 1.5),
    ]

    def grab(screen: FakeScreen) -> QPixmap:
        pixels = QPixmap.fromImage(screens.to_qimage(screen.image))
        pixels.setDevicePixelRatio(screen.devicePixelRatio())
        return pixels

    monkeypatch.setattr(screens, "qt_screens", lambda: fakes)
    monkeypatch.setattr(screens, "grab_pixels", grab)
    monkeypatch.setattr(
        screens,
        "windows_monitors",
        lambda: {(s.geometry().x(), s.geometry().y(), *s.image.size) for s in fakes},
    )
    return fakes


def same(first: Image.Image, second: Image.Image) -> bool:
    return first.size == second.size and first.tobytes() == second.tobytes()


def mouse(widget, kind: QEvent.Type, x: float, y: float, button=Qt.MouseButton.LeftButton) -> None:
    """Evento com posição fracionária, como o Windows envia em telas com escala."""
    held = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else button
    point = QPointF(x, y)
    event = QMouseEvent(kind, point, point, button, held, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(widget, event)


def drag(widget, x1: float, y1: float, x2: float, y2: float) -> None:
    mouse(widget, QEvent.Type.MouseButtonPress, x1, y1)
    mouse(widget, QEvent.Type.MouseMove, (x1 + x2) / 2, (y1 + y2) / 2)
    mouse(widget, QEvent.Type.MouseMove, x2, y2)
    mouse(widget, QEvent.Type.MouseButtonRelease, x2, y2)


# -- captura ----------------------------------------------------------------
def test_each_monitor_comes_in_physical_pixels(qtbot, monitors):
    parts = screens.grab_all()
    assert [screen.name for screen, _ in parts] == ["A", "B"]
    assert parts[1][0] == logic.Screen("B", -240, 30, 160, 120, 1.5)
    assert all(same(image, fake.image) for (_, image), fake in zip(parts, monitors, strict=True))


def test_width_that_needs_padding_keeps_every_pixel(qtbot, monitors):
    monitors[:] = [FakeScreen("A", 0, 0, coded(301, 7), 1.0)]
    assert same(screens.grab_all()[0][1], monitors[0].image)


def test_one_monitor_and_the_one_that_is_gone(qtbot, monitors):
    target = screens.available()[1]
    assert [screen.name for screen, _ in screens.grab_all(target)] == ["B"]
    del monitors[1]
    with pytest.raises(logic.CaptureError, match="desligado"):
        screens.grab_all(target)
    monitors.clear()
    with pytest.raises(logic.CaptureError, match="Nenhum monitor"):
        screens.grab_all()


def test_blocked_capture_is_reported(qtbot, monitors, monkeypatch):
    assert screens.is_blank(Image.new("RGB", (9, 9)))
    assert not screens.is_blank(monitors[0].image)
    monkeypatch.setattr(screens, "grab_pixels", lambda screen: QPixmap())
    with pytest.raises(logic.CaptureError, match="bloquear"):
        screens.grab_all()


def test_all_screens_are_joined_by_physical_position(qtbot, monitors):
    result = screens.join(screens.grab_all())
    assert result.size == (540, 210)
    assert same(result.crop((240, 0, 540, 200)), monitors[0].image)
    assert same(result.crop((0, 30, 240, 210)), monitors[1].image)


@pytest.mark.parametrize("windows", [None, set(), {(0, 0, 300, 200), (-160, 30, 240, 180)}])
def test_positions_not_confirmed_by_windows_are_refused(qtbot, monkeypatch, windows):
    parts = screens.grab_all()
    monkeypatch.setattr(screens, "windows_monitors", lambda: windows)
    with pytest.raises(logic.CaptureError, match="um monitor por vez"):
        screens.join(parts)
    assert screens.join(parts[:1]) is parts[0][1]


# -- seleção da região ------------------------------------------------------
@pytest.fixture
def select(qtbot):
    """Abre a seleção sobre as telas simuladas e guarda o que ela devolveu."""
    opened = []

    def start():
        parts = screens.grab_all()
        selector, result = overlay.Selector(parts), []
        selector.selected.connect(lambda info, area: result.append((dict(parts)[info], area)))
        selector.cancelled.connect(lambda: result.append(None))
        selector.show()
        opened.append(selector)
        return selector, list(selector.windows), result

    yield start
    for selector in opened:
        selector.close()


@pytest.mark.parametrize("scale", [1.0, 1.25, 1.5])
@pytest.mark.parametrize("backwards", [False, True])
def test_dragged_region_is_the_exact_crop(qtbot, monitors, select, scale, backwards):
    source = coded(600, 450)
    monitors[:] = [FakeScreen("A", 0, 0, source, scale)]
    _, (window,), result = select()
    assert (window.width(), window.height()) == (600 / scale, 450 / scale)
    # o mouse anda em pixels físicos; a janela recebe a posição já dividida pela escala
    points = [value / scale for value in (33, 47, 301, 222)]
    drag(window, *(points[2:] + points[:2] if backwards else points))
    qtbot.keyClick(window, Qt.Key.Key_Return)
    ((image, area),) = result
    assert area == logic.Rect(33, 47, 268, 175)
    assert same(render.crop(image, area), source.crop((33, 47, 301, 222)))


@pytest.mark.parametrize("scale", [1.0, 1.25, 1.5])
def test_drag_to_the_edges_takes_the_whole_screen(qtbot, monitors, select, scale):
    monitors[:] = [FakeScreen("A", 0, 0, coded(600, 450), scale)]
    _, (window,), result = select()
    drag(window, 0, 0, 599 / scale, 449 / scale)  # o mouse não passa do último pixel
    qtbot.keyClick(window, Qt.Key.Key_Enter)
    assert result[0][1] == logic.Rect(0, 0, 600, 450)


def test_two_monitors_use_their_own_scale_and_one_selection(qtbot, monitors, select):
    _, (first, second), result = select()
    assert (second.x(), second.y(), second.width()) == (-240, 30, 160)
    drag(first, 10, 10, 60, 60)
    drag(second, 20, 20, 60, 40)
    assert first.selection is None
    qtbot.keyClick(first, Qt.Key.Key_Return)  # o teclado pode estar no outro monitor
    ((image, area),) = result
    assert same(image, monitors[1].image) and area == logic.Rect(30, 30, 60, 30)


@pytest.mark.parametrize("how", ["esc", "direito", "alt+f4"])
def test_cancel_closes_every_window(qtbot, select, how):
    selector, windows, result = select()
    drag(windows[0], 10, 10, 60, 60)
    if how == "esc":
        qtbot.keyClick(windows[1], Qt.Key.Key_Escape)
    elif how == "direito":
        mouse(windows[1], QEvent.Type.MouseButtonPress, 5, 5, Qt.MouseButton.RightButton)
    else:
        windows[1].close()
    assert result == [None] and not selector.windows
    assert not any(window.isVisible() for window in windows)


def test_click_is_not_a_selection(qtbot, select):
    _, windows, result = select()
    drag(windows[0], 50, 50, 51, 51)
    qtbot.keyClick(windows[0], Qt.Key.Key_Return)
    assert not result and windows[0].isVisible()


def test_outside_the_selection_is_darker(qtbot, monitors, select):
    monitors[:] = [FakeScreen("A", 0, 0, Image.new("RGB", (400, 300), "white"), 1.0)]
    _, (window,), _ = select()
    drag(window, 100, 100, 300, 250)
    seen = window.grab().toImage()
    ratio = seen.devicePixelRatio()
    assert seen.pixelColor(round(150 * ratio), round(150 * ratio)).lightness() == 255
    assert seen.pixelColor(round(50 * ratio), round(50 * ratio)).lightness() < 150
