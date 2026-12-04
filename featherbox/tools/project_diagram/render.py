"""Desenho do diagrama (prévia e exportação em PNG/SVG)."""

from __future__ import annotations

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
)
from PySide6.QtSvg import QSvgGenerator
from PySide6.QtWidgets import QGraphicsScene

from featherbox.tools.project_diagram import logic

MAX_IMAGE_SIDE = 8000
MARGIN = 20


def _font() -> QFont:
    font = QFont("Segoe UI")
    font.setPixelSize(13)
    return font


def _outline(kind: str, rect: QRectF) -> QPainterPath:
    path = QPainterPath()
    if kind == "decision":
        inset = 10.0
        middle = rect.center().y()
        path.addPolygon(
            QPolygonF(
                [
                    QPointF(rect.left(), middle),
                    QPointF(rect.left() + inset, rect.top()),
                    QPointF(rect.right() - inset, rect.top()),
                    QPointF(rect.right(), middle),
                    QPointF(rect.right() - inset, rect.bottom()),
                    QPointF(rect.left() + inset, rect.bottom()),
                ]
            )
        )
        path.closeSubpath()
        return path
    radius = {"round": rect.height() / 2, "file": 10.0, "more": 10.0, "db": 8.0}.get(kind, 3.0)
    path.addRoundedRect(rect, radius, radius)
    if kind == "db":
        path.moveTo(rect.left() + 3, rect.top() + 5)
        path.lineTo(rect.right() - 3, rect.top() + 5)
    return path


def _curve(path: QPainterPath, start: QPointF, end: QPointF, horizontal: bool) -> None:
    if horizontal:
        bend = QPointF((end.x() - start.x()) / 2, 0)
    else:
        bend = QPointF(0, (end.y() - start.y()) / 2)
    path.cubicTo(start + bend, end - bend, end)


def build_scene(graph: logic.Graph, text: QColor, fill: QColor, accent: QColor) -> QGraphicsScene:
    font = _font()
    metrics = QFontMetricsF(font)
    sizes = {
        node.id: (metrics.horizontalAdvance(node.label) + 30, metrics.height() + 16)
        for node in graph.nodes
    }
    spacing = 50.0
    horizontal = graph.direction == "LR"
    label_sizes = {
        (e.source, e.target): (metrics.horizontalAdvance(e.label) + 12, metrics.height() + 4)
        for e in graph.edges
        if e.label
    }
    if label_sizes:
        spacing += max(w for w, _ in label_sizes.values()) * (1.0 if horizontal else 0.2)
    arranged = logic.layout(graph, sizes, spacing=spacing, label_sizes=label_sizes)
    boxes = arranged.boxes
    scene = QGraphicsScene()
    line = QPen(accent, 1.3)
    labels = []
    for edge in graph.edges:
        sx, sy, sw, sh = boxes[edge.source]
        tx, ty, tw, th = boxes[edge.target]
        segments = arranged.routes.get((edge.source, edge.target), [])
        if horizontal:
            forward = tx >= sx
            start = QPointF(sx + sw if forward else sx, sy + sh / 2)
            end = QPointF(tx if forward else tx + tw, ty + th / 2)
            stops = [(QPointF(x, y + h / 2), QPointF(x + w, y + h / 2)) for x, y, w, h in segments]
        else:
            forward = ty >= sy
            start = QPointF(sx + sw / 2, sy + sh if forward else sy)
            end = QPointF(tx + tw / 2, ty if forward else ty + th)
            stops = [(QPointF(x + w / 2, y), QPointF(x + w / 2, y + h)) for x, y, w, h in segments]
        path = QPainterPath(start)
        current = start
        for entry, leave in stops:
            _curve(path, current, entry, horizontal)
            path.lineTo(leave)
            current = leave
        _curve(path, current, end, horizontal)
        scene.addPath(path, line)
        sign = 1 if forward else -1
        if horizontal:
            wings = (QPointF(-8 * sign, -4), QPointF(-8 * sign, 4))
        else:
            wings = (QPointF(-4, -8 * sign), QPointF(4, -8 * sign))
        scene.addPolygon(QPolygonF([end, end + wings[0], end + wings[1]]), line, QBrush(accent))
        if edge.label:
            if stops:  # no espaço reservado, onde não há nós
                point = (stops[0][0] + stops[0][1]) / 2
            else:
                point = path.pointAtPercent(0.5)
            labels.append((edge.label, point))
    border = QPen(text, 1.0)
    for node in graph.nodes:
        x, y, width, height = boxes[node.id]
        rect = QRectF(x, y, width, height)
        pen = QPen(border)
        if node.kind in ("file", "more"):
            pen.setStyle(Qt.PenStyle.DotLine if node.kind == "more" else Qt.PenStyle.SolidLine)
            pen.setColor(accent)
        scene.addPath(_outline(node.kind, rect), pen, QBrush(fill))
        _text(scene, node.label, font, metrics, text, rect.center())
    for label, point in labels:
        width = metrics.horizontalAdvance(label) + 8
        area = QRectF(point.x() - width / 2, point.y() - 9, width, 18)
        scene.addRect(area, QPen(Qt.PenStyle.NoPen), QBrush(fill))
        _text(scene, label, font, metrics, text, point)
    scene.setSceneRect(scene.itemsBoundingRect().adjusted(-MARGIN, -MARGIN, MARGIN, MARGIN))
    return scene


def _text(scene, label, font, metrics, color, center: QPointF) -> None:
    item = scene.addSimpleText(label, font)
    item.setBrush(QBrush(color))
    bounds = item.boundingRect()
    item.setPos(center.x() - bounds.width() / 2, center.y() - metrics.height() / 2)


def _export_scene(graph: logic.Graph) -> QGraphicsScene:
    # O arquivo exportado tem fundo branco próprio, independente do tema do app.
    return build_scene(graph, QColor("#1b1b1b"), QColor("#ffffff"), QColor("#4a6fa5"))


def to_png(graph: logic.Graph) -> bytes:
    scene = _export_scene(graph)
    area = scene.sceneRect()
    scale = min(2.0, MAX_IMAGE_SIDE / max(area.width(), area.height()))
    image = QImage(
        max(1, int(area.width() * scale)),
        max(1, int(area.height() * scale)),
        QImage.Format.Format_RGB32,
    )
    image.fill(QColor("#ffffff"))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    scene.render(painter, QRectF(image.rect()), area)
    painter.end()
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(data.data())


def to_svg(graph: logic.Graph) -> bytes:
    scene = _export_scene(graph)
    area = scene.sceneRect()
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    generator = QSvgGenerator()
    generator.setOutputDevice(buffer)
    size = QSize(int(area.width()) + 1, int(area.height()) + 1)
    generator.setSize(size)
    generator.setViewBox(QRectF(0, 0, size.width(), size.height()))
    generator.setTitle("Diagrama")
    painter = QPainter(generator)
    painter.fillRect(QRectF(0, 0, size.width(), size.height()), QColor("#ffffff"))
    scene.render(painter, QRectF(0, 0, area.width(), area.height()), area)
    painter.end()
    buffer.close()
    return bytes(data.data())
