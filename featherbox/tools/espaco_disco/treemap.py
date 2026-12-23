"""Mapa de blocos: cada bloco é uma pasta ou um arquivo, com área igual ao espaço que ocupa."""

from __future__ import annotations

import heapq
import html
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QKeyEvent, QMouseEvent, QPainter, QPaintEvent, QPen, QResizeEvent
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from featherbox_kit.qt import theme

from .layout import squarify
from .logic import FileItem, Folder, format_size, visible

MAX_TILES = 200
_PADDING = 5
_MIN_LABEL_WIDTH = 44
_ARROWS = {
    Qt.Key.Key_Left: (-1, 0),
    Qt.Key.Key_Right: (1, 0),
    Qt.Key.Key_Up: (0, -1),
    Qt.Key.Key_Down: (0, 1),
}


def count(number: int, singular: str, plural: str) -> str:
    return f"{number:,} {singular if number == 1 else plural}".replace(",", ".")


def plain_tip(text: str) -> str:
    """Dica em texto puro: sem isto, o Qt leria como HTML um nome que parecesse uma marca."""
    return f'<p style="white-space: pre-wrap">{html.escape(text)}</p>'


@dataclass(frozen=True, eq=False)
class Tile:
    name: str
    allocated: int
    logical: int | None  # None quando não se sabe
    item: Folder | FileItem | None  # None no bloco que junta o resto

    @property
    def kind(self) -> str:
        if self.item is None:
            return "vários"
        return "pasta" if isinstance(self.item, Folder) else "arquivo"

    def details(self) -> str:
        text = f"{self.kind} · {format_size(self.allocated)}"
        if isinstance(self.item, Folder) and self.item.partial:
            text += " · incompleta"
        return text

    def tip(self) -> str:
        lines = [self.name, f"No disco: {format_size(self.allocated)}"]
        if self.logical is not None:
            lines.append(f"Tamanho aparente: {format_size(self.logical)}")
        if isinstance(self.item, Folder):
            lines.append(count(self.item.file_count, "arquivo", "arquivos"))
            if self.item.partial:
                lines.append("Incompleta: parte dela não foi lida")
        elif self.item is not None and self.item.online_only:
            lines.append("Na nuvem, no todo ou em parte")
        return "\n".join(lines)


def tiles(folder: Folder, limit: int = MAX_TILES) -> list[Tile]:
    """O que há direto em ``folder``, do maior ao menor; o que passa de ``limit`` vira um bloco só.

    O que não ocupa espaço no disco não tem bloco.
    """
    items: list[Folder | FileItem] = [*folder.folders, *folder.largest]
    items = [item for item in items if item.allocated > 0]
    room = limit if len(items) <= limit and not folder.other_allocated else limit - 1
    shown = heapq.nlargest(room, items, key=lambda item: item.allocated)
    result = [
        Tile(
            visible(item.name) + ("\\" if isinstance(item, Folder) else ""),
            item.allocated,
            item.logical,
            item,
        )
        for item in shown
    ]
    rest = folder.allocated - sum(item.allocated for item in shown)
    if rest > 0:
        kept = {id(item) for item in shown}
        hidden = [item for item in items if id(item) not in kept]
        folders = sum(isinstance(item, Folder) for item in hidden)
        files = len(hidden) - folders + folder.other_files
        names = [count(folders, "pasta", "pastas")] if folders else []
        if files:
            names.append(count(files, "arquivo", "arquivos"))
        result.append(Tile("Outros: " + " e ".join(names), rest, None, None))
    return result


