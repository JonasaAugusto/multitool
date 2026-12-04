"""Ícone do app (uma pena), desenhado em código, com selo de estado para a bandeja."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap

BACKGROUND = "#1f6feb"


def app_pixmap(size: int = 64, dot: str | None = None) -> QPixmap:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size / 64, size / 64)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(BACKGROUND))
    painter.drawRoundedRect(QRectF(2, 2, 60, 60), 14, 14)

    feather = QPainterPath(QPointF(50, 12))
    feather.cubicTo(30, 12, 18, 24, 18, 44)
    feather.cubicTo(38, 44, 50, 32, 50, 12)
    painter.setBrush(QColor("#ffffff"))
    painter.drawPath(feather)
    pen = QPen(QColor("#ffffff"), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    painter.drawLine(QPointF(13, 52), QPointF(22, 42))
    painter.setPen(QPen(QColor(BACKGROUND), 2.5))
    painter.drawLine(QPointF(21, 42), QPointF(41, 21))

    if dot:
        painter.setPen(QPen(QColor("#ffffff"), 3))
        painter.setBrush(QColor(dot))
        painter.drawEllipse(QRectF(34, 34, 28, 28))
    painter.end()
    return pixmap


def app_icon(dot: str | None = None) -> QIcon:
    icon = QIcon()
    for size in (16, 20, 24, 32, 48, 64, 256):
        icon.addPixmap(app_pixmap(size, dot))
    return icon
