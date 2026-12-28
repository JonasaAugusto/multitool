"""Tela do conversor e compactador."""

from __future__ import annotations

import asyncio
import multiprocessing
import threading
from dataclasses import replace
from pathlib import Path
from typing import Any

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QProgressBar

from featherbox_kit.qt.hardware_option import HardwareOption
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

from . import formats, logic, media

_MODES = (("converter", "Converter"), ("compactar", "Compactar (reduzir o tamanho)"))
_QUALITIES = (("alta", "Alta (arquivo maior)"), ("media", "Média"), ("baixa", "Baixa (menor)"))
_SIDES = ((0, "Manter"), (3840, "3840 px"), (1920, "1920 px"), (1280, "1280 px"), (854, "854 px"))
_NAMES = {
    formats.AUDIO: "áudio",
    formats.VIDEO: "vídeo",
    formats.IMAGE: "imagem",
    formats.DOCUMENT: "documento",
}
_DEFAULT_TARGET = {
    formats.AUDIO: "mp3",
    formats.VIDEO: "mp4",
    formats.IMAGE: "jpg",
    formats.DOCUMENT: "pdf",
}


def _combo(options) -> QComboBox:
    combo = QComboBox()
    for value, label in options:
        combo.addItem(label, value)
    return combo


def _label(term: str) -> str:
    return _NAMES.get(term, term.upper())


class ConverterPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.sources: list[Path] = []
        self.origin = ""  # categoria ou extensão pré-configurada pela busca
        self.preferred = ""  # destino que o usuário (ou a busca) pediu
        self.task: asyncio.Task | None = None
        self._cancel = threading.Event()
        self._status = logic.Status()

        entry = Card("Arquivos")
        self.preset = StatusLabel()
        entry.body.addWidget(self.preset)
        self.drop = FileDropArea(
            "Arraste arquivos aqui ou clique para escolher (áudio, vídeo, imagem, "
            "DOCX, TXT, MD, PDF)",
            formats.all_inputs(),
            multiple=True,
        )
        self.drop.files_selected.connect(self.set_sources)
        entry.body.addWidget(self.drop)
        self.files_label = muted("Nenhum arquivo escolhido.")
        entry.body.addWidget(self.files_label)
        self.clear_button = button("Limpar seleção")
        self.clear_button.clicked.connect(lambda: self.set_sources([]))
        entry.body.addLayout(row(self.clear_button))
        self.body.addWidget(entry)

        options = Card("Conversão")
        form = QFormLayout()
        self.mode = _combo(_MODES)
        self.target = QComboBox()
        self.quality = _combo(_QUALITIES)
        self.quality.setCurrentIndex(1)
        self.side = _combo(_SIDES)
        self.merge = QCheckBox("Juntar as imagens num único PDF")
        self.merge.setChecked(True)
        form.addRow("Modo", self.mode)
        form.addRow("Formato de saída", self.target)
        form.addRow("Qualidade", self.quality)
        form.addRow("Resolução máxima (lado maior)", self.side)
        form.addRow("", self.merge)
        self.gpu = HardwareOption(ctx)
        form.addRow("", self.gpu)
        options.body.addLayout(form)
        self.mode.currentIndexChanged.connect(lambda _: self._refresh())
        self.target.activated.connect(self._target_chosen)
        self.hint = muted("")
        options.body.addWidget(self.hint)
        self.run_button = button("Converter", "primary", "refresh")
        self.run_button.clicked.connect(self.start)
        self.cancel_button = button("Cancelar", icon="stop")
        self.cancel_button.clicked.connect(self.cancel)
        options.body.addLayout(row(self.run_button, self.cancel_button))
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.hide()
        options.body.addWidget(self.bar)
        self.status = StatusLabel()
        options.body.addWidget(self.status)
        self.body.addWidget(options)

        output = Card("Resultado")
        self.result_label = muted("Nada convertido ainda.")
        output.body.addWidget(self.result_label)
        self.save_button = SaveButton(ctx)
        self.save_button.saved.connect(
            lambda path: self.status.show_message(f"Salvo em {path}", "ok")
        )
        output.body.addLayout(row(self.save_button))
        output.body.addWidget(muted(ctx.unsaved_note))
        self.body.addWidget(output)
        self.body.addStretch(1)

        self._timer = QTimer(self)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._poll)
        self._refresh()

    # -- pré-configuração -----------------------------------------------------
    def apply_params(self, params: dict[str, Any]) -> None:
        origin = formats.normalize_term(params.get("origem"))
        target = formats.normalize_term(params.get("destino"))
        mode = self.mode.findData(params.get("modo"))
        quality = self.quality.findData(params.get("qualidade"))
        target = _DEFAULT_TARGET.get(target, target)
        if origin == "zip":
            origin = ""
        if self._busy():
            return
        if "origem" in params or "destino" in params:
            self.origin, self.preferred = origin, target
            self.drop.extensions = tuple(f".{e}" for e in formats.extensions_for(origin))
            wanted = formats.extensions_for(origin)
            if any(s.suffix.lower().lstrip(".") not in wanted for s in self.sources):
                self.sources = []
        if mode >= 0:
            self.mode.setCurrentIndex(mode)
        if quality >= 0:
            self.quality.setCurrentIndex(quality)
        self._refresh()

    def set_sources(self, paths: list[Path]) -> None:
        if self._busy():
            return
        self.sources = [Path(p) for p in paths]
        self.status.clear()
        self._refresh()

    def _target_chosen(self, _: int) -> None:
        self.preferred = self.target.currentData() or ""
        self._refresh()

    # -- estado da tela -------------------------------------------------------
    def _available(self) -> tuple[str, ...]:
        mode = self.mode.currentData()
        if self.sources:
            return formats.common_targets([formats.extension(s) for s in self.sources], mode)
        if not self.origin:
            if mode == "converter":
                return formats.ALL_TARGETS[:-1]
            return (
                "mp3",
                "opus",
                "ogg",
                "m4a",
                "mp4",
                "webm",
                "webp",
                "jpg",
                "png",
                "pdf",
                "docx",
                "zip",
            )
        extensions = formats.INPUTS.get(self.origin, (self.origin,))
        found = [t for e in extensions for t in formats.targets_for(e, mode)]
        return tuple(dict.fromkeys(found))

    def _refresh(self) -> None:
        mode = self.mode.currentData()
        available = self._available()
        self.target.blockSignals(True)
        self.target.clear()
        for value in available:
            self.target.addItem(value.upper(), value)
        index = self.target.findData(self.preferred)
        self.target.setCurrentIndex(index if index >= 0 else (0 if available else -1))
        self.target.blockSignals(False)

        if self.origin or self.preferred:
            parts = _label(self.origin) if self.origin else "arquivo"
            goal = f" → {self.preferred.upper()}" if self.preferred else ""
            waiting = "" if self.sources else " Solte o arquivo para continuar."
            self.preset.show_message(f"Configurado: {parts}{goal}.{waiting}")
        else:
            self.preset.clear()
        self._describe_files()

        hints = []
        if self.sources and not available:
            hints.append("Os arquivos escolhidos não têm um formato de saída em comum.")
        elif self.sources and self.preferred and self.target.currentData() != self.preferred:
            hints.append(f"{self.preferred.upper()} não está disponível para estes arquivos.")
        job = self._job()
        if job and logic.needs_ffmpeg(job) and not media.find_program("ffmpeg"):
            hints.append(
                f"Áudio e vídeo precisam do ffmpeg. Instale no terminal: {media.INSTALL_FFMPEG}"
            )
        extensions = {formats.extension(s) for s in self.sources}
        documents = extensions & set(formats.INPUTS[formats.DOCUMENT])
        if mode == "converter" and documents:
            hints.append("Documentos: o texto e a estrutura são convertidos, não o leiaute.")
        self.hint.setText("\n".join(hints))
        self.hint.setVisible(bool(hints))
        self.run_button.setText("Compactar" if mode == "compactar" else "Converter")
        self.merge.setVisible(bool(job) and logic.merges(self._job(merge=True)))
        on_gpu = bool(job) and logic.encodes_h264(job)
        self.gpu.setVisible(on_gpu)
        if on_gpu:
            self.gpu.check()
        self._update_buttons()

    def _describe_files(self) -> None:
        if not self.sources:
            self.files_label.setText("Nenhum arquivo escolhido.")
            return
        names = [s.name for s in self.sources[:8]]
        if len(self.sources) > 8:
            names.append(f"… e mais {len(self.sources) - 8}")
        size = sum(s.stat().st_size for s in self.sources if s.is_file())
        self.files_label.setText(
            f"{len(self.sources)} arquivo(s), {logic.human(size)}:\n" + "\n".join(names)
        )

    def _job(self, merge: bool | None = None) -> logic.Job | None:
        target = self.target.currentData()
        if not self.sources or not target:
            return None
        job = logic.Job(
            tuple(self.sources),
            target,
            mode=self.mode.currentData(),
            quality=self.quality.currentData(),
            max_side=self.side.currentData(),
            merge=self.merge.isChecked() if merge is None else merge,
        )
        # A placa de vídeo só entra se a pessoa marcou, o teste passou e há vídeo em H.264.
        return replace(job, gpu=self.gpu.chosen() and logic.encodes_h264(job))

    def _busy(self) -> bool:
        return self.task is not None and not self.task.done()

    def _update_buttons(self) -> None:
        busy = self._busy()
        self.run_button.setEnabled(self._job() is not None and not busy)
        self.cancel_button.setVisible(busy)
        self.clear_button.setEnabled(bool(self.sources) and not busy)
        for widget in (self.drop, self.mode, self.target, self.quality, self.side, self.merge):
            widget.setEnabled(not busy)
        self.gpu.allow(not busy)

    # -- execução -------------------------------------------------------------
    def start(self) -> None:
        job = self._job()
        if job is None or self._busy():
            self.status.show_message("Escolha os arquivos e o formato de saída.", "warn")
            return
        try:
            logic.validate(job)
        except (logic.ConversionError, OSError) as error:
            self.status.show_message(str(error), "error")
            return
        self._cancel = threading.Event()
        self._status = logic.Status()
        self.save_button.set_artifact(None)
        self.result_label.setText("Processando…")
        self.bar.setValue(0)
        # Sem medida de andamento nas conversões feitas em Python: barra indeterminada.
        self.bar.setRange(0, 1000 if logic.needs_ffmpeg(job) or len(job.sources) > 1 else 0)
        self.bar.show()
        self.status.show_message("Processando…", "busy")
        self.ctx.set_signal("busy", "Convertendo arquivos")
        self.task = self.ctx.run_async(
            self._convert(job, self._cancel, self._status), self._done, self._failed
        )
        self._timer.start()
        self._update_buttons()

    async def _convert(self, job: logic.Job, cancel: threading.Event, status: logic.Status):
        with self.ctx.files.temp_dir() as folder:
            outcome = await asyncio.to_thread(logic.run, job, folder, cancel=cancel, status=status)
            artifact = self.ctx.files.adopt(outcome.path, outcome.name)
        return artifact, outcome

    def cancel(self) -> None:
        self._cancel.set()
        self.status.show_message("Cancelando…", "busy")

    def _poll(self) -> None:
        if not self._busy():
            self._timer.stop()
            return
        if self._cancel.is_set():
            return
        self.bar.setValue(int(self._status.fraction * 1000))
        if self._status.stage:
            percent = f" {self._status.fraction:.0%}" if self._status.fraction else ""
            self.status.show_message(f"{self._status.stage}{percent}", "busy")

    def _end(self) -> None:
        self.task = None
        self._timer.stop()
        self.bar.hide()
        self.ctx.clear_signal()
        self._update_buttons()

    def _done(self, result) -> None:
        artifact, outcome = result
        self._end()
        self.save_button.set_artifact(artifact)
        text = f"{outcome.name}\n{logic.summary(outcome)}"
        if outcome.notes:
            text += "\n" + "\n".join(outcome.notes)
        self.result_label.setText(text)
        self.status.show_message("Pronto (ainda não salvo).", "ok")

    def _failed(self, error: Exception) -> None:
        self._end()
        self.result_label.setText("Nada convertido.")
        if isinstance(error, logic.Cancelled):
            self.status.show_message("Cancelado.")
        else:
            self.status.show_message(str(error), "error")

    def shutdown(self) -> None:
        self._cancel.set()
        self._timer.stop()


if __name__ == "__main__":  # python -m conversor.ui
    multiprocessing.freeze_support()
    from featherbox_kit.qt.host import StandaloneContext, run_page

    context = StandaloneContext("conversor")
    raise SystemExit(run_page(ConverterPage, context, title="Conversor e compactador"))
