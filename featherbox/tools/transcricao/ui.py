"""Tela da transcrição de áudio e vídeo."""

from __future__ import annotations

import asyncio
import multiprocessing
import shutil
import threading
from pathlib import Path
from typing import Any

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QComboBox, QFormLayout, QPlainTextEdit, QProgressBar

from featherbox_kit.download import (
    DownloadCancelled,
    Progress,
    downloaded_bytes,
    format_bytes,
    total_size,
)
from featherbox_kit.files import FileError
from featherbox_kit.handoff import FileOffer, HandoffError
from featherbox_kit.qt.widgets import (
    Card,
    FileDropArea,
    SaveButton,
    StatusLabel,
    ToolPage,
    button,
    dialogs,
    muted,
    row,
)
from featherbox_kit.transcription import audio, cuda, model, system

from . import logic

_POLL_MS = 300
_DEVICES = (("auto", "Automático"), ("cuda", "GPU NVIDIA"), ("cpu", "CPU"))
_TASKS = (("transcrever", "Transcrever no idioma falado"), ("traduzir", "Traduzir para inglês"))
_FORMATS = (("txt", "Texto (.txt)"), ("srt", "Legenda SubRip (.srt)"), ("vtt", "WebVTT (.vtt)"))


def _combo(options) -> QComboBox:
    combo = QComboBox()
    for value, label in options:
        combo.addItem(label, value)
    return combo


def _bar() -> QProgressBar:
    bar = QProgressBar()
    bar.setRange(0, 1000)
    bar.hide()
    return bar


class TranscriptionPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.source: Path | None = None
        self.source_name = ""
        self.result: logic.Result | None = None
        self.result_stem = "transcricao"
        self.task: asyncio.Task | None = None
        self.download_task: asyncio.Task | None = None
        self._cancel = threading.Event()
        self._download_cancel = threading.Event()
        self._status = logic.Status()
        self._progress = Progress()
        self._shown_segments = 0
        self._probed = False
        self._gpu: system.Gpu | None = None
        self._libraries = False
        self._downloading = "modelo"

        card = Card("Modelo Whisper large-v3")
        self.model_status = StatusLabel()
        self.environment = muted("")
        card.body.addWidget(self.model_status)
        card.body.addWidget(self.environment)
        size = format_bytes(total_size(model.FILES))
        self.download_button = button(f"Baixar modelo ({size})", "primary", "cloud")
        self.download_button.clicked.connect(self.start_download)
        self.stop_download_button = button("Interromper download")
        self.stop_download_button.clicked.connect(self._stop_download)
        self.remove_button = button("Remover modelo", "danger")
        self.remove_button.clicked.connect(self.remove_model)
        self.recheck_button = button("Verificar de novo", icon="refresh")
        self.recheck_button.clicked.connect(self.refresh_environment)
        card.body.addLayout(
            row(
                self.download_button,
                self.stop_download_button,
                self.remove_button,
                self.recheck_button,
            )
        )
        self.download_bar = _bar()
        card.body.addWidget(self.download_bar)
        self.download_message = StatusLabel()
        card.body.addWidget(self.download_message)
        card.body.addWidget(
            muted(
                f"Baixado uma única vez de huggingface.co/{model.REPOSITORY} (licença MIT) quando "
                "você clicar. Depois disso, tudo roda sem internet."
            )
        )
        self.body.addWidget(card)

        self.gpu_card = Card("Aceleração por GPU NVIDIA (opcional)")
        self.gpu_status = StatusLabel()
        self.gpu_card.body.addWidget(self.gpu_status)
        size = format_bytes(cuda.WHEEL.size)
        self.install_gpu_button = button(f"Instalar bibliotecas NVIDIA ({size})", icon="cloud")
        self.install_gpu_button.clicked.connect(self.install_gpu)
        self.remove_gpu_button = button("Remover bibliotecas NVIDIA", "danger")
        self.remove_gpu_button.clicked.connect(self.remove_gpu)
        self.stop_gpu_button = button("Parar download", icon="stop")
        self.stop_gpu_button.clicked.connect(self._stop_download)
        self.gpu_card.body.addLayout(
            row(self.install_gpu_button, self.stop_gpu_button, self.remove_gpu_button)
        )
        self.gpu_bar = _bar()
        self.gpu_card.body.addWidget(self.gpu_bar)
        self.gpu_message = StatusLabel()
        self.gpu_card.body.addWidget(self.gpu_message)
        self.gpu_card.body.addWidget(
            muted(
                "Software proprietário da NVIDIA, com licença própria: não faz parte do "
                "Featherbox. Sem ele, a transcrição funciona na CPU, bem mais devagar."
            )
        )
        self.gpu_card.hide()
        self.body.addWidget(self.gpu_card)

        entry = Card("Arquivo")
        self.drop = FileDropArea(
            "Arraste um áudio ou vídeo aqui, ou clique para escolher", audio.EXTENSIONS
        )
        self.drop.files_selected.connect(lambda paths: self.set_source(paths[0]))
        entry.body.addWidget(self.drop)
        self.file_label = muted("Nenhum arquivo escolhido.")
        entry.body.addWidget(self.file_label)
        form = QFormLayout()
        self.language = _combo(logic.LANGUAGES)
        self.mode = _combo(_TASKS)
        self.device = _combo(_DEVICES)
        self.format = _combo(_FORMATS)
        self.format.currentIndexChanged.connect(self._format_changed)
        form.addRow("Idioma", self.language)
        form.addRow("Tarefa", self.mode)
        form.addRow("Processar em", self.device)
        form.addRow("Formato", self.format)
        entry.body.addLayout(form)
        self.run_button = button("Transcrever", "primary", "play")
        self.run_button.clicked.connect(self.start)
        self.cancel_button = button("Cancelar", icon="stop")
        self.cancel_button.clicked.connect(self.cancel)
        entry.body.addLayout(row(self.run_button, self.cancel_button))
        self.bar = _bar()
        entry.body.addWidget(self.bar)
        self.status = StatusLabel()
        entry.body.addWidget(self.status)
        self.body.addWidget(entry)

        output = Card("Resultado")
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setPlaceholderText("O texto aparece aqui durante a transcrição.")
        self.preview.setMinimumHeight(220)
        output.body.addWidget(self.preview)
        self.save_button = SaveButton(ctx)
        self.save_button.saved.connect(
            lambda path: self.status.show_message(f"Salvo em {path}", "ok")
        )
        self.save_button.saved.connect(lambda _: self._update_buttons())
        self.discard_button = button("Descartar", icon="trash")
        self.discard_button.clicked.connect(self.discard_result)
        output.body.addLayout(row(self.save_button, self.discard_button))
        output.body.addWidget(muted(ctx.unsaved_note))
        self.body.addWidget(output)
        self.body.addStretch(1)

        self._timer = QTimer(self)
        self._timer.setInterval(_POLL_MS)
        self._timer.timeout.connect(self._poll)
        self.refresh_model()
        self._update_buttons()

    # -- ambiente e modelo ----------------------------------------------------
    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._probed:
            self._probed = True
            QTimer.singleShot(0, self.refresh_environment)

    def on_show(self) -> None:
        self.refresh_model()
        self._update_buttons()

    def apply_params(self, params: dict[str, Any]) -> None:
        for key, combo in (
            ("idioma", self.language),
            ("formato", self.format),
            ("tarefa", self.mode),
        ):
            index = combo.findData(params.get(key))
            if index >= 0:
                combo.setCurrentIndex(index)

    def refresh_model(self) -> None:
        found = model.locate(self.ctx.models_dir)
        if found:
            where = "no app" if found[1] == "app" else "no cache do Hugging Face deste computador"
            self.model_status.show_message(f"Modelo pronto ({where}).", "ok")
            return
        partial = downloaded_bytes(self.ctx.models_dir / model.FOLDER, model.FILES)
        if partial:
            text = (
                f"Download incompleto: {format_bytes(partial)} de "
                f"{format_bytes(total_size(model.FILES))}. Clique em baixar para continuar."
            )
        else:
            text = "Modelo ainda não baixado."
        self.model_status.show_message(text, "warn")

    def refresh_environment(self) -> None:
        self.environment.setText("Verificando o computador…")
        self.refresh_model()
        self._update_buttons()
        self.ctx.run_async(
            asyncio.to_thread(self._probe, self.ctx.models_dir),
            self._show_environment,
            lambda error: self.environment.setText(f"Não foi possível verificar: {error}"),
        )

    @staticmethod
    def _probe(folder: Path):
        return (
            system.find_program("ffmpeg"),
            system.detect_gpu(),
            system.has_cuda_libraries((cuda.folder(folder),)),
            shutil.disk_usage(folder).free,
        )

    def _show_environment(self, found) -> None:
        ffmpeg, gpu, libraries, free = found
        self._gpu, self._libraries = gpu, libraries
        if libraries:
            self.gpu_status.show_message("Bibliotecas NVIDIA disponíveis.", "ok")
        else:
            self.gpu_status.show_message("Não instaladas: a transcrição usa a CPU.")
        self._update_buttons()
        lines = []
        if gpu:
            lines.append(f"GPU: {gpu.name}, {gpu.free_mb} MB livres de {gpu.total_mb} MB")
        else:
            lines.append("GPU NVIDIA não detectada: a transcrição usará a CPU.")
        lines.append(f"Espaço livre em disco: {format_bytes(free)}")
        lines.append(
            "ffmpeg: encontrado"
            if ffmpeg
            else f"ffmpeg não encontrado. Instale no terminal com: {system.INSTALL_FFMPEG}"
        )
        self.environment.setText("\n".join(lines))

    def _is_downloading(self) -> bool:
        return self.download_task is not None and not self.download_task.done()

    def start_download(self) -> None:
        folder = self.ctx.models_dir / model.FOLDER
        self._start_download("modelo", model.download, folder, total_size(model.FILES))

    def install_gpu(self) -> None:
        if not dialogs.confirm(
            self,
            "Bibliotecas NVIDIA (opcional)",
            f"Será baixado o pacote oficial {cuda.PACKAGE} {cuda.VERSION} "
            f"({format_bytes(cuda.WHEEL.size)}) de files.pythonhosted.org.\n\n"
            "É um software proprietário da NVIDIA, sob a licença dela, e não faz parte do "
            f"Featherbox. A licença acompanha o pacote: {cuda.LICENSE_PAGE}\n\n"
            "Ao instalar, você aceita essa licença.",
            "Baixar e instalar",
        ):
            return
        folder = cuda.folder(self.ctx.models_dir)
        self._start_download("gpu", cuda.install, folder, cuda.WHEEL.size)

    def _download_widgets(self):
        """(barra, mensagem) do cartão a que pertence o download atual."""
        if self._downloading == "gpu":
            return self.gpu_bar, self.gpu_message
        return self.download_bar, self.download_message

    def _start_download(self, kind: str, function, folder: Path, size: int) -> None:
        if self._is_downloading():
            return
        self._downloading = kind
        self._download_cancel = threading.Event()
        self._progress = Progress(total=size)
        bar, message = self._download_widgets()
        bar.setValue(0)
        bar.show()
        message.show_message("Conectando…", "busy")
        self.ctx.set_signal("busy", "Baixando componentes da transcrição")
        self.download_task = self.ctx.run_async(
            asyncio.to_thread(function, folder, self._progress, self._download_cancel),
            lambda _: self._download_finished(None),
            self._download_finished,
        )
        self._timer.start()
        self._update_buttons()

    def _stop_download(self) -> None:
        self._download_cancel.set()

    def _download_finished(self, error: Exception | None) -> None:
        self.download_task = None
        bar, message = self._download_widgets()
        bar.hide()
        self.ctx.clear_signal()
        gpu = self._downloading == "gpu"
        if error is None:
            done = "Bibliotecas NVIDIA instaladas." if gpu else "Modelo baixado e verificado."
            message.show_message(done, "ok")
            self.ctx.notify("Transcrição", done)
        elif isinstance(error, DownloadCancelled):
            message.show_message(
                "Download interrompido. A parte baixada foi mantida para continuar depois."
            )
        else:
            message.show_message(str(error), "error")
        self.refresh_model()
        if gpu:
            self.refresh_environment()
        self._update_buttons()

    def remove_model(self) -> None:
        if not dialogs.confirm(
            self,
            "Remover modelo",
            "Apagar o modelo baixado pelo app? Para transcrever de novo será preciso baixar.",
            "Remover",
        ):
            return
        model.remove(self.ctx.models_dir)
        self.download_message.clear()
        self.refresh_model()
        self._update_buttons()

    def remove_gpu(self) -> None:
        if not dialogs.confirm(
            self,
            "Remover bibliotecas NVIDIA",
            "Apagar as bibliotecas instaladas pelo app? A transcrição passará a usar a CPU.",
            "Remover",
        ):
            return
        cuda.remove(self.ctx.models_dir)
        self.gpu_message.clear()
        self.refresh_environment()

    # -- transcrição ----------------------------------------------------------
    def set_source(self, path: Path, name: str = "") -> None:
        """name é o que aparece na tela e dá nome à saída; sem ele, vale o nome do arquivo."""
        self.source = Path(path)
        self.source_name = name or self.source.name
        self.file_label.setText(self.source_name)
        self.status.clear()
        self._update_buttons()

    def receive_file(self, offer: FileOffer) -> None:
        """Deixa escolhido um arquivo vindo de outra tela, que continua dona dele.

        A transcrição só começa no clique. HandoffError se receber agora fosse atrapalhar um
        trabalho em andamento ou um resultado que o usuário ainda não salvou.
        """
        if self._busy():
            raise HandoffError("Já há uma transcrição em andamento. Espere terminar ou cancele.")
        if self._has_unsaved_result():
            raise HandoffError(
                "Há uma transcrição ainda não salva. Salve ou descarte antes de enviar outro "
                "arquivo."
            )
        if offer.path.suffix[1:].lower() not in audio.EXTENSIONS:
            raise HandoffError("Este formato de arquivo não é aceito para transcrever.")
        self.set_source(offer.path, offer.name)
        if model.locate(self.ctx.models_dir):
            self.status.show_message("Arquivo recebido. Clique em Transcrever para começar.")
        else:
            self.status.show_message(
                "Arquivo recebido. Para transcrever, baixe antes o modelo, no alto desta tela.",
                "warn",
            )

    def _busy(self) -> bool:
        return self.task is not None and not self.task.done()

    def _update_buttons(self) -> None:
        downloading = self._is_downloading()
        busy = self._busy()
        own_libraries = cuda.folder(self.ctx.models_dir).is_dir()
        self.gpu_card.setVisible(self._gpu is not None or own_libraries)
        self.install_gpu_button.setVisible(not self._libraries and not downloading)
        self.install_gpu_button.setEnabled(not busy)
        self.stop_gpu_button.setVisible(downloading and self._downloading == "gpu")
        self.remove_gpu_button.setVisible(own_libraries and not downloading)
        self.remove_gpu_button.setEnabled(not busy)
        found = model.locate(self.ctx.models_dir)
        own_files = downloaded_bytes(self.ctx.models_dir / model.FOLDER, model.FILES) > 0
        self.download_button.setVisible(not found and not downloading)
        self.stop_download_button.setVisible(downloading and self._downloading != "gpu")
        self.remove_button.setVisible(own_files and not downloading)
        self.remove_button.setEnabled(not busy)
        self.run_button.setEnabled(bool(found) and self.source is not None and not busy)
        self.cancel_button.setVisible(busy)
        self.discard_button.setVisible(self._has_unsaved_result())
        for widget in (self.drop, self.language, self.mode, self.device):
            widget.setEnabled(not busy)

    def start(self) -> None:
        if self._busy():
            return
        found = model.locate(self.ctx.models_dir)
        if not found:
            self.status.show_message("Baixe o modelo antes de transcrever.", "warn")
            return
        if self.source is None:
            self.status.show_message("Escolha um arquivo de áudio ou vídeo.", "warn")
            return
        if not self.source.is_file():
            self.status.show_message("O arquivo não existe mais. Escolha outro.", "warn")
            return
        ffmpeg = system.find_program("ffmpeg")
        if not ffmpeg:
            self.status.show_message(
                f"O ffmpeg não foi encontrado. Instale com: {system.INSTALL_FFMPEG}", "error"
            )
            return
        options = {
            "cuda_dirs": (cuda.folder(self.ctx.models_dir),),
            "source": self.source,
            "model_folder": found[0],
            "ffmpeg": ffmpeg,
            "preference": self.device.currentData(),
            "language": self.language.currentData(),
            "task": logic.TASKS[self.mode.currentData()],
        }
        self._cancel = threading.Event()
        self._status = logic.Status(stage="Preparando…")
        self._shown_segments = 0
        self.result = None
        self.preview.clear()
        self.save_button.set_artifact(None)
        self.bar.setValue(0)
        self.bar.show()
        self.status.show_message("Preparando…", "busy")
        self.ctx.set_signal("busy", "Transcrevendo")
        name = self.source_name
        self.task = self.ctx.run_async(
            asyncio.to_thread(self._job, options, self._status, self._cancel),
            lambda result: self._finished(name, result),
            self._failed,
        )
        self._timer.start()
        self._update_buttons()

    @staticmethod
    def _job(options: dict[str, Any], status: logic.Status, cancel: threading.Event):
        """Roda numa thread: não toca em widgets."""
        preference = options["preference"]
        libraries = system.has_cuda_libraries(options["cuda_dirs"])
        device = system.choose_device(preference, system.detect_gpu(), libraries)
        status.stage = f"Usando {device.note}"
        return logic.transcribe(
            options["source"],
            options["model_folder"],
            ffmpeg=options["ffmpeg"],
            device=device.device,
            compute_type=device.compute_type,
            language=options["language"],
            task=options["task"],
            cpu_fallback=preference == "auto",
            cuda_dirs=options["cuda_dirs"],
            status=status,
            cancel=cancel,
        )

    def cancel(self) -> None:
        self._cancel.set()
        self.status.show_message("Cancelando…", "busy")

    def _poll(self) -> None:
        downloading = self._is_downloading()
        if downloading:
            bar, message = self._download_widgets()
            bar.setValue(int(self._progress.fraction * 1000))
            message.show_message(
                f"{self._progress.stage or 'Conectando…'} "
                f"{format_bytes(self._progress.done)} de "
                f"{format_bytes(self._progress.total)}",
                "busy",
            )
        if self._busy() and not self._cancel.is_set():
            self.bar.setValue(int(self._status.fraction * 1000))
            if self._status.stage:
                self.status.show_message(
                    f"{self._status.stage} {self._status.fraction:.0%}", "busy"
                )
            segments = list(self._status.segments)
            if len(segments) != self._shown_segments:
                self._shown_segments = len(segments)
                self.preview.setPlainText(logic.to_text(segments))
                self.preview.verticalScrollBar().setValue(
                    self.preview.verticalScrollBar().maximum()
                )
        if not downloading and not self._busy():
            self._timer.stop()

    def _end(self) -> None:
        self.task = None
        self.bar.hide()
        self.ctx.clear_signal()
        self._update_buttons()

    def _failed(self, error: Exception) -> None:
        self._end()
        if isinstance(error, logic.Cancelled):
            self.status.show_message("Transcrição cancelada.")
        else:
            self.status.show_message(str(error), "error")

    def _finished(self, name: str, result: logic.Result) -> None:
        self._end()
        self.result = result
        self.result_stem = Path(name).stem
        if not result.segments:
            self.preview.clear()
            self.status.show_message("Nenhuma fala foi reconhecida no arquivo.", "warn")
            return
        self._publish()
        where = "GPU" if result.device == "cuda" else "CPU"
        self.status.show_message(
            f"Concluído: {len(result.segments)} trecho(s), idioma {result.language}, "
            f"{result.duration:.0f} s de áudio, {where}. Ainda não salvo.",
            "ok",
        )
        self.ctx.notify("Transcrição concluída", name)

    def _format_changed(self) -> None:
        if self.result and self.result.segments:
            self._publish()

    def _publish(self) -> None:
        """Gera o arquivo no formato escolhido, substituindo o anterior ainda não salvo."""
        fmt = self.format.currentData()
        text = logic.render(self.result.segments, fmt)
        self._discard_pending()
        artifact = self.ctx.files.create(f"{self.result_stem}.{fmt}", text.encode("utf-8"))
        self.preview.setPlainText(text)
        self.save_button.set_artifact(artifact)
        self._update_buttons()

    def _has_unsaved_result(self) -> bool:
        artifact = self.save_button.artifact
        if artifact is None:
            return False
        try:
            return self.ctx.files.get(artifact.id).is_pending
        except FileError:
            return False  # já removido pela Lixeira

    def discard_result(self) -> None:
        if not dialogs.confirm(
            self, "Descartar transcrição", "Apagar este texto sem salvar?", "Descartar"
        ):
            return
        self._discard_pending()
        self.result = None
        self.preview.clear()
        self.status.show_message("Transcrição descartada.")
        self._update_buttons()

    def _discard_pending(self) -> None:
        previous = self.save_button.artifact
        if previous is None:
            return
        try:
            if self.ctx.files.get(previous.id).is_pending:
                self.ctx.files.discard(previous.id)
        except FileError:
            pass  # já removido pela Lixeira
        self.save_button.set_artifact(None)

    def shutdown(self) -> None:
        self._cancel.set()
        self._download_cancel.set()
        self._timer.stop()


if __name__ == "__main__":
    multiprocessing.freeze_support()
    from featherbox_kit.qt.host import StandaloneContext, run_page

    context = StandaloneContext("transcricao", models_dir=logic.default_models_dir())
    raise SystemExit(run_page(TranscriptionPage, context, title="Transcrição de áudio"))
