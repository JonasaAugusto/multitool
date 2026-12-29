"""Tela da ampliação de imagem."""

from __future__ import annotations

import asyncio
import logging
import math
import multiprocessing
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QRadioButton,
)

from featherbox_kit.download import ModelError
from featherbox_kit.files import FileError
from featherbox_kit.qt.gpu_card import GpuCard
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

from . import images, logic
from .compare_card import CompareCard
from .model_card import MODEL_NAMES, ModelCard

_log = logging.getLogger(__name__)
_EXTENSIONS = ("png", "jpg", "jpeg", "webp", "bmp", "tif", "tiff")
_FORMATS = (("png", "PNG (sem perda)"), ("jpg", "JPEG"), ("webp", "WebP"))
_QUALITIES = {
    "rapido": "Rápida (recomendada)",
    "maximo": "Qualidade máxima (lento): leva muitas vezes mais tempo que a rápida",
}
_NO_IMAGE = "Nenhuma imagem escolhida. A original nunca é alterada."


def _explain(error: Exception) -> str:
    """Mensagem para o usuário; de um erro inesperado, só o tipo vai para o log."""
    if isinstance(error, logic.UpscaleError | ModelError | FileError):
        return str(error)
    _log.error("Falha inesperada na ampliação: %s", type(error).__name__)
    if isinstance(error, OSError):
        return "Não foi possível ler ou gravar o arquivo. Confira o espaço em disco."
    return "Erro inesperado. Tente de novo."


def about(seconds: float) -> str:
    """Tempo arredondado para cima: é uma estimativa, e não deve parecer exata."""
    if seconds < 90:
        return f"cerca de {max(5, math.ceil(seconds / 5) * 5)} s"
    return f"cerca de {math.ceil(seconds / 60)} min"


@dataclass(eq=False)
class _Job:
    source: Path
    options: logic.Options
    name: str
    gpu: Path | None = None
    status: logic.Status = field(default_factory=logic.Status)
    cancel: threading.Event = field(default_factory=threading.Event)
    started: float = field(default_factory=time.monotonic)


