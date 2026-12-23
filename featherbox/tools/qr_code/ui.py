"""Tela do gerador de QR Code."""

from __future__ import annotations

import time
from typing import Any

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QColorDialog, QComboBox, QFormLayout, QLabel, QPlainTextEdit, QSpinBox

from featherbox_kit.qt.widgets import Card, SaveButton, StatusLabel, ToolPage, button, muted, row

from . import logic

PREVIEW_SIZE = 280
_LEVEL_LABELS = (
    ("l", "Baixa (7%)"),
    ("m", "Média (15%)"),
    ("q", "Alta (25%)"),
    ("h", "Máx. (30%)"),
)


class QrCodePage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.colors = {"dark": "#000000", "light": "#ffffff"}

        form_card = Card("Conteúdo")
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("Link ou texto")
        self.text.setTabChangesFocus(True)
        self.text.setFixedHeight(110)
        form_card.body.addWidget(self.text)

        form = QFormLayout()
        self.format = QComboBox()
        for fmt in logic.FORMATS:
            self.format.addItem(fmt.upper(), fmt)
        self.level = QComboBox()
        for value, label in _LEVEL_LABELS:
            self.level.addItem(label, value)
        self.level.setCurrentIndex(1)
        self.scale = QSpinBox()
        self.scale.setRange(1, 50)
        self.scale.setValue(10)
        self.scale.setSuffix(" px por módulo")
        form.addRow("Formato", self.format)
        form.addRow("Correção de erro", self.level)
        form.addRow("Tamanho", self.scale)
        form_card.body.addLayout(form)

        self.dark_button = button("Cor do código")
        self.dark_button.clicked.connect(lambda: self._pick_color("dark"))
        self.light_button = button("Cor do fundo")
        self.light_button.clicked.connect(lambda: self._pick_color("light"))
        form_card.body.addLayout(row(self.dark_button, self.light_button))

        self.generate_button = button("Gerar", "primary", "qrcode")
        self.generate_button.clicked.connect(self.generate)
        form_card.body.addLayout(row(self.generate_button))
        self.body.addWidget(form_card)

        result = Card("Resultado")
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumHeight(PREVIEW_SIZE)
        result.body.addWidget(self.preview)
        self.save_button = SaveButton(ctx)
        self.save_button.saved.connect(
            lambda path: self.status.show_message(f"Salvo em {path}", "ok")
        )
        result.body.addLayout(row(self.save_button))
        self.status = StatusLabel()
        result.body.addWidget(self.status)
        result.body.addWidget(muted("Se não salvar, o arquivo fica na Lixeira até expirar."))
        self.body.addWidget(result)
        self.body.addStretch(1)

    def apply_params(self, params: dict[str, Any]) -> None:
        if isinstance(params.get("texto"), str):
            self.text.setPlainText(params["texto"])
        index = self.format.findData(params.get("formato"))
        if index >= 0:
            self.format.setCurrentIndex(index)

    def _pick_color(self, which: str) -> None:
        color = QColorDialog.getColor(QColor(self.colors[which]), self, "Escolher cor")
        if color.isValid():
            self.colors[which] = color.name()

    def generate(self) -> None:
        fmt = self.format.currentData()
        try:
            data = logic.generate(
                self.text.toPlainText(),
                fmt=fmt,
                error=self.level.currentData(),
                scale=self.scale.value(),
                **self.colors,
            )
        except logic.QrError as error:
            self.status.show_message(str(error), "error")
            return
        # O nome não inclui o conteúdo, que pode ser sensível.
        name = f"qrcode-{time.strftime('%Y%m%d-%H%M%S')}.{fmt}"
        artifact = self.ctx.files.create(name, data)
        self._show_preview(data, fmt)
        self.save_button.set_artifact(artifact)
        self.status.show_message("QR Code gerado (ainda não salvo).")

    def _show_preview(self, data: bytes, fmt: str) -> None:
        pixmap = QPixmap()
        if fmt == "png":
            pixmap.loadFromData(data)
            pixmap = pixmap.scaled(
                PREVIEW_SIZE,
                PREVIEW_SIZE,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.FastTransformation,
            )
        else:
            pixmap = QPixmap(PREVIEW_SIZE, PREVIEW_SIZE)
            pixmap.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pixmap)
            QSvgRenderer(QByteArray(_with_viewbox(data))).render(
                painter, QRectF(0, 0, PREVIEW_SIZE, PREVIEW_SIZE)
            )
            painter.end()
        self.preview.setPixmap(pixmap)


def _with_viewbox(svg: bytes) -> bytes:
    """O SVG do segno traz só width/height; o viewBox permite redimensionar a prévia."""
    head, _, tail = svg.partition(b"<svg ")
    attributes = tail.split(b">", 1)[0]
    if b"viewBox" in attributes:
        return svg
    values = dict(part.split(b'="', 1) for part in attributes.split(b'" ') if b'="' in part)
    width = values.get(b"width", b"").rstrip(b'"')
    height = values.get(b"height", b"").rstrip(b'"')
    if not (width and height):
        return svg
    return head + b'<svg viewBox="0 0 ' + width + b" " + height + b'" ' + tail


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    raise SystemExit(run_page(QrCodePage, StandaloneContext("qr_code"), title="Gerador de QR Code"))
