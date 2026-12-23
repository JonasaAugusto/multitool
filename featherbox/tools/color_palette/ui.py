"""Tela do extrator de paleta de cores."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication, QComboBox, QGridLayout, QLabel, QSpinBox, QWidget

from featherbox_kit.qt.widgets import (
    Card,
    FileDropArea,
    SaveButton,
    StatusLabel,
    ToolPage,
    button,
    muted,
    row,
)

from . import logic

SWATCH_COLUMNS = 4
PREVIEW_SIDE = 320
_FORMAT_LABELS = (
    ("css", "Variáveis CSS"),
    ("json", "JSON"),
    ("png", "Imagem PNG"),
    ("txt", "Lista de hex (TXT)"),
)


class PalettePage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.task: asyncio.Task | None = None
        self.source: Path | bytes | None = None
        self.palette_data: logic.Palette | None = None

        source = Card("Imagem")
        self.drop = FileDropArea(
            "Arraste uma foto ou print aqui, ou clique para escolher", extensions=logic.IMAGE_TYPES
        )
        self.drop.files_selected.connect(lambda paths: self.load(Path(paths[0])))
        source.body.addWidget(self.drop)
        self.paste = button("Colar da área de transferência", icon="image")
        self.paste.clicked.connect(self.paste_image)
        self.count = QSpinBox()
        self.count.setRange(logic.MIN_COUNT, logic.MAX_COUNT)
        self.count.setValue(6)
        self.separation = QSpinBox()
        self.separation.setRange(0, 300)
        self.separation.setValue(48)
        self.separation.setToolTip("Quanto maior, mais diferentes entre si serão as cores.")
        self.again = button("Extrair novamente", "primary")
        self.again.setEnabled(False)
        self.again.clicked.connect(self.run)
        source.body.addLayout(
            row(muted("Cores"), self.count, muted("Diferença mínima"), self.separation)
        )
        source.body.addLayout(row(self.again, self.paste))
        self.status = StatusLabel()
        source.body.addWidget(self.status)
        self.body.addWidget(source)

        result = Card("Paleta")
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        result.body.addWidget(self.preview)
        holder = QWidget()
        self.grid = QGridLayout(holder)
        self.grid.setContentsMargins(0, 0, 0, 0)
        result.body.addWidget(holder)
        result.body.addWidget(muted("Clique numa cor para copiar o código."))
        self.copy_all = button("Copiar todas")
        self.copy_all.clicked.connect(self.copy_palette)
        self.format = QComboBox()
        for value, label in _FORMAT_LABELS:
            self.format.addItem(label, value)
        self.export_button = button("Gerar arquivo")
        self.export_button.clicked.connect(self.export)
        self.save = SaveButton(ctx)
        self.save.saved.connect(lambda path: self.status.show_message(f"Salvo em {path}", "ok"))
        result.body.addLayout(row(self.copy_all, self.format, self.export_button, self.save))
        self.body.addWidget(result)
        self.body.addStretch(1)
        self.swatch_buttons: list = []
        self._show(None)

    def apply_params(self, params: dict[str, Any]) -> None:
        value = params.get("cores")
        if isinstance(value, int) and not isinstance(value, bool):
            self.count.setValue(value)

    def load(self, source: Path | bytes) -> None:
        self.source = source
        self.run()

    def paste_image(self) -> None:
        image = QApplication.clipboard().image()
        if image.isNull():
            self.status.show_message("Não há imagem na área de transferência.", "warn")
            return
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, "PNG")
        self.load(bytes(data.data()))

    def run(self) -> None:
        if self.source is None:
            return
        source, count, separation = self.source, self.count.value(), self.separation.value()
        self._busy(True)
        self.status.show_message("Analisando…", "busy")
        self.task = self.ctx.run_async(
            asyncio.to_thread(logic.extract, source, count, min_distance=separation),
            self._done,
            self._failed,
        )

    def _busy(self, busy: bool) -> None:
        for widget in (self.drop, self.paste):
            widget.setEnabled(not busy)
        self.again.setEnabled(not busy and self.source is not None)

    def _done(self, result: logic.Palette) -> None:
        self._busy(False)
        self._show(result)
        found = len(result.swatches)
        extra = ""
        if found < self.count.value():
            extra = " A imagem não tem mais cores distintas; reduza a diferença mínima se quiser."
        self.status.show_message(f"{found} cor(es) encontrada(s).{extra}", "ok")

    def _failed(self, error: Exception) -> None:
        self._busy(False)
        self._show(None)
        message = str(error) if isinstance(error, logic.PaletteError) else "Falha ao analisar."
        self.status.show_message(message, "error")

    def _show(self, result: logic.Palette | None) -> None:
        self.palette_data = result
        while self.grid.count():
            widget = self.grid.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()
        self.swatch_buttons = []
        self.preview.clear()
        self.preview.setVisible(result is not None)
        for widget in (self.copy_all, self.export_button):
            widget.setEnabled(result is not None)
        self.save.set_artifact(None)
        if result is None:
            return
        pixmap = QPixmap()
        pixmap.loadFromData(result.preview_png, "PNG")
        if max(pixmap.width(), pixmap.height()) > PREVIEW_SIDE:
            pixmap = pixmap.scaled(
                PREVIEW_SIDE,
                PREVIEW_SIDE,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        self.preview.setPixmap(pixmap)
        for index, swatch in enumerate(result.swatches):
            chip = button(f"{swatch.hex}\n{swatch.percent:.1f}%")
            # Aqui a cor é o próprio dado exibido, não parte do tema.
            chip.setStyleSheet(
                f"QPushButton {{ background: {swatch.hex}; color: {swatch.text_color};"
                " border: 1px solid palette(mid); border-radius: 6px; font-weight: 600; }"
            )
            chip.setMinimumHeight(70)
            chip.clicked.connect(lambda _=False, code=swatch.hex: self.copy(code))
            self.grid.addWidget(chip, index // SWATCH_COLUMNS, index % SWATCH_COLUMNS)
            self.swatch_buttons.append(chip)

    def copy(self, text: str) -> None:
        QApplication.clipboard().setText(text)
        self.status.show_message(f"Copiado: {' '.join(text.split())}", "ok")

    def copy_palette(self) -> None:
        if self.palette_data:
            self.copy(logic.as_text(self.palette_data.swatches))

    def export(self) -> None:
        if self.palette_data is None:
            return
        fmt = self.format.currentData()
        data = logic.export(self.palette_data.swatches, fmt)
        name = f"paleta-{time.strftime('%Y%m%d-%H%M%S')}.{fmt}"
        self.save.set_artifact(self.ctx.files.create(name, data))
        self.status.show_message("Arquivo gerado (ainda não salvo).")


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    raise SystemExit(
        run_page(PalettePage, StandaloneContext("color_palette"), title="Paleta de cores")
    )