class UpscalePage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.source: Path | None = None
        self.info: logic.ImageInfo | None = None
        self.job: _Job | None = None  # a ampliação que interessa; as abandonadas só terminam
        self.task: asyncio.Task | None = None
        self._reading: object | None = None

        self._build_image()
        self.models = ModelCard(ctx)
        self.models.changed.connect(self._update)
        self.body.addWidget(self.models)
        self.gpu = GpuCard(
            ctx,
            "Nas medidas, ampliou de 5 a 25 vezes mais rápido que o processador; numa imagem "
            "muito pequena, não há ganho.",
        )
        self.body.addWidget(self.gpu)
        self._build_run()
        self._build_result()
        self.body.addStretch(1)

        self._timer = QTimer(self)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._tick)
        self._update()

    # -- montagem -------------------------------------------------------------
    def _build_image(self) -> None:
        card = Card("Imagem")
        self.drop = FileDropArea("Arraste uma imagem aqui ou clique para escolher", _EXTENSIONS)
        self.drop.files_selected.connect(lambda paths: self.open_image(paths[0]))
        self.file_label = muted(_NO_IMAGE)
        self.image_status = StatusLabel()
        self.image_notes = muted("")
        self.image_notes.hide()
        for widget in (self.drop, self.file_label, self.image_status, self.image_notes):
            card.body.addWidget(widget)

        card.body.addWidget(QLabel("Tamanho final"))
        self.factors = {factor: QRadioButton() for factor in logic.FACTORS}
        self.size_reason = muted("")
        self.size_reason.hide()
        self._add_options(card, self.factors)
        card.body.addWidget(self.size_reason)
        card.body.addWidget(QLabel("Qualidade"))
        self.qualities = {name: QRadioButton(text) for name, text in _QUALITIES.items()}
        self._add_options(card, self.qualities)

        self.format = QComboBox()
        for extension, label in _FORMATS:
            self.format.addItem(label, extension)
        self.format.currentIndexChanged.connect(self._update)
        label = QLabel("Formato")
        label.setBuddy(self.format)
        card.body.addLayout(row(label, self.format))
        self.body.addWidget(card)

    def _add_options(self, card: Card, options: dict[Any, QRadioButton]) -> None:
        group = QButtonGroup(self)
        for option in options.values():
            group.addButton(option)
            card.body.addWidget(option)
        next(iter(options.values())).setChecked(True)
        group.buttonToggled.connect(lambda _, checked: self._update() if checked else None)

    def _build_run(self) -> None:
        card = Card("Ampliar")
        self.warning = StatusLabel()
        self.warning.show_message(logic.WARNING, "warn")
        self.run_button = button("Ampliar", "primary", "play")
        self.run_button.clicked.connect(self.start)
        self.cancel_button = button("Cancelar", icon="stop")
        self.cancel_button.clicked.connect(self.cancel)
        self.hint = muted("")  # por que o botão está desligado
        self.bar = QProgressBar()
        self.bar.setAccessibleName("Andamento da ampliação")
        self.bar.hide()
        self.status = StatusLabel()
        card.body.addWidget(self.warning)
        card.body.addLayout(row(self.run_button, self.cancel_button))
        for widget in (self.hint, self.bar, self.status):
            card.body.addWidget(widget)
        self.body.addWidget(card)

    def _build_result(self) -> None:
        self.compare = CompareCard(self.ctx)
        self.compare.busy_changed.connect(self._comparing)
        self.compare.hide()
        self.body.addWidget(self.compare)
        self.save_card = Card("Salvar")
        self.save_button = SaveButton(self.ctx)
        self.save_button.saved.connect(self._saved)
        line = QHBoxLayout()
        line.addWidget(self.save_button)
        line.addWidget(muted(self.ctx.unsaved_note), 1)
        self.save_card.body.addLayout(line)
        self.save_card.hide()
        self.body.addWidget(self.save_card)

    # -- imagem ---------------------------------------------------------------
    def apply_params(self, params: dict[str, Any]) -> None:
        option = self.factors.get({"2": 2, "4": 4}.get(str(params.get("fator"))))
        if option is not None and option.isEnabled() and self.job is None:
            option.setChecked(True)

    def open_image(self, path: Path) -> None:
        """Troca a imagem: cancela o trabalho em andamento e descarta o resultado anterior."""
        self._abandon()
        self._discard_result()
        self.status.clear()
        self.source, self.info = None, None
        self.image_notes.hide()
        self.file_label.setText(Path(path).name)
        self.image_status.show_message("Lendo a imagem…", "busy")
        reading = self._reading = object()

        def done(info: logic.ImageInfo) -> None:
            if self._reading is reading:
                self._reading = None
                self._show_image(Path(path), info)

        def failed(error: Exception) -> None:
            if self._reading is reading:
                self._reading = None
                self.image_status.show_message(_explain(error), "error")
                self._update()

        self.ctx.run_async(asyncio.to_thread(logic.inspect, Path(path)), done, failed)
        self._update()

    def _show_image(self, path: Path, info: logic.ImageInfo) -> None:
        self.source, self.info = path, info
        self.file_label.setText(f"{path.name}\n{info.width} x {info.height} pixels, {info.format}.")
        hdr = images.NOTE_HDR in info.notes
        self.image_status.show_message(images.NOTE_HDR if hdr else "", "warn")
        others = [note for note in info.notes if note != images.NOTE_HDR]
        self.image_notes.setText("\n".join(others))
        self.image_notes.setVisible(bool(others))
        if self._size_problem(self._factor()):
            self.factors[2].setChecked(True)
        wanted = {"JPEG": "jpg", "WEBP": "webp"}.get(info.format, "png")
        self.format.setCurrentIndex(self.format.findData(wanted))
        self._update()

    # -- opções ---------------------------------------------------------------
    def _factor(self) -> int:
        return next(factor for factor, option in self.factors.items() if option.isChecked())

    def _quality(self) -> str:
        return next(name for name, option in self.qualities.items() if option.isChecked())

    def _size_problem(self, factor: int) -> str:
        if self.info is None:
            return ""
        try:
            logic.output_size(self.info, logic.Options(factor))
        except logic.UpscaleError as error:
            return str(error)
        return ""

    def _problem(self) -> str:
        """Por que ainda não dá para ampliar; vazio se der."""
        if self.info is None:
            return "Lendo a imagem…" if self._reading else "Escolha uma imagem para começar."
        options = logic.Options(self._factor(), self._quality())
        try:
            size = logic.output_size(self.info, options)
            images.check_output(
                Path(f"imagem.{self.format.currentData()}"), *size, alpha=self.info.alpha
            )
        except logic.UpscaleError as error:
            return str(error)
        if not self.models.has(options.quality):
            return f"Para ampliar, baixe o {MODEL_NAMES[options.quality]}, no cartão Modelos."
        return ""

    def _update(self) -> None:
        busy = self.job is not None
        reasons = []
        for factor, option in self.factors.items():
            text = f"{factor} vezes"
            problem = self._size_problem(factor)
            if self.info and not problem:
                text += f": {self.info.width * factor} x {self.info.height * factor} pixels"
            elif problem:
                reasons.append(f"{factor} vezes: {problem}")
            option.setText(text)
            option.setEnabled(not busy and not problem)
        self.size_reason.setText("\n".join(reasons))
        self.size_reason.setVisible(bool(reasons))
        for widget in (*self.qualities.values(), self.format):
            widget.setEnabled(not busy)
        problem = "" if busy else self._problem()
        self.hint.setText(problem)
        self.hint.setVisible(bool(problem))
        self.run_button.setEnabled(not busy and not problem)
        self.cancel_button.setVisible(busy)
        if busy:
            self.ctx.set_signal("busy", "Ampliando imagem")
        elif self.models.downloading:
            self.ctx.set_signal("busy", "Baixando modelo de ampliação")
        else:
            self.ctx.clear_signal()

    def on_show(self) -> None:
        self.models.refresh()
        self.gpu.refresh()
        self._update()

    # -- ampliação ------------------------------------------------------------
    def start(self) -> None:
        if self.job is not None or self.source is None or self._problem():
            return
        problem = logic.memory_problem()
        if problem:
            self.status.show_message(problem, "warn")
            return
        self._discard_result()
        options = logic.Options(self._factor(), self._quality())
        name = f"{self.source.stem}-{options.factor}x.{self.format.currentData()}"
        job = self.job = _Job(self.source, options, name, self.gpu.chosen())
        self.bar.setRange(0, 0)
        self.bar.show()
        self.models.set_in_use(options.quality)
        self.gpu.allow(False)
        self.task = self.ctx.run_async(
            self._work(job),
            lambda found: self._done(job, *found),
            lambda error: self._failed(job, error),
        )
        self._timer.start()
        self._tick()
        self._update()
        # O botão de ampliar desliga: sem isto, o foco iria para um de remover modelo.
        self.cancel_button.setFocus()

    async def _work(self, job: _Job):
        with self.ctx.files.temp_dir() as folder:
            partial = folder / job.name
            running = asyncio.ensure_future(
                asyncio.to_thread(
                    logic.enlarge,
                    job.source,
                    partial,
                    job.options,
                    self.ctx.models_dir,
                    status=job.status,
                    cancel=job.cancel,
                    gpu=job.gpu,
                )
            )
            try:
                result = await asyncio.shield(running)
            except asyncio.CancelledError:
                # O processo do modelo precisa terminar antes de a pasta ser apagada.
                job.cancel.set()
                await asyncio.wait([running])
                if not running.cancelled():
                    running.exception()
                raise
            if job.cancel.is_set():
                raise logic.Cancelled("Ampliação cancelada.")
            return result, self.ctx.files.adopt(partial, job.name)

    def cancel(self) -> None:
        if self.job is not None:
            self.job.cancel.set()
            self.status.show_message("Cancelando…", "busy")

    def _abandon(self) -> None:
        """Cancela sem esperar: o que vier desse trabalho será descartado."""
        if self.job is not None:
            self.job.cancel.set()
            self._end()

    def _end(self) -> None:
        self.job, self.task = None, None
        self._timer.stop()
        self.bar.hide()
        self.models.set_in_use("")
        self.gpu.allow(True)
        focused = self.cancel_button.hasFocus()
        self._update()
        if focused:
            self.run_button.setFocus()

    def _done(self, job: _Job, result: logic.Result, artifact: Any) -> None:
        if self.job is not job or job.cancel.is_set():
            self._discard(artifact)
            if self.job is job:
                self._failed(job, logic.Cancelled("Ampliação cancelada."))
            return
        self._end()
        took = time.monotonic() - job.started
        spent = f"{math.ceil(took)} s" if took < 90 else f"{round(took / 60)} min"
        known = self.info.notes if self.info else ()
        new = [note for note in result.notes if note not in known]
        size = f"{result.width} x {result.height} pixels"
        if result.gpu:
            spent += ", na placa de vídeo"
        self.status.show_message(
            "\n".join([f"Pronto: {size}, em {spent}. Ainda não salvo.", *new]), "ok"
        )
        self.save_button.set_artifact(artifact)
        self.save_card.show()
        self.compare.show()
        self.compare.show_files(job.source, artifact.path)
        self.ctx.notify("Aumentar resolução", "A imagem ampliada está pronta.")

    def _failed(self, job: _Job, error: Exception) -> None:
        if self.job is not job:
            return
        self._end()
        if isinstance(error, logic.Cancelled):
            self.status.show_message("Ampliação cancelada. Nada foi gerado.")
        else:
            self.status.show_message(_explain(error), "error")

    def _tick(self) -> None:
        job = self.job
        if job is None or job.cancel.is_set():
            return
        status = job.status
        elapsed = f"{int(time.monotonic() - job.started)} s até agora"
        if status.fraction <= 0 or status.fraction >= 1:
            self.bar.setRange(0, 0)
            waiting = status.stage == "Ampliando…"
            extra = (
                " Tempo restante: calculando, pela velocidade deste computador" if waiting else ""
            )
            self.status.show_message(f"{status.stage or 'Preparando…'}{extra} ({elapsed}).", "busy")
            return
        self.bar.setRange(0, 1000)
        self.bar.setValue(round(status.fraction * 100) * 10)
        left = f" Falta {about(status.remaining)}" if status.remaining is not None else ""
        self.status.show_message(
            f"{status.stage} {status.fraction:.0%}.{left} ({elapsed}).", "busy"
        )

    # -- resultado ------------------------------------------------------------
    def _comparing(self, busy: bool) -> None:
        # No Windows, um arquivo aberto pela comparação não poderia ser movido nem apagado.
        self.save_button.setEnabled(not busy and self.save_button.artifact is not None)

    def _saved(self, path: Path) -> None:
        self.status.show_message(f"Salvo em {path}", "ok")

    def _discard_result(self) -> None:
        artifact = self.save_button.artifact
        looking = self.compare.task
        self.compare.clear()
        self.compare.hide()
        self.save_card.hide()
        self.save_button.set_artifact(None)
        if artifact is None:
            return
        if looking is None:
            self._discard(artifact)
        else:
            looking.add_done_callback(lambda _: self._discard(artifact))

    def _discard(self, artifact: Any) -> None:
        try:
            if self.ctx.files.get(artifact.id).is_pending:
                self.ctx.files.discard(artifact.id)
        except FileError:
            pass  # já apagado por fora da tela

    def shutdown(self) -> None:
        if self.job is not None:
            self.job.cancel.set()
        self._timer.stop()
        self.models.shutdown()
        self.gpu.shutdown()
        self.compare.shutdown()


if __name__ == "__main__":  # python -m ampliar_imagem.ui
    multiprocessing.freeze_support()
    from featherbox_kit.qt.host import StandaloneContext, run_page

    context = StandaloneContext("ampliar_imagem", models_dir=logic.default_models_dir())
    raise SystemExit(run_page(UpscalePage, context, title="Aumentar resolução"))
