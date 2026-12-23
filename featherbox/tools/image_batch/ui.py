"""Tela do editor de imagens em lote."""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QSpinBox,
)

from featherbox_kit.files import FileError
from featherbox_kit.qt import dialogs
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

PREVIEW_SIDE = 420
_CROP = (("none", "Não recortar"), ("aspect", "Proporção (centro)"), ("margins", "Cortar bordas"))
_ASPECTS = ((1, 1), (4, 3), (3, 4), (3, 2), (2, 3), (16, 9), (9, 16), (4, 5))
_RESIZE = (
    ("none", "Não redimensionar"),
    ("fit", "Caber em largura x altura (mantém proporção)"),
    ("exact", "Tamanho exato (pode distorcer)"),
    ("percent", "Percentual"),
)
_POSITIONS = (
    ("bottom-right", "Inferior direito"),
    ("bottom", "Inferior"),
    ("bottom-left", "Inferior esquerdo"),
    ("center", "Centro"),
    ("left", "Esquerda"),
    ("right", "Direita"),
    ("top-left", "Superior esquerdo"),
    ("top", "Superior"),
    ("top-right", "Superior direito"),
    ("tile", "Repetida pela imagem"),
)
_FORMATS = (("keep", "Manter o original"), ("jpg", "JPEG"), ("png", "PNG"), ("webp", "WEBP"))


def _spin(low: int, high: int, value: int, suffix: str = "") -> QSpinBox:
    spin = QSpinBox()
    spin.setRange(low, high)
    spin.setValue(value)
    spin.setSuffix(suffix)
    return spin


def _combo(items: Iterable[tuple[Any, str]]) -> QComboBox:
    combo = QComboBox()
    for value, label in items:
        combo.addItem(label, value)
    return combo


def _same_file(first: Path, second: Path) -> bool:
    try:
        return os.path.samefile(first, second)
    except OSError:
        return os.path.normcase(os.path.abspath(first)) == os.path.normcase(os.path.abspath(second))


class _SafeSaveButton(SaveButton):
    """Como o Salvar padrão, mas recusa gravar por cima de um arquivo de entrada."""

    def __init__(self, ctx, originals: Callable[[], list[Path]]) -> None:
        super().__init__(ctx)
        self.originals = originals

    def save(self) -> Path | None:
        if self.artifact is None:
            return None
        try:
            current = self.ctx.files.get(self.artifact.id)
            chosen = dialogs.ask_save_path(self, current.name)
            if not chosen:
                return None
            if any(_same_file(Path(chosen), original) for original in self.originals()):
                dialogs.error(
                    self,
                    "Escolha outro nome",
                    "Esse é um dos arquivos originais, que nunca são sobrescritos.",
                )
                return None
            destination = self.ctx.files.save_to(current.id, chosen)
        except (OSError, FileError) as error:
            dialogs.error(self, "Não foi possível salvar", str(error))
            return None
        self.saved.emit(destination)
        return destination


class ImageBatchPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.task: asyncio.Task | None = None
        self.logo: Path | None = None
        self.color = "#ffffff"
        self._originals: list[Path] = []  # entradas do artefato atual

        self._build_files()
        self._build_crop()
        self._build_size()
        self._build_watermark()
        self._build_output()
        self.body.addStretch(1)

        self.crop.currentIndexChanged.connect(self._sync)
        self.resize_mode.currentIndexChanged.connect(self._sync)
        self._sync()

    def _build_files(self) -> None:
        card = Card("Imagens")
        drop = FileDropArea(
            "Arraste imagens aqui ou clique para escolher",
            extensions=logic.IMAGE_TYPES,
            multiple=True,
        )
        drop.files_selected.connect(self.add_files)
        card.body.addWidget(drop)
        self.files = QListWidget()
        self.files.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.files.setMinimumHeight(110)
        card.body.addWidget(self.files)
        remove = button("Remover", "danger")
        remove.clicked.connect(self.remove_selected)
        clear = button("Limpar")
        clear.clicked.connect(self.clear_files)
        self.count = muted("Nenhuma imagem.")
        self.count.setWordWrap(False)
        card.body.addLayout(row(remove, clear, self.count))
        self.body.addWidget(card)

    def _build_crop(self) -> None:
        card = Card("1. Recorte")
        form = QFormLayout()
        self.crop = _combo(_CROP)
        self.aspect = _combo((pair, f"{pair[0]}:{pair[1]}") for pair in _ASPECTS)
        self.margins = [_spin(0, logic.MAX_SIDE, 0, " px") for _ in range(4)]
        for label, spin in zip(("Esq. ", "Topo ", "Dir. ", "Base "), self.margins, strict=True):
            spin.setPrefix(label)
        form.addRow("Modo", self.crop)
        form.addRow("Proporção", self.aspect)
        form.addRow("Bordas", row(*self.margins))
        card.body.addLayout(form)
        self.body.addWidget(card)

    def _build_size(self) -> None:
        card = Card("2. Tamanho")
        form = QFormLayout()
        self.resize_mode = _combo(_RESIZE)
        self.width_px = _spin(0, logic.MAX_SIDE, 1920, " px")
        self.height_px = _spin(0, logic.MAX_SIDE, 1920, " px")
        for spin in (self.width_px, self.height_px):
            spin.setSpecialValueText("livre")
        self.percent = _spin(1, 1000, 50, " %")
        self.upscale = QCheckBox("Permitir ampliar imagens menores")
        form.addRow("Modo", self.resize_mode)
        form.addRow("Largura", self.width_px)
        form.addRow("Altura", self.height_px)
        form.addRow("Percentual", self.percent)
        form.addRow("", self.upscale)
        card.body.addLayout(form)
        self.body.addWidget(card)

    def _build_watermark(self) -> None:
        card = Card("3. Marca d'água (opcional)")
        form = QFormLayout()
        self.text = QLineEdit()
        self.text.setPlaceholderText("Texto da marca (ou escolha uma imagem abaixo)")
        self.text.setMaxLength(200)
        choose = button("Escolher imagem…", icon="image")
        choose.clicked.connect(self.choose_logo)
        unset = button("Remover imagem")
        unset.clicked.connect(lambda: self.set_logo(None))
        self.logo_label = muted("Sem imagem.")
        self.logo_label.setWordWrap(False)
        self.color_button = button("Cor do texto")
        self.color_button.clicked.connect(self.pick_color)
        self.position = _combo(_POSITIONS)
        self.opacity = _spin(1, 100, 60, " %")
        self.mark_size = _spin(1, 100, 25, " % da largura")
        form.addRow("Texto", self.text)
        form.addRow("Imagem", row(choose, unset, self.logo_label))
        form.addRow("Cor", row(self.color_button))
        form.addRow("Posição", self.position)
        form.addRow("Opacidade", self.opacity)
        form.addRow("Tamanho", self.mark_size)
        card.body.addLayout(form)
        self.body.addWidget(card)

    def _build_output(self) -> None:
        card = Card("4. Saída")
        form = QFormLayout()
        self.format = _combo(_FORMATS)
        self.quality = _spin(1, 100, 90)
        form.addRow("Formato", self.format)
        form.addRow("Qualidade (JPEG/WEBP)", self.quality)
        card.body.addLayout(form)
        self.preview_button = button("Pré-visualizar", icon="eye")
        self.preview_button.clicked.connect(self.show_preview)
        self.run_button = button("Processar todas", "primary")
        self.run_button.clicked.connect(self.process_all)
        self.save = _SafeSaveButton(self.ctx, lambda: self._originals)
        card.body.addLayout(row(self.preview_button, self.run_button, self.save))
        self.status = StatusLabel()
        self.save.saved.connect(lambda path: self.status.show_message(f"Salvo em {path}", "ok"))
        card.body.addWidget(self.status)
        card.body.addWidget(
            muted(
                "Os originais não são alterados. Várias imagens saem num ZIP. Metadados "
                "(EXIF, GPS) não são copiados."
            )
        )
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.hide()
        card.body.addWidget(self.preview)
        self.body.addWidget(card)

    def apply_params(self, params: dict[str, Any]) -> None:
        for key, spin, other in (
            ("largura", self.width_px, self.height_px),
            ("altura", self.height_px, self.width_px),
        ):
            value = params.get(key)
            if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                if self.resize_mode.currentData() != "fit":
                    self.resize_mode.setCurrentIndex(self.resize_mode.findData("fit"))
                    other.setValue(0)
                spin.setValue(value)
        index = self.format.findData(params.get("formato"))
        if index >= 0:
            self.format.setCurrentIndex(index)
        if isinstance(params.get("marca"), str):
            self.text.setText(params["marca"])

    def _sync(self, *_: Any) -> None:
        crop, resize = self.crop.currentData(), self.resize_mode.currentData()
        self.aspect.setEnabled(crop == "aspect")
        for spin in self.margins:
            spin.setEnabled(crop == "margins")
        for spin in (self.width_px, self.height_px):
            spin.setEnabled(resize in ("fit", "exact"))
        self.percent.setEnabled(resize == "percent")
        self.upscale.setEnabled(resize == "fit")

    # -- arquivos -----------------------------------------------------------
    def paths(self) -> list[Path]:
        return [
            self.files.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.files.count())
        ]

    def add_files(self, paths: list[Path]) -> None:
        known = set(self.paths())
        for path in map(Path, paths):
            if path not in known:
                item = QListWidgetItem(path.name)
                item.setToolTip(str(path))
                item.setData(Qt.ItemDataRole.UserRole, path)
                self.files.addItem(item)
                known.add(path)
        self._changed()

    def remove_selected(self) -> None:
        for item in self.files.selectedItems():
            self.files.takeItem(self.files.row(item))
        self._changed()

    def clear_files(self) -> None:
        self.files.clear()
        self._changed()

    def _changed(self) -> None:
        total = self.files.count()
        self.count.setText(f"{total} imagem(ns)." if total else "Nenhuma imagem.")
        self.save.set_artifact(None)
        self.preview.hide()
        self.status.clear()

    def choose_logo(self) -> None:
        patterns = " ".join(f"*.{e}" for e in logic.IMAGE_TYPES)
        chosen = dialogs.ask_open_paths(self, filters=f"Imagens ({patterns})")
        if chosen:
            self.set_logo(chosen[0])

    def set_logo(self, path: Path | None) -> None:
        self.logo = Path(path) if path else None
        self.logo_label.setText(self.logo.name if self.logo else "Sem imagem.")
        self.text.setEnabled(self.logo is None)
        self.color_button.setEnabled(self.logo is None)

    def pick_color(self) -> None:
        color = QColorDialog.getColor(QColor(self.color), self, "Cor do texto")
        if color.isValid():
            self.color = color.name()
            self.color_button.setText(f"Cor do texto: {self.color}")

    def options(self) -> logic.Options:
        return logic.Options(
            crop=self.crop.currentData(),
            aspect=tuple(self.aspect.currentData()),
            margins=tuple(s.value() for s in self.margins),
            resize=self.resize_mode.currentData(),
            width=self.width_px.value(),
            height=self.height_px.value(),
            percent=self.percent.value(),
            upscale=self.upscale.isChecked(),
            text="" if self.logo else self.text.text(),
            logo=self.logo,
            position=self.position.currentData(),
            opacity=self.opacity.value(),
            size=self.mark_size.value(),
            color=self.color,
            format=self.format.currentData(),
            quality=self.quality.value(),
        )

    # -- execução -----------------------------------------------------------
    def _ready(self) -> tuple[list[Path], logic.Options] | None:
        paths, options = self.paths(), self.options()
        try:
            if not paths:
                raise logic.ImageError("Adicione pelo menos uma imagem.")
            options.validate()
        except logic.ImageError as error:
            self.status.show_message(str(error), "error")
            return None
        return paths, options

    def _busy(self, busy: bool) -> None:
        self.preview_button.setEnabled(not busy)
        self.run_button.setEnabled(not busy)

    def _failed(self, error: Exception) -> None:
        self._busy(False)
        message = str(error) if isinstance(error, logic.ImageError) else "Falha ao processar."
        self.status.show_message(message, "error")

    def show_preview(self) -> None:
        ready = self._ready()
        if ready is None:
            return
        paths, options = ready
        selected = self.files.currentItem()
        path = selected.data(Qt.ItemDataRole.UserRole) if selected else paths[0]

        def work() -> tuple[bytes, tuple[int, int]]:
            return logic.describe(logic.process(path, options)[1])

        def done(result: tuple[bytes, tuple[int, int]]) -> None:
            self._busy(False)
            data, (width, height) = result
            pixmap = QPixmap()
            pixmap.loadFromData(data, "PNG")
            if max(pixmap.width(), pixmap.height()) > PREVIEW_SIDE:
                pixmap = pixmap.scaled(
                    PREVIEW_SIDE,
                    PREVIEW_SIDE,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            self.preview.setPixmap(pixmap)
            self.preview.show()
            self.status.show_message(
                f"Prévia de {path.name}: {width} x {height} px (nada foi gerado)."
            )

        self._busy(True)
        self.status.show_message("Processando prévia…", "busy")
        self.task = self.ctx.run_async(asyncio.to_thread(work), done, self._failed)

    async def _run(self, paths: list[Path], options: logic.Options):
        with self.ctx.files.temp_dir() as folder:
            result = await asyncio.to_thread(logic.run_batch, paths, options, folder)
            artifact = None
            if result.path is not None:
                name = result.path.name
                if result.path.suffix == ".zip":
                    name = f"imagens-editadas-{time.strftime('%Y%m%d-%H%M%S')}.zip"
                artifact = self.ctx.files.adopt(result.path, name)
        return result, artifact

    def process_all(self) -> None:
        ready = self._ready()
        if ready is None:
            return
        paths, options = ready
        originals = paths + ([options.logo] if options.logo else [])

        def done(outcome) -> None:
            result, artifact = outcome
            self._busy(False)
            self._originals = originals
            self.save.set_artifact(artifact)
            summary = f"{result.count} imagem(ns) pronta(s) (ainda não salvo)."
            details = "\n".join(result.errors[:10])
            if artifact is None:
                self.status.show_message(details, "error")
            elif result.errors:
                self.status.show_message(
                    f"{summary} {len(result.errors)} com erro:\n{details}", "warn"
                )
            else:
                self.status.show_message(summary, "ok")

        self._busy(True)
        self.save.set_artifact(None)
        self.status.show_message(f"Processando {len(paths)} imagem(ns)…", "busy")
        self.task = self.ctx.run_async(self._run(paths, options), done, self._failed)


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    raise SystemExit(
        run_page(ImageBatchPage, StandaloneContext("image_batch"), title="Imagens em lote")
    )
