"""Seleção de uma região sobre a imagem já capturada, com uma janela sem borda por monitor."""

from __future__ import annotations

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from . import logic, screens

_HINT = "Arraste para escolher. Enter confirma; Esc ou botão direito cancela."
_SHADE = QColor(0, 0, 0, 130)
_LABEL = QColor(0, 0, 0, 200)
_MARGIN = 8


class Overlay(QWidget):
    """Um monitor. A seleção é guardada em pixels da imagem, nunca em pontos da tela."""

    started = Signal(object)  # esta janela
    confirmed = Signal()
    cancelled = Signal()

    def __init__(self, part: screens.Part) -> None:
        # sem pai: filha da janela principal, ela sumiria junto com a janela oculta
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool,
        )
        self.info, image = part
        self.selection: logic.Rect | None = None
        self._size = image.size
        self._origin: QPointF | None = None
        self._cursor = QPointF()
        self._pixels = QPixmap.fromImage(screens.to_qimage(image))
        self._pixels.setDevicePixelRatio(self.info.scale)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMouseTracking(True)
        self.setWindowTitle("Escolher região")
        self.setGeometry(self.info.x, self.info.y, self.info.width, self.info.height)

    def clear(self) -> None:
        self._origin = self.selection = None
        self.update()

    def _inside(self, point: QPointF) -> QPointF:
        """Limita à tela; o último ponto do mouse vale como a borda, para nada ficar de fora."""
        width, height = (side / self.info.scale for side in self._size)
        x = width if point.x() >= self.width() - 1 else max(0.0, point.x())
        y = height if point.y() >= self.height() - 1 else max(0.0, point.y())
        return QPointF(x, y)

    def _select(self, point: QPointF) -> None:
        self._cursor = point
        if self._origin is not None:
            first, last = self._origin, self._inside(point)
            try:
                self.selection = logic.physical_rect(
                    self.info.scale, first.x(), first.y(), last.x(), last.y(), *self._size
                )
            except logic.CaptureError:  # pequena demais: ainda não é uma seleção
                self.selection = None
        self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.RightButton:
            self.cancelled.emit()
        elif event.button() == Qt.MouseButton.LeftButton:
            self.started.emit(self)
            self.selection = None
            self._origin = self._first(event.position())
            self._select(event.position())

    def _first(self, point: QPointF) -> QPointF:
        # o começo não é arredondado para a borda: um clique no canto não pode sair vazio
        return QPointF(max(0.0, point.x()), max(0.0, point.y()))

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        self._select(event.position())

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._origin is not None:
            self._select(event.position())
            self._origin = None

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.cancelled.emit()
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.confirmed.emit()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event) -> None:  # noqa: N802
        super().closeEvent(event)
        self.cancelled.emit()  # Alt+F4

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), Qt.GlobalColor.black)
        painter.drawPixmap(QPointF(0, 0), self._pixels)
        whole = QRectF(self.rect())
        if self.selection is None:
            painter.fillRect(whole, _SHADE)
            self._label(painter, QPointF(_MARGIN, _MARGIN), _HINT)
            return
        scale, area = self.info.scale, self.selection
        box = QRectF(area.x / scale, area.y / scale, area.width / scale, area.height / scale)
        for shade in (
            QRectF(0, 0, whole.width(), box.top()),
            QRectF(0, box.bottom(), whole.width(), whole.height() - box.bottom()),
            QRectF(0, box.top(), box.left(), box.height()),
            QRectF(box.right(), box.top(), whole.width() - box.right(), box.height()),
        ):
            painter.fillRect(shade, _SHADE)
        painter.setPen(QPen(QColor("white"), 1))
        painter.drawRect(box)
        self._label(painter, self._cursor + QPointF(14, 14), f"{area.width} x {area.height} px")

    def _label(self, painter: QPainter, corner: QPointF, text: str) -> None:
        size = painter.fontMetrics().boundingRect(text).size()
        width, height = size.width() + 2 * _MARGIN, size.height() + _MARGIN
        x = max(0.0, min(corner.x(), self.width() - width))
        y = max(0.0, min(corner.y(), self.height() - height))
        box = QRectF(x, y, width, height)
        painter.fillRect(box, _LABEL)
        painter.setPen(QColor("white"))
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)


class Selector(QObject):
    """Mostra a seleção em todos os monitores e fecha todas as janelas ao terminar."""

    selected = Signal(object, object)  # logic.Screen e logic.Rect, em pixels da imagem dele
    cancelled = Signal()

    def __init__(self, parts: list[screens.Part], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.windows = [Overlay(part) for part in parts]
        for window in self.windows:
            window.started.connect(self._only)
            window.confirmed.connect(self._confirm)
            window.cancelled.connect(self._cancel)

    def show(self) -> None:
        for window in self.windows:
            window.show()
        if self.windows:
            self.windows[0].activateWindow()
            self.windows[0].setFocus()

    def close(self) -> None:
        """Fecha sem avisar ninguém. Pode ser chamado mais de uma vez."""
        windows, self.windows = self.windows, []
        for window in windows:
            window.hide()
            window.deleteLater()

    def _only(self, active: Overlay) -> None:
        for window in self.windows:
            if window is not active:
                window.clear()

    def _confirm(self) -> None:
        chosen = next((w for w in self.windows if w.selection is not None), None)
        if chosen is not None:
            info, area = chosen.info, chosen.selection
            self.close()
            self.selected.emit(info, area)

    def _cancel(self) -> None:
        if self.windows:
            self.close()
            self.cancelled.emit()
