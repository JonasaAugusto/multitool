"""Tela do gerador de favicons."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSpinBox,
    QVBoxLayout,
)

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
from .svg import self_contained

SVG_SIDE = 1024
MAX_SVG_BYTES = 2 * 1024 * 1024
_PREVIEWS = (
    ("favicon-16x16.png", "16", 16),
    ("favicon-32x32.png", "32", 32),
    ("favicon-48x48.png", "48", 48),
    ("apple-touch-icon.png", "Apple 180", 90),
    ("android-chrome-512x512.png", "Android 512", 128),
    ("maskable-icon-512x512.png", "Maskable", 128),
)


def render_svg(path: Path) -> bytes:
    """Rasteriza o SVG em PNG, mantendo a proporção (o resto é feito pela lógica)."""
    try:
        if path.stat().st_size > MAX_SVG_BYTES:
            raise logic.IconError("SVG grande demais (limite de 2 MB).")
        data = path.read_bytes()
    except OSError as error:
        raise logic.IconError("Não foi possível ler o SVG.") from error
    renderer = QSvgRenderer(QByteArray(self_contained(data)))
    size = renderer.defaultSize()
    if not renderer.isValid() or size.isEmpty():
        raise logic.IconError("SVG inválido ou sem tamanho definido.")
    size.scale(SVG_SIDE, SVG_SIDE, Qt.AspectRatioMode.KeepAspectRatio)
    image = QImage(size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    renderer.render(painter, QRectF(image.rect()))
    painter.end()
    output = QByteArray()
    buffer = QBuffer(output)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(output.data())


class FaviconPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.task: asyncio.Task | None = None
        self.source: Path | None = None
        self.result: logic.IconSet | None = None
        self.colors = {"background": "#ffffff", "solid": "#ffffff", "theme": "#ffffff"}
        self.color_buttons: dict[str, Any] = {}

        card = Card("Imagem de origem")
        drop = FileDropArea(
            "Arraste uma imagem ou SVG (de preferência quadrada, 512 px ou mais)",
            extensions=[*logic.IMAGE_TYPES, "svg"],
        )
        drop.files_selected.connect(lambda paths: self.set_source(paths[0]))
        card.body.addWidget(drop)
        self.source_label = muted("Nenhuma imagem escolhida.")
        card.body.addWidget(self.source_label)
        form = QFormLayout()
        self.name = QLineEdit()
        self.name.setPlaceholderText("Meu site")
        self.name.setMaxLength(80)
        self.fit = QComboBox()
        self.fit.addItem("Imagem inteira (sobras transparentes)", "pad")
        self.fit.addItem("Recortar o centro", "crop")
        self.padding = QSpinBox()
        self.padding.setRange(0, 40)
        self.padding.setSuffix(" % de margem")
        self.fill = QCheckBox("Pintar o fundo de todos os ícones")
        form.addRow("Nome do site/app", self.name)
        form.addRow("Enquadramento", self.fit)
        form.addRow("Margem", self.padding)
        form.addRow("", self.fill)
        for key, label in (
            ("background", "Cor do fundo (se pintar)"),
            ("solid", "Fundo Apple e maskable"),
            ("theme", "Cor do tema"),
        ):
            chip = button(self.colors[key])
            chip.clicked.connect(lambda _=False, k=key: self.pick_color(k))
            self.color_buttons[key] = chip
            form.addRow(label, row(chip))
        card.body.addLayout(form)
        self.generate_button = button("Gerar ícones", "primary", "image")
        self.generate_button.clicked.connect(self.generate)
        self.save = SaveButton(ctx, "Salvar ZIP")
        card.body.addLayout(row(self.generate_button, self.save))
        self.status = StatusLabel()
        self.save.saved.connect(lambda path: self.status.show_message(f"Salvo em {path}", "ok"))
        card.body.addWidget(self.status)
        self.body.addWidget(card)

        result = Card("Prévia")
        previews = QHBoxLayout()
        self.previews: dict[str, QLabel] = {}
        for name, label, _ in _PREVIEWS:
            column = QVBoxLayout()
            picture = QLabel()
            picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
            picture.setMinimumHeight(132)
            caption = muted(label)
            caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
            column.addWidget(picture)
            column.addWidget(caption)
            previews.addLayout(column, 1)
            self.previews[name] = picture
        result.body.addLayout(previews)
        self.listing = muted("")
        result.body.addWidget(self.listing)
        self.copy = button("Copiar trecho HTML")
        self.copy.setEnabled(False)
        self.copy.clicked.connect(self.copy_html)
        result.body.addLayout(row(self.copy))
        self.body.addWidget(result)
        self.body.addStretch(1)

    def apply_params(self, params: dict[str, Any]) -> None:
        if isinstance(params.get("nome"), str):
            self.name.setText(params["nome"])

    def set_source(self, path: Path) -> None:
        self.source = Path(path)
        self.source_label.setText(self.source.name)
        self._clear()
        self.status.clear()

    def pick_color(self, key: str) -> None:
        color = QColorDialog.getColor(QColor(self.colors[key]), self, "Escolher cor")
        if color.isValid():
            self.colors[key] = color.name()
            self.color_buttons[key].setText(color.name())

    def options(self) -> logic.Options:
        return logic.Options(
            fit=self.fit.currentData(),
            padding=self.padding.value(),
            background=self.colors["background"] if self.fill.isChecked() else "",
            solid=self.colors["solid"],
            name=self.name.text(),
            theme=self.colors["theme"],
        )

    def _clear(self) -> None:
        self.result = None
        self.save.set_artifact(None)
        self.copy.setEnabled(False)
        self.listing.setText("")
        for picture in self.previews.values():
            picture.clear()

    def generate(self) -> None:
        if self.source is None:
            self.status.show_message("Escolha uma imagem primeiro.", "error")
            return
        options = self.options()
        try:
            # O SVG é rasterizado aqui porque o Qt desenha na thread da interface.
            is_svg = self.source.suffix.lower() == ".svg"
            source = render_svg(self.source) if is_svg else self.source
        except logic.IconError as error:
            self.status.show_message(str(error), "error")
            return
        self._clear()
        self.generate_button.setEnabled(False)
        self.status.show_message("Gerando…", "busy")
        self.task = self.ctx.run_async(
            asyncio.to_thread(logic.generate, source, options), self._done, self._failed
        )

    def _done(self, result: logic.IconSet) -> None:
        self.generate_button.setEnabled(True)
        self.result = result
        for name, _, side in _PREVIEWS:
            pixmap = QPixmap()
            pixmap.loadFromData(result.previews[name], "PNG")
            if pixmap.width() != side:
                pixmap = pixmap.scaled(
                    side,
                    side,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            self.previews[name].setPixmap(pixmap)
        self.listing.setText("No ZIP: " + ", ".join(result.files))
        self.copy.setEnabled(True)
        name = f"favicons-{time.strftime('%Y%m%d-%H%M%S')}.zip"
        self.save.set_artifact(self.ctx.files.create(name, result.data))
        summary = f"{len(result.files)} arquivos gerados (ainda não salvo)."
        if result.warnings:
            self.status.show_message("\n".join([summary, *result.warnings]), "warn")
        else:
            self.status.show_message(summary, "ok")

    def _failed(self, error: Exception) -> None:
        self.generate_button.setEnabled(True)
        message = str(error) if isinstance(error, logic.IconError) else "Falha ao gerar."
        self.status.show_message(message, "error")

    def copy_html(self) -> None:
        if self.result:
            QApplication.clipboard().setText(self.result.html)
            self.status.show_message("Trecho HTML copiado.", "ok")


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    raise SystemExit(
        run_page(FaviconPage, StandaloneContext("favicon_maker"), title="Favicons e ícones")
    )
