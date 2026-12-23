"""Captura, seleção e editor com telas simuladas: nenhum teste lê a tela real."""

from __future__ import annotations

import pytest
from PIL import Image
from PySide6.QtCore import QRect
from PySide6.QtGui import QPixmap

from .. import logic, screens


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
