"""Tela do editor de imagens em lote."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPixmap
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
    QProgressBar,
    QSpinBox,
)

from featherbox_kit.download import downloaded_bytes, format_bytes
from featherbox_kit.files import FileError, same_file
from featherbox_kit.processes import ProcessCancelled
from featherbox_kit.qt import dialogs
from featherbox_kit.qt.gpu_card import GpuCard
from featherbox_kit.qt.model_card import ModelCard, ModelOffer
from featherbox_kit.qt.widgets import (
    Card,
    FileDropArea,
    SaveButton,
    StatusLabel,
    ToolPage,
    button,
    muted,
    plain_tip,
    row,
)

from . import background, logic

PREVIEW_SIDE = 420
_CROP = (
    ("none", "Não recortar"),
    ("aspect", "Proporção (centro)"),
    ("margins", "Cortar bordas"),
    ("subject", "Proporção (centrada no assunto)"),
)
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
_BACKGROUND = (
    ("keep", "Manter o fundo"),
    ("transparent", "Remover: deixar transparente"),
    ("color", "Trocar por uma cor"),
)
_OPAQUE = (".jpg", ".jpeg", ".bmp", ".gif")  # não guardam o fundo transparente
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


def _checkered(picture: QPixmap) -> QPixmap:
    """A imagem sobre o quadriculado que indica transparência."""
    result, side = QPixmap(picture.size()), 10
    result.fill(QColor("#ffffff"))
    painter = QPainter(result)
    for top in range(0, result.height(), side):
        for left in range(top // side % 2 * side, result.width(), 2 * side):
            painter.fillRect(left, top, side, side, QColor("#c8c8c8"))
    painter.drawPixmap(0, 0, picture)
    painter.end()
    return result


class _Job:
    """Um trabalho em andamento: a thread escreve, e a tela lê de tempos em tempos."""

    def __init__(self, text: str, *, preview: bool = False) -> None:
        self.cancel = threading.Event()
        self.preview = preview
        self.notes: list[str] = []  # avisos do trabalho todo, não de uma imagem
        self.stage(text)

    def stage(self, text: str) -> None:
        self.text, self.done, self.total = text, 0, 0

    def advance(self, done: int, total: int) -> None:
        self.done, self.total = done, total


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
            if any(same_file(Path(chosen), original) for original in self.originals()):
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
        self.job: _Job | None = None  # só o atual; os abandonados terminam sozinhos
        self.logo: Path | None = None
        self.color = "#ffffff"
        self.background_color = "#ffffff"
        # Só na memória, das prévias para o lote: (modelo, caminho, data e tamanho) e a máscara.
        self._masks: dict[tuple, background.Mask] = {}
        self._originals: list[Path] = []  # entradas do artefato atual

        self._build_files()
        self._build_subject()
        self._build_crop()
        self._build_size()
        self._build_watermark()
        self._build_output()
        self.body.addStretch(1)
        self._timer = QTimer(self)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._tick)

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
        self.files.currentItemChanged.connect(self._other_image)
        card.body.addWidget(self.files)
        remove = button("Remover", "danger")
        remove.clicked.connect(self.remove_selected)
        clear = button("Limpar")
        clear.clicked.connect(self.clear_files)
        self.count = muted("Nenhuma imagem.")
        self.count.setWordWrap(False)
        card.body.addLayout(row(remove, clear, self.count))
        self.body.addWidget(card)

    def _build_subject(self) -> None:
        card = Card("Assunto e fundo (opcional)")
        form = QFormLayout()
        self.background = _combo(_BACKGROUND)
        self.background_button = button(f"Cor do fundo: {self.background_color}")
        self.background_button.clicked.connect(self.pick_background)
        self.model = _combo(
            (key, f"{model.label} ({format_bytes(model.file.size)})")
            for key, model in background.MODELS.items()
        )
        form.addRow("Fundo", self.background)
        form.addRow("Cor", row(self.background_button))
        form.addRow("Modelo", self.model)
        card.body.addLayout(form)
        card.body.addWidget(
            muted(
                "Serve para mudar o fundo e para o recorte centrado no assunto, escolhido em "
                "Recorte. O assunto é separado neste computador: nenhuma imagem é enviada. "
                "Cabelo fino, pelo, vidro e bordas podem sair imperfeitos; confira na prévia "
                "antes do lote."
            )
        )
        self.missing = StatusLabel()
        card.body.addWidget(self.missing)
        self.body.addWidget(card)
        self.model_cards = {key: self._model_card(m) for key, m in background.MODELS.items()}
        for model_card in self.model_cards.values():
            model_card.ready_changed.connect(self._sync)
            self.body.addWidget(model_card)
        fewest, most = sorted(background.GPU_FROM.values())
        self.gpu = GpuCard(
            self.ctx,
            f"Separa o fundo mais rápido em lotes (a partir de {fewest} imagens no modelo Melhor e "
            f"de {most} no Rápido); com menos, o processador termina antes.",
        )
        self.body.addWidget(self.gpu)
        self.background.currentIndexChanged.connect(self._subject_changed)
        self.model.currentIndexChanged.connect(self._subject_changed)

    def _model_card(self, model: background.Model) -> ModelCard:
        folder = self.ctx.models_dir
        card = ModelCard(
            self.ctx,
            ModelOffer(
                f"Modelo {model.label} para separar o assunto",
                model.file.size,
                "descrita abaixo",
                "github.com/danielgatis/rembg",
            ),
            is_ready=lambda: background.locate(folder, model) is not None,
            partial_bytes=lambda: downloaded_bytes(folder / model.id, (model.file,)),
            download=lambda progress, cancel: background.download(folder, model, progress, cancel),
            remove=lambda: background.remove(folder, model),
        )
        # Antes do botão de baixar, para ser lido antes do clique.
        notes = muted(
            f"{model.license} O autor recomenda conferir também a licença das fotos de treino "
            "(DUTS), cuja página não indica uma."
        )
        card.body.insertWidget(card.body.indexOf(card.details) + 1, notes)
        return card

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
        self.margin = _spin(0, 100, logic.Options().margin, " %")
        self.margin.setToolTip("Espaço em volta do assunto, em relação ao tamanho dele")
        form.addRow("Folga em volta", self.margin)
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
        self.format_note = StatusLabel()
        self.format.currentIndexChanged.connect(self._sync)
        form.addRow("Formato", self.format)
        form.addRow("Qualidade (JPEG/WEBP)", self.quality)
        card.body.addLayout(form)
        card.body.addWidget(self.format_note)
        self.preview_button = button("Pré-visualizar", icon="eye")
        self.preview_button.clicked.connect(self.show_preview)
        self.run_button = button("Processar todas", "primary")
        self.run_button.clicked.connect(self.process_all)
        self.save = _SafeSaveButton(self.ctx, lambda: self._originals)
        self.stop_button = button("Cancelar", icon="stop")
        self.stop_button.clicked.connect(self.cancel)
        self.stop_button.hide()
        card.body.addLayout(row(self.preview_button, self.run_button, self.stop_button, self.save))
        self.bar = QProgressBar()
        self.bar.setAccessibleName("Andamento do lote")
        self.bar.hide()
        card.body.addWidget(self.bar)
        self.status = StatusLabel()
        self.save.saved.connect(lambda path: self.status.show_message(f"Salvo em {path}", "ok"))
        card.body.addWidget(self.status)
        self.problems = QListWidget()
        self.problems.setAccessibleName("Imagens com erro ou aviso")
        self.problems.setWordWrap(True)
        self.problems.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.problems.setFixedHeight(110)
        self.problems.hide()
        card.body.addWidget(self.problems)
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
        self.aspect.setEnabled(crop in ("aspect", "subject"))
        self.margin.setEnabled(crop == "subject")
        for spin in self.margins:
            spin.setEnabled(crop == "margins")
        for spin in (self.width_px, self.height_px):
            spin.setEnabled(resize in ("fit", "exact"))
        self.percent.setEnabled(resize == "percent")
        self.upscale.setEnabled(resize == "fit")
        needs_mask = self.options().needs_mask
        self.background_button.setEnabled(self.background.currentData() == "color")
        self.model.setEnabled(needs_mask)
        for key, card in self.model_cards.items():
            card.setVisible(needs_mask and key == self.model.currentData())
        self.gpu.setVisible(needs_mask)
        if needs_mask:
            self.gpu.refresh()  # outra ferramenta pode ter instalado ou removido
        self.missing.show_message(self._missing_model() if needs_mask else "", "warn")
        self.format_note.show_message(
            "O fundo transparente não cabe em JPG, BMP nem GIF: o resultado vai sair em PNG."
            if self._becomes_png()
            else "",
            "warn",
        )

    def _missing_model(self) -> str:
        """O que falta para separar o assunto, ou vazio."""
        key = self.model.currentData()
        if self.model_cards[key].ready:
            return ""
        model = background.MODELS[key]
        return (
            f"Falta baixar o modelo {model.label} ({format_bytes(model.file.size)}), no cartão "
            f'"{self.model_cards[key].offer.title}". Nada é baixado sem o seu clique.'
        )

    def _becomes_png(self) -> bool:
        if self.background.currentData() != "transparent":
            return False
        chosen = self.format.currentData()
        return chosen == "jpg" or (
            chosen == "keep" and any(p.suffix.lower() in _OPAQUE for p in self.paths())
        )

    def _subject_changed(self, *_: Any) -> None:
        """A prévia mostrada já não vale para o que está escolhido."""
        if self.job and self.job.preview:
            self._abandon()
            self.status.clear()
        self.preview.hide()
        self._sync()

    def pick_background(self) -> None:
        color = QColorDialog.getColor(QColor(self.background_color), self, "Cor do fundo")
        if color.isValid():
            self.background_color = color.name()
            self.background_button.setText(f"Cor do fundo: {self.background_color}")
            self._subject_changed()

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
                item.setToolTip(plain_tip(str(path)))
                item.setData(Qt.ItemDataRole.UserRole, path)
                self.files.addItem(item)
                known.add(path)
        self._changed()

    def remove_selected(self) -> None:
        self.files.blockSignals(True)  # a imagem seguinte não foi escolhida pelo usuário
        for item in self.files.selectedItems():
            self.files.takeItem(self.files.row(item))
        self.files.blockSignals(False)
        self._changed()

    def clear_files(self) -> None:
        self.files.blockSignals(True)
        self.files.clear()
        self.files.blockSignals(False)
        self._changed()

    def _other_image(self, *_: Any) -> None:
        """Com a prévia do assunto aberta, escolher outra imagem mostra a prévia dela."""
        previewing = self.job.preview if self.job else not self.preview.isHidden()
        if previewing and self.options().needs_mask:
            self._abandon()
            self.preview.hide()
            self.show_preview()

    def _changed(self) -> None:
        total = self.files.count()
        if self.job and self.job.preview:
            self._abandon()
        self.count.setText(f"{total} imagem(ns)." if total else "Nenhuma imagem.")
        self.save.set_artifact(None)
        self.preview.hide()
        self._show_problems([])
        self.status.clear()
        known = set(self.paths())
        self._masks = {key: mask for key, mask in self._masks.items() if key[1] in known}
        self._sync()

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
            margin=self.margin.value(),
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
            format="png" if self._becomes_png() else self.format.currentData(),
            quality=self.quality.value(),
            background=(
                self.background_color
                if self.background.currentData() == "color"
                else self.background.currentData()
            ),
        )

    # -- execução -----------------------------------------------------------
    def _ready(self) -> tuple[list[Path], logic.Options] | None:
        paths, options = self.paths(), self.options()
        try:
            if not paths:
                raise logic.ImageError("Adicione pelo menos uma imagem.")
            options.validate()
            if options.needs_mask:
                self.model_cards[self.model.currentData()].refresh()
                if missing := self._missing_model():
                    raise logic.ImageError(missing)
        except logic.ImageError as error:
            self.status.show_message(str(error), "error")
            return None
        return paths, options

    def _busy(self, busy: bool) -> None:
        self.preview_button.setEnabled(not busy)
        self.run_button.setEnabled(not busy)
        self.stop_button.setVisible(busy)
        self.stop_button.setEnabled(busy)
        for card in self.model_cards.values():
            card.remove_button.setEnabled(not busy)
        self.gpu.allow(not busy)

    def _start(self, job: _Job, coroutine: Any, done: Callable[[Any], None]) -> None:
        def finished(result: Any) -> None:
            if self.job is not job:
                return
            if job.preview and job.cancel.is_set():
                failed(ProcessCancelled("Cancelado."))
                return
            self._end()
            done(result)

        def failed(error: Exception) -> None:
            if self.job is job:
                self._end()
                self._failed(error)

        self.job = job
        self._show_problems([])
        self._busy(True)
        self._tick()
        self._timer.start()
        self.task = self.ctx.run_async(coroutine, finished, failed)

    def _tick(self) -> None:
        job = self.job
        if job is None:
            return
        done, total = job.done, job.total
        self.bar.setVisible(total > 1)
        self.bar.setRange(0, max(1, total))
        self.bar.setValue(done)
        text = f"{job.text} {done} de {total}." if total > 1 else job.text
        if job.cancel.is_set():
            text = "Cancelando…"
        if self.status.text() != text:
            self.status.show_message(text, "busy")

    def _end(self) -> None:
        self.job = None
        self._timer.stop()
        self.bar.hide()
        self._busy(False)

    def cancel(self) -> None:
        if self.job:
            self.job.cancel.set()
            self.stop_button.setEnabled(False)
            self._tick()

    def _abandon(self) -> None:
        """Encerra o trabalho atual sem esperar: o que ele ainda responder é ignorado."""
        if self.job:
            self.job.cancel.set()
            self._end()

    def shutdown(self) -> None:
        self._abandon()
        for card in self.model_cards.values():
            card.shutdown()
        self.gpu.shutdown()
        self._masks.clear()

    def _show_problems(self, problems: list[str]) -> None:
        self.problems.clear()
        self.problems.addItems(problems)
        self.problems.setVisible(bool(problems))

    def _failed(self, error: Exception) -> None:
        if isinstance(error, ProcessCancelled):
            self.status.show_message("Cancelado. Nada foi gerado.")
            return
        message = str(error) if isinstance(error, logic.ImageError) else "Falha ao processar."
        if "corrompido" in message:  # o cartão só confere o tamanho: ele ainda o dá por pronto
            message += " Use Remover modelo e, depois, Baixar modelo."
        self.status.show_message(message, "error")

    def show_preview(self) -> None:
        ready = self._ready()
        if ready is None:
            return
        paths, options = ready
        selected = self.files.currentItem()
        path = selected.data(Qt.ItemDataRole.UserRole) if selected else paths[0]

        job = _Job("Processando prévia…", preview=True)
        separate = self._separator(job, options)

        def work() -> tuple[bytes, tuple[int, int], list[str]]:
            mask = separate([path]).get(path)
            warnings: list[str] = []
            data = logic.process(path, options, mask=mask, warn=warnings.append)[1]
            return *logic.describe(data), warnings

        def done(result: tuple[bytes, tuple[int, int], list[str]]) -> None:
            data, (width, height), warnings = result
            pixmap = QPixmap()
            pixmap.loadFromData(data, "PNG")
            if max(pixmap.width(), pixmap.height()) > PREVIEW_SIDE:
                pixmap = pixmap.scaled(
                    PREVIEW_SIDE,
                    PREVIEW_SIDE,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            self.preview.setPixmap(_checkered(pixmap))
            self.preview.show()
            self.status.show_message(
                f"Prévia de {path.name}: {width} x {height} px (nada foi gerado)."
            )
            self._show_problems(warnings)

        self._start(job, asyncio.to_thread(work), done)

    def _separator(
        self, job: _Job, options: logic.Options
    ) -> Callable[[list[Path]], dict[Path, background.Mask | str]]:
        """Função, para rodar em outra thread, que dá a máscara de cada imagem.

        Aproveita as das prévias e só guarda a da prévia: as de um lote grande pesam na memória.
        """
        if not options.needs_mask:
            return lambda paths: {}
        model, folder = background.MODELS[self.model.currentData()], self.ctx.models_dir
        stored, gpu = self._masks, self.gpu.chosen()

        def key(path: Path) -> tuple:
            try:
                found = path.stat()
            except OSError:
                return model.id, path, None
            return model.id, path, (found.st_mtime_ns, found.st_size)

        def separate(paths: list[Path]) -> dict[Path, background.Mask | str]:
            keys = {path: key(path) for path in paths}
            result = {path: stored[k] for path, k in keys.items() if k in stored}
            left = [path for path in paths if path not in result]
            if not left:
                return result
            text = job.text
            job.stage("Separando o assunto…")
            fresh = background.masks(
                left,
                model,
                folder,
                cancel=job.cancel,
                on_progress=job.advance,
                gpu=gpu,
                warn=job.notes.append,
            )
            job.stage(text)
            if job.preview:
                for path, mask in fresh.items():
                    if isinstance(mask, background.Mask):
                        stored[keys[path]] = mask
            return {**result, **fresh}

        return separate

    async def _run(self, job: _Job, paths: list[Path], options: logic.Options):
        separate = self._separator(job, options)

        def work(folder: Path) -> logic.BatchResult:
            masks = separate(paths)
            return logic.run_batch(
                paths, options, folder, job.advance, masks=masks, cancel=job.cancel
            )

        with self.ctx.files.temp_dir() as folder:
            result = await asyncio.to_thread(work, folder)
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
            self._originals = originals
            self.save.set_artifact(artifact)
            summary = f"{result.count} imagem(ns) pronta(s) (ainda não salvo)."
            self._show_problems([*result.errors, *result.warnings, *job.notes])
            if artifact is None:
                self.status.show_message(
                    "Nenhuma imagem pôde ser processada. Os motivos estão abaixo.", "error"
                )
            elif result.errors:
                self.status.show_message(
                    f"{summary} {len(result.errors)} com erro, na lista abaixo.", "warn"
                )
            elif result.warnings:
                self.status.show_message(
                    f"{summary} {len(result.warnings)} com aviso, na lista abaixo.", "warn"
                )
            else:
                self.status.show_message(summary, "ok")

        self.save.set_artifact(None)
        job = _Job(f"Processando {len(paths)} imagem(ns)…")
        self._start(job, self._run(job, paths, options), done)


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    raise SystemExit(
        run_page(ImageBatchPage, StandaloneContext("image_batch"), title="Imagens em lote")
    )
