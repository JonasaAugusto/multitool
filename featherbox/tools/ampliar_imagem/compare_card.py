"""Cartão da comparação: o mesmo pedaço, antes e depois, com um mapa para escolher onde olhar."""

from __future__ import annotations

import asyncio
import logging
import threading
from pathlib import Path
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QKeyEvent, QMouseEvent, QPainter, QPaintEvent, QPen, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout

from featherbox_kit.qt.widgets import Card, StatusLabel, muted

from . import compare
from .images import UpscaleError
from .logic import Cancelled

_log = logging.getLogger(__name__)
_PICTURE = (340, 255)
_MAP = 200
_KEYS = {
    Qt.Key.Key_Left: (-1, 0),
    Qt.Key.Key_Right: (1, 0),
    Qt.Key.Key_Up: (0, -1),
    Qt.Key.Key_Down: (0, 1),
}


def _pixmap(data: bytes) -> QPixmap:
    picture = QPixmap()
    picture.loadFromData(data, "PNG")
    return picture


class Map(QLabel):
    """A imagem inteira, reduzida. Clique ou setas escolhem o pedaço comparado."""

    chosen = Signal(float, float)  # centro, em frações da imagem

    def __init__(self) -> None:
        super().__init__()
        self.box = (0.0, 0.0, 1.0, 1.0)
        self.setAccessibleName("Imagem inteira: escolha o pedaço a comparar")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.CrossCursor)

    def show_view(self, data: bytes, box: tuple[float, float, float, float]) -> None:
        picture = _pixmap(data)
        self.box = box
        self.setPixmap(picture)
        self.setFixedSize(picture.size())
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        place: QPointF = event.position()
        self.chosen.emit(place.x() / self.width(), place.y() / self.height())

    def keyPressEvent(self, event: QKeyEvent) -> None:
        step = _KEYS.get(event.key())
        if step is None:
            super().keyPressEvent(event)
            return
        left, top, right, bottom = self.box
        self.chosen.emit(
            (left + right) / 2 + step[0] * (right - left) / 2,
            (top + bottom) / 2 + step[1] * (bottom - top) / 2,
        )

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        left, top, right, bottom = self.box
        area = QRectF(
            left * self.width(),
            top * self.height(),
            (right - left) * self.width(),
            (bottom - top) * self.height(),
        )
        # Um recorte pequeno demais sumiria no mapa.
        if min(area.width(), area.height()) < 8:
            center = area.center()
            area = QRectF(center.x() - 4, center.y() - 4, 8, 8)
        painter = QPainter(self)
        # Preto e branco juntos aparecem sobre qualquer imagem; a cor do tema, não.
        for color, width in ((QColor("black"), 4), (QColor("white"), 2)):
            painter.setPen(QPen(color, width))
            painter.drawRect(area.adjusted(2, 2, -2, -2))
        painter.end()


class CompareCard(Card):
    busy_changed = Signal(bool)  # os arquivos estão sendo lidos em outro processo

    def __init__(self, ctx: Any) -> None:
        super().__init__("Antes e depois")
        self.ctx = ctx
        self.task: asyncio.Task | None = None
        self._files: tuple[Path, Path] | None = None
        self._cancel = threading.Event()
        self.before, self.after = QLabel(), QLabel()
        pictures = QHBoxLayout()
        pictures.setSpacing(16)
        for title, picture in (
            ("Original, só esticada", self.before),
            ("Ampliada pela IA", self.after),
        ):
            picture.setAccessibleName(title)
            picture.setFixedSize(*_PICTURE)
            picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
            column = QVBoxLayout()
            column.addWidget(QLabel(title))
            column.addWidget(picture)
            pictures.addLayout(column)
        pictures.addStretch(1)
        self.body.addLayout(pictures)
        self.map = Map()
        self.map.chosen.connect(lambda x, y: self._look((x, y)))
        where = QHBoxLayout()
        where.setSpacing(16)
        where.addWidget(self.map)
        where.addWidget(
            muted(
                "Clique na imagem inteira para comparar outro pedaço, ou use as setas do teclado. "
                "Confira letras, números e rostos: é ali que a IA mais muda."
            ),
            1,
        )
        self.body.addLayout(where)
        self.status = StatusLabel()
        self.body.addWidget(self.status)

    @property
    def busy(self) -> bool:
        return self.task is not None

    def show_files(self, source: Path, enlarged: Path) -> None:
        self._files = (source, enlarged)
        self._look((0.5, 0.5))

    def clear(self) -> None:
        self._files = None
        self._cancel.set()
        self.before.clear()
        self.after.clear()
        self.map.clear()
        self.status.clear()

    def _look(self, center: tuple[float, float]) -> None:
        if self._files is None:
            return
        self._cancel.set()  # só o último pedido interessa
        cancel = self._cancel = threading.Event()
        self.status.show_message("Montando a comparação…", "busy")
        center = tuple(min(max(value, 0.0), 1.0) for value in center)
        source, enlarged = self._files

        def ended() -> bool:
            if self._cancel is cancel:
                self.task = None
                self.busy_changed.emit(False)
            return not cancel.is_set()

        def done(found: compare.View) -> None:
            if ended():
                self.status.clear()
                self.before.setPixmap(_pixmap(found.before))
                self.after.setPixmap(_pixmap(found.after))
                self.map.show_view(found.overview, found.box)

        def failed(error: Exception) -> None:
            if not ended() or isinstance(error, Cancelled):
                return
            if isinstance(error, UpscaleError):
                self.status.show_message(str(error), "error")
            else:
                _log.error("Falha inesperada na comparação: %s", type(error).__name__)
                self.status.show_message("Não foi possível montar a comparação.", "error")

        self.task = self.ctx.run_async(
            asyncio.to_thread(
                compare.view,
                source,
                enlarged,
                center=center,
                size=_PICTURE,
                overview=_MAP,
                cancel=cancel,
            ),
            done,
            failed,
        )
        self.busy_changed.emit(True)

    def shutdown(self) -> None:
        self._cancel.set()
