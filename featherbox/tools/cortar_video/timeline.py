"""Linha do tempo da tela: o trecho pedido, o corte real e os quadros-chave."""

from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QKeyEvent, QMouseEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from featherbox_kit.media import format_time
from featherbox_kit.qt import theme

_SIDE = 10  # espaço dos lados, para a alça caber inteira nas pontas
_ASKED, _REAL, _MARKS = (12, 10), (28, 16), (50, 10)  # alto e altura de cada faixa
_MARK_GAP = 3  # pixels entre duas marcas; mais perto que isso, viram uma só


class Timeline(QWidget):
    """Escolhe o início e o fim com o mouse ou o teclado."""

    start_moved = Signal(float)
    end_moved = Signal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.duration = 0.0
        self.keyframes: tuple[float, ...] = ()
        self.asked: tuple[float, float] | None = None
        self.real: tuple[float, float] | None = None
        self._dragging: Signal | None = None
        self._marks: tuple[int, list[int]] = (0, [])  # largura em que foram calculadas
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAccessibleName("Linha do tempo do vídeo")
        self._describe()

    def sizeHint(self) -> QSize:
        return QSize(400, 68)

    def set_video(self, duration: float, keyframes: tuple[float, ...]) -> None:
        self.duration, self.keyframes = duration, keyframes
        self.asked = self.real = None
        self._marks = (0, [])
        self._describe()

    def set_asked(self, asked: tuple[float, float] | None) -> None:
        self.asked = asked
        self._describe()

    def set_real(self, real: tuple[float, float] | None) -> None:
        self.real = real
        self._describe()

    def _describe(self) -> None:
        parts = []
        for name, span in (("Pedido", self.asked), ("Corte real", self.real)):
            if span:
                parts.append(f"{name}: de {format_time(span[0])} a {format_time(span[1])}.")
        parts.append("Setas movem o início; com Shift, o fim; com Ctrl, de 0,1 em 0,1 segundo.")
        self.setAccessibleDescription(" ".join(parts))
        self.update()

    # -- posição --------------------------------------------------------------
    def x_of(self, seconds: float) -> float:
        share = min(1.0, max(0.0, seconds / self.duration)) if self.duration else 0.0
        return _SIDE + share * (self.width() - 2 * _SIDE)

    def _time_at(self, x: float) -> float:
        share = (x - _SIDE) / max(1, self.width() - 2 * _SIDE)
        return round(min(1.0, max(0.0, share)) * self.duration, 3)

    def marks(self) -> list[int]:
        """Onde desenhar os quadros-chave; os muito próximos viram uma marca só."""
        if self._marks[0] != self.width():
            found: list[int] = []
            for time in self.keyframes:
                x = round(self.x_of(time))
                if not found or x - found[-1] >= _MARK_GAP:
                    found.append(x)
            self._marks = (self.width(), found)
        return self._marks[1]

    # -- mouse e teclado ------------------------------------------------------
    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton or not self.asked:
            return
        x = event.position().x()
        first, last = (self.x_of(time) for time in self.asked)
        nearer_end = abs(x - last) < abs(x - first) or (first == last and x > last)
        self._dragging = self.end_moved if nearer_end else self.start_moved
        self._dragging.emit(self._time_at(x))

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._dragging:
            self._dragging.emit(self._time_at(event.position().x()))

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._dragging = None

    def keyPressEvent(self, event: QKeyEvent) -> None:
        way = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1}.get(Qt.Key(event.key()))
        if way is None or not self.asked:
            super().keyPressEvent(event)
            return
        held = event.modifiers()
        end = bool(held & Qt.KeyboardModifier.ShiftModifier)
        step = 0.1 if held & Qt.KeyboardModifier.ControlModifier else 1.0
        moved = min(self.duration, max(0.0, self.asked[end] + way * step))
        (self.end_moved if end else self.start_moved).emit(round(moved, 3))

    # -- desenho --------------------------------------------------------------
    def paintEvent(self, event: QPaintEvent) -> None:
        colors = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width = self.width() - 2 * _SIDE
        painter.setPen(QPen(QColor(colors.border), 1))
        painter.setBrush(QColor(colors.window))
        for top, height in (_ASKED, _REAL):
            painter.drawRoundedRect(QRectF(_SIDE, top, width, height), 3, 3)
        painter.setPen(Qt.PenStyle.NoPen)
        for span, (top, height), color in (
            (self.asked, _ASKED, colors.muted),
            (self.real, _REAL, colors.accent),
        ):
            if span and span[1] >= span[0]:
                left, right = self.x_of(span[0]), self.x_of(span[1])
                painter.setBrush(QColor(color))
                painter.drawRoundedRect(QRectF(left, top, max(2.0, right - left), height), 3, 3)
        if self.asked:
            painter.setBrush(QColor(colors.text))
            for time in self.asked:
                painter.drawRoundedRect(QRectF(self.x_of(time) - 3, _ASKED[0] - 5, 6, 20), 3, 3)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.setPen(QPen(QColor(colors.muted), 1))
        for x in self.marks():
            painter.drawLine(x, _MARKS[0], x, _MARKS[0] + _MARKS[1])
        if self.hasFocus():
            painter.setPen(QPen(QColor(colors.accent), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(self.rect().adjusted(0, 0, -1, -1))
        painter.end()