class Treemap(QWidget):
    """Clique ou setas selecionam; duplo clique ou Enter abrem a pasta no mapa."""

    selected = Signal(object)  # Folder, FileItem ou None
    opened = Signal(object)  # Folder
    up_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.tiles: list[Tile] = []
        self.current = -1
        self._areas: list[QRectF] = []
        self.setMinimumHeight(320)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Mapa de blocos da pasta")

    def set_folder(self, folder: Folder | None) -> None:
        self.tiles = tiles(folder) if folder else []
        self.current = -1
        self._arrange()

    def select(self, item: Folder | FileItem | None) -> None:
        """Destaca o bloco de ``item``, se houver, sem avisar."""
        self._mark(
            next((i for i, t in enumerate(self.tiles) if item is not None and t.item is item), -1)
        )

    def area(self, index: int) -> QRectF:
        return self._areas[index]

    def _arrange(self) -> None:
        blocks = squarify([tile.allocated for tile in self.tiles], self.width(), self.height())
        self._areas = [QRectF(b.x, b.y, b.width, b.height) for b in blocks]
        self.update()

    def _mark(self, index: int) -> None:
        self.current = index
        self.setAccessibleDescription(self.tiles[index].tip() if index >= 0 else "")
        self.update()

    def _choose(self, index: int) -> None:
        self._mark(index)
        self.selected.emit(self.tiles[index].item if index >= 0 else None)

    def _open(self, index: int) -> None:
        if index >= 0 and isinstance(self.tiles[index].item, Folder):
            self.opened.emit(self.tiles[index].item)

    def _at(self, point: QPointF) -> int:
        return next((i for i, area in enumerate(self._areas) if area.contains(point)), -1)

    def _neighbor(self, dx: int, dy: int) -> int:
        """O bloco mais próximo na direção da seta, de preferência na mesma faixa."""
        if self.current < 0:
            return 0 if self.tiles else -1
        here = self._areas[self.current]
        best, chosen = None, self.current
        for index, there in enumerate(self._areas):
            if dx:
                ahead = there.left() - here.right() if dx > 0 else here.left() - there.right()
                gap = max(there.top() - here.bottom(), here.top() - there.bottom(), 0)
                offset = abs(there.center().y() - here.center().y())
            else:
                ahead = there.top() - here.bottom() if dy > 0 else here.top() - there.bottom()
                gap = max(there.left() - here.right(), here.left() - there.right(), 0)
                offset = abs(there.center().x() - here.center().x())
            if index == self.current or ahead < -0.5:  # tolera o arredondamento das bordas
                continue
            rank = (gap, max(ahead, 0), offset)
            if best is None or rank < best:
                best, chosen = rank, index
        return chosen

    # -- eventos ------------------------------------------------------------
    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._arrange()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._choose(self._at(event.position()))

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._open(self._at(event.position()))

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key in _ARROWS:
            self._choose(self._neighbor(*_ARROWS[key]))
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._open(self.current)
        elif key == Qt.Key.Key_Backspace:
            self.up_requested.emit()
        else:
            super().keyPressEvent(event)

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ToolTip:
            index = self._at(QPointF(event.pos()))
            if index >= 0:
                QToolTip.showText(event.globalPos(), plain_tip(self.tiles[index].tip()), self)
            else:
                QToolTip.hideText()
            return True
        return super().event(event)

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        palette = theme.current()
        painter = QPainter(self)
        text = QColor(palette.text)
        if not self.tiles:
            painter.setPen(QColor(palette.muted))
            painter.drawText(
                self.rect(), Qt.AlignmentFlag.AlignCenter, "Nada aqui ocupa espaço no disco."
            )
        colors = {
            "pasta": _blend(palette.card, palette.accent, 0.32),
            "arquivo": _blend(palette.card, palette.muted, 0.30),
            "vários": _blend(palette.card, palette.muted, 0.12),
        }
        for tile, area in zip(self.tiles, self._areas, strict=True):
            painter.fillRect(_inside(area), colors[tile.kind])
            self._label(painter, tile, area, text)
        if self.current >= 0:
            painter.setPen(QPen(text, 3))
            painter.drawRect(self._areas[self.current].adjusted(1.5, 1.5, -2.5, -2.5))
        elif self.hasFocus():
            painter.setPen(QPen(QColor(palette.accent), 1))
            painter.drawRect(self.rect().adjusted(0, 0, -1, -1))

    def _label(self, painter: QPainter, tile: Tile, area: QRectF, color: QColor) -> None:
        metrics = self.fontMetrics()
        space = area.adjusted(_PADDING, _PADDING, -_PADDING, -_PADDING)
        line = metrics.height()
        if space.width() < _MIN_LABEL_WIDTH or space.height() < line:
            return
        painter.setPen(color)
        lines = [tile.name]
        if space.height() >= 2 * line:
            lines.append(tile.details())
        for number, content in enumerate(lines):
            # No nome de arquivo, o corte no meio preserva a extensão.
            middle = number == 0 and tile.item is not None
            cut = Qt.TextElideMode.ElideMiddle if middle else Qt.TextElideMode.ElideRight
            painter.drawText(
                QRectF(space.left(), space.top() + number * line, space.width(), line),
                Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextSingleLine,
                metrics.elidedText(content, cut, int(space.width())),
            )


def _inside(area: QRectF) -> QRectF:
    """Deixa um fio entre os blocos, menos nos que sumiriam com ele."""
    return area.adjusted(0, 0, -1 if area.width() > 2 else 0, -1 if area.height() > 2 else 0)


def _blend(base: str, tint: str, amount: float) -> QColor:
    first, second = QColor(base), QColor(tint)
    return QColor(
        *(
            round(a + (b - a) * amount)
            for a, b in zip(first.getRgb()[:3], second.getRgb()[:3], strict=True)
        )
    )
