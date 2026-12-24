"""Editor do print: a imagem mostrada é sempre a de ``render``, a mesma que será salva."""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

from PIL import Image
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QButtonGroup,
    QColorDialog,
    QLabel,
    QLineEdit,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from featherbox_kit.qt.widgets import button, muted, restyle, row

from . import logic, render, screens

TOOLS = (
    ("seta", "Seta"),
    ("retangulo", "Retângulo"),
    ("elipse", "Elipse"),
    ("texto", "Texto"),
    ("tarja", "Tarja"),
    ("recorte", "Recorte"),
)
_MIN_SIDE = 3  # pixels; menos que isso é clique, não arrasto
_REDACTION_MISSED = "A tarja não cobriu nada. Arraste por cima do dado que quer esconder."


@dataclass(frozen=True)
class Crop:
    """Recorte no histórico. As anotações seguintes contam os pixels a partir dele."""

    rect: logic.Rect


def build(image: Image.Image, items: Iterable[object]) -> Image.Image:
    """A imagem achatada, com anotações e recortes aplicados na ordem."""
    waiting: list[object] = []
    for item in items:
        if isinstance(item, Crop):
            image = render.crop(render.render(image, waiting), item.rect)
            waiting = []
        else:
            waiting.append(item)
    return render.render(image, waiting)


