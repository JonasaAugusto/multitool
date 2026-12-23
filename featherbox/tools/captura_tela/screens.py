"""Captura dos monitores com o Qt. Tudo fica na memória; nada aqui grava em disco.

As imagens saem em pixels físicos. No Windows, ``QScreen.geometry()`` traz a posição em pixels
físicos e o tamanho no tamanho lógico; antes de juntar telas, isso é conferido com o Windows.
"""

from __future__ import annotations

import sys

from PIL import Image
from PySide6.QtCore import QRect
from PySide6.QtGui import QGuiApplication, QImage, QPixmap, QScreen

from . import logic

BLANK_NOTICE = (
    "A captura veio toda preta. O Windows ou o programa aberto pode bloquear a captura, como "
    "acontece com vídeo protegido."
)
_MISALIGNED = (
    "As posições dos monitores não batem com as do Windows, e a imagem sairia desalinhada. "
    "Capture um monitor por vez."
)

Part = tuple[logic.Screen, Image.Image]


def qt_screens() -> list[QScreen]:
    """Trocada nos testes, para nenhum deles usar a tela real."""
    return QGuiApplication.screens()


def grab_pixels(screen: QScreen) -> QPixmap:
    """O único ponto que lê a tela. Trocada nos testes."""
    return screen.grabWindow(0)


def windows_monitors() -> set[tuple[int, int, int, int]] | None:
    """Posição e tamanho físicos de cada monitor, segundo o Windows; None em outro sistema."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    found: set[tuple[int, int, int, int]] = set()
    callback_type = ctypes.WINFUNCTYPE(
        wintypes.BOOL,
        wintypes.HMONITOR,
        wintypes.HDC,
        ctypes.POINTER(wintypes.RECT),
        wintypes.LPARAM,
    )

    def collect(_monitor, _context, area, _data) -> bool:
        rect = area.contents
        found.add((rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top))
        return True

    enumerate_monitors = ctypes.WinDLL("user32").EnumDisplayMonitors
    enumerate_monitors.argtypes = [
        wintypes.HDC,
        ctypes.POINTER(wintypes.RECT),
        callback_type,
        wintypes.LPARAM,
    ]
    enumerate_monitors.restype = wintypes.BOOL
    if not enumerate_monitors(None, None, callback_type(collect), 0):
        return set()
    return found


def describe(screen: QScreen) -> logic.Screen:
    area: QRect = screen.geometry()
    return logic.Screen(
        screen.name() or "sem nome",
        area.x(),
        area.y(),
        area.width(),
        area.height(),
        screen.devicePixelRatio(),
    )


def available() -> list[logic.Screen]:
    return [describe(screen) for screen in qt_screens()]


def find(target: logic.Screen) -> QScreen | None:
    """O monitor do Qt com esta descrição; None se saiu ou mudou de posição, tamanho ou escala."""
    return next((screen for screen in qt_screens() if describe(screen) == target), None)


def to_pillow(image: QImage) -> Image.Image:
    """Cópia RGB em pixels físicos, sem a razão de escala."""
    image = image.convertToFormat(QImage.Format.Format_RGB888)
    return Image.frombytes(
        "RGB",
        (image.width(), image.height()),
        bytes(image.constBits()),
        "raw",
        "RGB",
        image.bytesPerLine(),
    )


def to_qimage(image: Image.Image) -> QImage:
    """Cópia para o Qt, independente da imagem do Pillow."""
    data = image.convert("RGB").tobytes()
    width, height = image.size
    return QImage(data, width, height, 3 * width, QImage.Format.Format_RGB888).copy()


def grab_all(target: logic.Screen | None = None) -> list[Part]:
    """Captura um monitor de cada vez: todos, ou só ``target``."""
    if target is None:
        chosen = qt_screens()
    else:
        screen = find(target)
        if screen is None:
            raise logic.CaptureError(
                f"O monitor {target.name} foi desligado ou mudou de lugar. Escolha de novo."
            )
        chosen = [screen]
    if not chosen:
        raise logic.CaptureError("Nenhum monitor foi encontrado.")
    parts = []
    for screen in chosen:
        info, pixels = describe(screen), grab_pixels(screen)
        if pixels.isNull():
            raise logic.CaptureError(
                f"O Windows não entregou a imagem do monitor {info.name}. O sistema ou o programa "
                "aberto pode bloquear a captura."
            )
        parts.append((info, to_pillow(pixels.toImage())))
    return parts


def is_blank(image: Image.Image) -> bool:
    """Se todos os pixels são pretos."""
    return image.getbbox() is None


def join(parts: list[Part]) -> Image.Image:
    """Uma imagem só com todas as telas. Recusa se o Windows não confirmar as posições."""
    if len(parts) == 1:
        return parts[0][1]
    areas = {(screen.x, screen.y, *image.size) for screen, image in parts}
    if areas != windows_monitors():
        raise logic.CaptureError(_MISALIGNED)
    return logic.compose(parts)