class Canvas(QWidget):
    """Mostra a imagem ajustada à largura e devolve o arrasto em pixels dela."""

    # começo e fim em pixels, e a área tocada (None se o arrasto não alcançou a imagem)
    dragged = Signal(tuple, tuple, object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.tool = TOOLS[0][0]
        self.color = logic.DEFAULT_COLOR
        self._image: Image.Image | None = None
        self._view: QPixmap | None = None
        self._start: QPointF | None = None
        self._end = QPointF()
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(200)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setCursor(Qt.CursorShape.CrossCursor)

    @property
    def factor(self) -> float:
        """Pontos da tela por pixel da imagem. Imagem pequena não é ampliada."""
        if self._image is None:
            return 1.0
        return min(1 / self.devicePixelRatioF(), self.width() / self._image.width)

    def show_image(self, image: Image.Image | None) -> None:
        self._image, self._view, self._start = image, None, None
        self._fit()
        self.update()

    def _fit(self) -> None:
        height = math.ceil(self._image.height * self.factor) if self._image else 0
        if height != self.height():
            self.setFixedHeight(height)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._view = None
        self._fit()

    def _scaled(self) -> QPixmap:
        """Cópia do tamanho da tela, refeita só quando a imagem ou a largura mudam."""
        ratio = self.devicePixelRatioF()
        if self._view is None or self._view.devicePixelRatio() != ratio:
            width = max(1, round(self._image.width * self.factor * ratio))
            height = max(1, round(self._image.height * self.factor * ratio))
            image = self._image
            if (width, height) != image.size:
                image = image.resize((width, height), Image.Resampling.BOX)
            self._view = QPixmap.fromImage(screens.to_qimage(image))
            self._view.setDevicePixelRatio(ratio)
        return self._view

    # -- mouse --------------------------------------------------------------
    def _pixel(self, point: QPointF) -> tuple[int, int]:
        """O pixel sob o mouse, sempre dentro da imagem."""
        x, y = math.floor(point.x() / self.factor), math.floor(point.y() / self.factor)
        return (
            min(max(x, 0), self._image.width - 1),
            min(max(y, 0), self._image.height - 1),
        )

    def _area(self) -> logic.Rect | None:
        """Todo pixel tocado entra inteiro: a tarja nunca cobre menos do que o mostrado."""

        def span(first: float, last: float, shown: float, limit: int) -> tuple[int, int]:
            low, high = min(first, last), max(first, last)
            # o mouse pode não passar do último ponto; a folga absorve o arredondamento da conta
            if high >= shown - 1 - 1e-6:
                high = max(high, shown)
            start, end = math.floor(low / self.factor), math.ceil(high / self.factor)
            return min(max(start, 0), limit), min(max(end, 0), limit)

        width, height = self._image.size
        left, right = span(self._start.x(), self._end.x(), width * self.factor, width)
        top, bottom = span(self._start.y(), self._end.y(), height * self.factor, height)
        if right <= left or bottom <= top:
            return None
        return logic.Rect(left, top, right - left, bottom - top)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if self._image is None:
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._start = self._end = event.position()
        else:
            self._start = None  # o outro botão desiste do arrasto
        self.update()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._start is not None:
            self._end = event.position()
            self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._start is None or event.button() != Qt.MouseButton.LeftButton:
            return
        self._end = event.position()
        first, last, area = self._pixel(self._start), self._pixel(self._end), self._area()
        self._start = None
        self.update()
        self.dragged.emit(first, last, area)

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._image is None:
            return
        painter = QPainter(self)
        painter.drawPixmap(QPointF(0, 0), self._scaled())
        if self._start is None or self.tool == "texto":
            return
        # duas cores, para o contorno aparecer sobre qualquer fundo
        for pen in (QPen(QColor("white"), 3), QPen(QColor(self.color), 1, Qt.PenStyle.DashLine)):
            painter.setPen(pen)
            if self.tool == "seta":
                painter.drawLine(self._start, self._end)
            elif self.tool == "elipse":
                painter.drawEllipse(QRectF(self._start, self._end).normalized())
            else:
                painter.drawRect(QRectF(self._start, self._end).normalized())


class Editor(QWidget):
    """Barra de ferramentas, imagem e histórico."""

    changed = Signal()
    notice = Signal(str)  # aviso para a tela mostrar

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.image: Image.Image | None = None  # achatada; é a que se copia e salva
        self.missed_redaction = False  # a última tarja tentada não cobriu nada
        self._base: Image.Image | None = None
        self._history = logic.History()
        self._undone = 0  # quantos passos dá para refazer
        self.canvas = Canvas()
        self.canvas.dragged.connect(self._dragged)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        layout.addLayout(self._build_tools())
        layout.addLayout(self._build_options())
        layout.addLayout(row(self.text_size, self.text, stretch=False))
        layout.addWidget(
            muted(
                "A tarja é uma cor cheia que apaga os pixels. Não há desfoque nem mosaico porque "
                "os dois guardam restos do original e podem ser revertidos."
            )
        )
        layout.addWidget(self.canvas)
        for keys, action in (("Ctrl+Z", self.undo), ("Ctrl+Y", self.redo)):
            shortcut = QShortcut(QKeySequence(keys), self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(action)
        self.choose("seta")
        self._sync()

    def _build_tools(self):
        self.tools = {}
        group = QButtonGroup(self)
        for name, label in TOOLS:
            tool = button(label)
            tool.setCheckable(True)
            tool.clicked.connect(lambda _=False, name=name: self.choose(name))
            group.addButton(tool)
            self.tools[name] = tool
        return row(*self.tools.values())

    def _build_options(self):
        self.color_button = button("Cor")
        self.color_button.clicked.connect(self.pick_color)
        self.line_width = QSpinBox()
        self.line_width.setRange(*logic.WIDTHS)
        self.line_width.setValue(4)
        self.line_width.setPrefix("Espessura ")
        self.text_size = QSpinBox()
        self.text_size.setRange(*logic.TEXT_SIZES)
        self.text_size.setValue(28)
        self.text_size.setPrefix("Letra ")
        self.text = QLineEdit()
        self.text.setMaxLength(logic.MAX_TEXT)
        self.text.setPlaceholderText("Escreva aqui e clique na imagem")
        self.undo_button = button("Desfazer")
        self.undo_button.setToolTip("Ctrl+Z")
        self.undo_button.clicked.connect(self.undo)
        self.redo_button = button("Refazer")
        self.redo_button.setToolTip("Ctrl+Y")
        self.redo_button.clicked.connect(self.redo)
        self.size_label = QLabel()
        return row(
            self.color_button,
            self.line_width,
            self.undo_button,
            self.redo_button,
            self.size_label,
        )

    @property
    def items(self) -> tuple:
        return self._history.items

    def load(self, image: Image.Image) -> None:
        """Começa de novo com esta imagem, que nunca é alterada."""
        self._base, self._history, self._undone = image, logic.History(), 0
        self.missed_redaction = False
        self._rebuild()

    def clear(self) -> None:
        """Solta as imagens."""
        self._base = self.image = None
        self._history, self._undone = logic.History(), 0
        self.missed_redaction = False
        self.canvas.show_image(None)
        self._sync()

    def choose(self, name: str) -> None:
        self.canvas.tool = name
        for key, tool in self.tools.items():
            tool.setChecked(key == name)
            tool.setProperty("role", "primary" if key == name else "")
            restyle(tool)
        self.line_width.setEnabled(name in ("seta", "retangulo", "elipse"))
        self.color_button.setEnabled(name not in ("tarja", "recorte"))
        self.text_size.setVisible(name == "texto")
        self.text.setVisible(name == "texto")
        if name == "texto":
            self.text.setFocus()

    def pick_color(self) -> None:
        color = QColorDialog.getColor(QColor(self.canvas.color), self, "Cor da anotação")
        if color.isValid():
            self.set_color(color.name())

    def set_color(self, color: str) -> None:
        self.canvas.color = color
        self._sync()

    # -- histórico ----------------------------------------------------------
    def add(self, item: object) -> None:
        """Aplica sobre a imagem atual: o resultado é o mesmo de desenhar tudo de novo."""
        if self.image is None:
            return
        self._history.add(item)
        self._undone = 0
        self._show(build(self.image, [item]))

    def undo(self) -> None:
        if self._history.undo():
            self._undone += 1
            self._rebuild()

    def redo(self) -> None:
        if self._history.redo():
            self._undone -= 1
            self._rebuild()

    def _rebuild(self) -> None:
        self._show(build(self._base, self.items))

    def _show(self, image: Image.Image) -> None:
        self.image = image
        self.canvas.show_image(image)
        self._sync()
        self.changed.emit()

    def _sync(self) -> None:
        self.undo_button.setEnabled(bool(self.items))
        self.redo_button.setEnabled(self._undone > 0)
        self.size_label.setText(
            f"{self.image.width} x {self.image.height} px" if self.image else ""
        )
        swatch = QPixmap(14, 14)
        swatch.fill(QColor(self.canvas.color))
        self.color_button.setIcon(QIcon(swatch))

    # -- desenho ------------------------------------------------------------
    def _dragged(self, first: tuple, last: tuple, area: logic.Rect | None) -> None:
        tool = self.canvas.tool
        big = area is not None and min(area.width, area.height) >= _MIN_SIDE
        if tool == "tarja":
            self.missed_redaction = not big
        try:
            if tool == "texto":
                self.add(
                    logic.Text(*first, self.text.text(), self.canvas.color, self.text_size.value())
                )
            elif tool == "seta":
                self.add(logic.Arrow(*first, *last, self.canvas.color, self.line_width.value()))
            elif not big:
                raise logic.CaptureError(
                    _REDACTION_MISSED if tool == "tarja" else "Arraste sobre a imagem."
                )
            elif tool == "tarja":
                self.add(logic.Redaction(area))
            elif tool == "recorte":
                self.add(Crop(area))
            else:
                self.add(logic.Shape(tool, area, self.canvas.color, self.line_width.value()))
        except logic.CaptureError as error:
            self.notice.emit(str(error))
