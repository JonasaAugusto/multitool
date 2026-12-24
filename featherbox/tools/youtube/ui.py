"""Tela do download do YouTube."""

from __future__ import annotations

import asyncio
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QStandardPaths, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QRadioButton,
)

from featherbox_kit.files import FileError
from featherbox_kit.handoff import HandoffError
from featherbox_kit.qt.widgets import (
    Card,
    SaveButton,
    StatusLabel,
    ToolPage,
    button,
    dialogs,
    muted,
    row,
)

from . import logic

_QUALITIES = (
    ("melhor", "Melhor disponível"),
    ("1080", "Até 1080p"),
    ("720", "Até 720p"),
    ("480", "Até 480p (menor)"),
)


def _downloads() -> Path:
    location = QStandardPaths.StandardLocation.DownloadLocation
    return Path(QStandardPaths.writableLocation(location) or Path.home())


class YoutubePage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.task: asyncio.Task | None = None
        self._cancel = threading.Event()
        self._status = logic.Status()
        self._saved_in = Path()
        self._ready: tuple[Path, str] | None = None  # arquivo do resultado e o nome dele
        self._sound: Any | None = None  # o do resultado, se ainda está na área temporária
        self._delivered: Any | None = None  # o que a outra tela pode estar usando

        card = Card("Vídeo")
        self.url = QLineEdit()
        self.url.setPlaceholderText("Cole o link aqui: https://www.youtube.com/watch?v=...")
        self.url.setClearButtonEnabled(True)
        self.url.textChanged.connect(lambda _: self._update())
        self.url.returnPressed.connect(self.start)
        card.body.addWidget(self.url)

        self.video = QRadioButton("Vídeo (MP4)")
        self.audio = QRadioButton("Só o áudio (MP3)")
        self.video.setChecked(True)
        group = QButtonGroup(self)
        group.addButton(self.video)
        group.addButton(self.audio)
        self.video.toggled.connect(lambda _: self._update())
        card.body.addLayout(row(self.video, self.audio))

        self.form = QFormLayout()
        self.quality = QComboBox()
        for value, label in _QUALITIES:
            self.quality.addItem(label, value)
        self.form.addRow("Qualidade do vídeo", self.quality)
        card.body.addLayout(self.form)

        try:
            saved = ctx.data.get("pasta")
        except FileError:  # só fora do app, com um arquivo de dados ilegível
            saved = None
        # Um backup adulterado pode trazer outro tipo de valor.
        valid = isinstance(saved, str) and os.path.isdir(saved)
        self.folder = Path(saved) if valid else _downloads()
        self.folder_label = QLabel()
        self.folder_label.setTextFormat(Qt.TextFormat.PlainText)
        self.folder_label.setWordWrap(True)
        self.folder_button = button("Trocar pasta", icon="folder")
        self.folder_button.clicked.connect(self.choose_folder)
        card.body.addWidget(self.folder_label)
        card.body.addLayout(row(self.folder_button))

        self.hint = muted("")
        card.body.addWidget(self.hint)
        self.run_button = button("Baixar", "primary", "video")
        self.run_button.clicked.connect(self.start)
        self.cancel_button = button("Cancelar", icon="stop")
        self.cancel_button.clicked.connect(self.cancel)
        self.sound_button = button("Transcrever o áudio", icon="audio")
        self.sound_button.clicked.connect(self.transcribe)
        card.body.addLayout(row(self.run_button, self.sound_button, self.cancel_button))
        self.sound_note = muted("O áudio é transcrito neste computador. Nada é enviado.")
        card.body.addWidget(self.sound_note)
        self.bar = QProgressBar()
        self.bar.hide()
        card.body.addWidget(self.bar)
        self.status = StatusLabel()
        card.body.addWidget(self.status)
        self.body.addWidget(card)

        output = Card("Resultado")
        self.result_label = muted("Nada baixado ainda.")
        output.body.addWidget(self.result_label)
        self.save_button = SaveButton(ctx)
        self.save_button.saved.connect(self._saved)
        self.open_button = button("Abrir pasta", icon="folder")
        self.open_button.clicked.connect(self.open_folder)
        self.send_button = button("", icon="audio")
        self.send_button.clicked.connect(self.send)
        output.body.addLayout(row(self.save_button, self.open_button, self.send_button))
        self.save_button.hide()
        self.open_button.hide()
        self.body.addWidget(output)
        self.body.addWidget(muted("Baixe apenas o que é seu ou o que você tem permissão de usar."))
        self.body.addStretch(1)

        self._timer = QTimer(self)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._poll)
        self.on_show()

    def on_show(self) -> None:
        hints = []
        if not logic.find_program("ffmpeg"):
            hints.append(f"Falta o ffmpeg. Instale no terminal: {logic.INSTALL_FFMPEG}")
        if not logic.js_runtimes():
            hints.append(
                "Sem o Deno ou o Node.js, alguns vídeos falham ou vêm em qualidade baixa. "
                f"Instale no terminal: {logic.INSTALL_DENO}"
            )
        self.hint.setText("\n".join(hints))
        self.hint.setVisible(bool(hints))
        self._update()

    def apply_params(self, params: dict[str, Any]) -> None:
        """Só preenche os campos; o download começa no clique."""
        if self._busy():
            return
        if params.get("url"):
            self.url.setText(str(params["url"]))
        if params.get("modo") in (logic.VIDEO, logic.AUDIO):
            (self.audio if params["modo"] == logic.AUDIO else self.video).setChecked(True)
        index = self.quality.findData(params.get("qualidade"))
        if index >= 0:
            self.quality.setCurrentIndex(index)

    def choose_folder(self) -> None:
        chosen = dialogs.ask_directory(self, str(self.folder))
        if chosen:
            self.folder = Path(chosen)
            self._update()
            try:
                self.ctx.data.set("pasta", chosen)
            except FileError as error:  # vale para agora, só não será lembrada
                self.status.show_message(str(error), "warn")

    def open_folder(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._saved_in)))

        # -- estado da tela -------------------------------------------------------

    def _busy(self) -> bool:
        return self.task is not None and not self.task.done()

    def _update(self) -> None:
        busy = self._busy()
        self.run_button.setEnabled(bool(self.url.text().strip()) and not busy)
        self.cancel_button.setVisible(busy)
        self.folder_label.setText(f"Salvar em: {self.folder}")
        for widget in (self.url, self.video, self.audio, self.folder_button):
            widget.setEnabled(not busy)
        self.quality.setEnabled(not busy)
        can_send = self.ctx.can_send("audio")
        self.sound_button.setVisible(can_send)
        self.sound_button.setEnabled(self.run_button.isEnabled())
        self.sound_note.setVisible(can_send)
        self.send_button.setVisible(can_send and self._ready is not None and not busy)
        self.form.setRowVisible(self.quality, self.video.isChecked())

    # -- execução -------------------------------------------------------------
    def start(self) -> None:
        mode = logic.AUDIO if self.audio.isChecked() else logic.VIDEO
        self._begin(mode, self.folder, self._done)

    def transcribe(self) -> None:
        """Baixa só o som, sem salvar na pasta do usuário, e o entrega a quem transcreve."""
        if self.ctx.can_send("audio"):
            self._begin(logic.SOUND, None, self._sound_done)

    def _begin(self, mode: str, target: Path | None, on_done: Callable[[Any], None]) -> None:
        if self._busy():
            return
        job = logic.Job(self.url.text(), mode, self.quality.currentData())
        try:
            logic.parse_url(job.url)
        except logic.DownloadError as error:
            self.status.show_message(str(error), "error")
            return
        self._cancel = threading.Event()
        self._status = logic.Status("Consultando o vídeo…")
        self._ready = self._sound = None
        self.save_button.set_artifact(None)
        self.save_button.hide()
        self.open_button.hide()
        self.result_label.setText("Baixando…")
        self.bar.setRange(0, 0)
        self.bar.show()
        self.status.show_message(self._status.stage, "busy")
        self.ctx.set_signal("busy", "Baixando do YouTube")
        self.task = self.ctx.run_async(
            self._download(job, target, self._cancel, self._status), on_done, self._failed
        )
        self._timer.start()
        self._update()

    async def _download(
        self,
        job: logic.Job,
        target: Path | None,
        cancel: threading.Event,
        status: logic.Status,
    ):
        """Sem target, o arquivo fica na área temporária da ferramenta."""
        with self.ctx.files.temp_dir() as folder:
            outcome = await asyncio.to_thread(logic.run, job, folder, cancel=cancel, status=status)
            artifact = self.ctx.files.adopt(outcome.path, outcome.name)
        if target is None:
            return artifact, outcome, None, ""
        try:
            # O clique em Baixar já escolheu o destino. Se falhar, o arquivo continua na Lixeira.
            path = await asyncio.to_thread(
                self.ctx.files.save_to, artifact.id, logic.free_path(target, artifact.name)
            )
        except (OSError, FileError) as error:
            return artifact, outcome, None, str(error)
        return artifact, outcome, path, ""

    def cancel(self) -> None:
        self._cancel.set()
        self.status.show_message("Cancelando…", "busy")

    def _poll(self) -> None:
        if not self._busy():
            self._timer.stop()
            return
        if self._cancel.is_set():
            return
        fraction = self._status.fraction
        self.bar.setRange(0, 1000 if fraction else 0)
        self.bar.setValue(int(fraction * 1000))
        percent = f" {fraction:.0%}" if fraction else ""
        self.status.show_message(f"{self._status.stage}{percent}", "busy")

    def _end(self) -> None:
        self.task = None
        self._timer.stop()
        self.bar.hide()
        self.ctx.clear_signal()
        self._update()

    def _done(self, result) -> None:
        artifact, outcome, path, problem = result
        self._end()
        name = path.name if path else artifact.name
        self.result_label.setText(f"{name}\n{logic.describe(outcome)}")
        if path:
            self._offer_saved(path)
            self.status.show_message(f"Pronto! Salvo em {path}", "ok")
            return
        self.save_button.set_artifact(artifact)
        self.save_button.show()
        self.status.show_message(
            f"Baixado, mas não consegui salvar na pasta ({problem}). Clique em Salvar e escolha "
            "outro lugar.",
            "warn",
        )

    def _sound_done(self, result) -> None:
        artifact, outcome, _, _ = result
        if self._cancel.is_set():  # cancelado quando o download já tinha acabado
            self._discard(artifact)
            self._failed(logic.Cancelled())
            return
        self._sound = artifact
        self._ready = (artifact.path, artifact.name)
        self.send_button.setText("Transcrever este arquivo")
        self._end()
        self.result_label.setText(
            f"{artifact.name}\n{logic.describe(outcome)}\nNão foi salvo na sua pasta. "
            f"{self.ctx.unsaved_note} Se for entregue, é apagado quando você enviar outro."
        )
        if self.isVisible():
            self.send()
            return
        # O usuário foi para outra tela: trocar de tela agora interromperia o que ele faz.
        self._offer_to_save()
        self.status.show_message("O áudio está pronto. Clique em “Transcrever este arquivo”.", "ok")
        self.ctx.notify("Baixar do YouTube", "O áudio está pronto para transcrever.")

    def send(self) -> None:
        """Entrega o arquivo do resultado, sem baixar de novo. Se for recusado, ele continua."""
        if self._ready is None or self._busy():
            return
        try:
            self.ctx.send_file("audio", *self._ready)
        except HandoffError as error:
            self.send_button.setText("Tentar de novo")
            self._offer_to_save()
            self.status.show_message(str(error), "warn")
            return
        # Quem recebeu trocou o arquivo anterior por este: só agora o anterior pode ser apagado.
        if self._delivered is not None and self._delivered is not self._sound:
            self._discard(self._delivered)
        self._delivered = self._sound
        if self._sound is not None:  # salvar tiraria o arquivo do lugar em que ele está em uso
            self.save_button.set_artifact(None)
            self.save_button.hide()
        self.send_button.setText("Transcrever este arquivo")
        self.status.show_message("Arquivo entregue para transcrever.", "ok")

    def _offer_to_save(self) -> None:
        if self._sound is not None and self._sound is not self._delivered:
            self.save_button.set_artifact(self._sound)
            self.save_button.show()

    def _saved(self, path: Path) -> None:
        self._sound = None  # saiu da área temporária: agora é do usuário
        self._offer_saved(path)
        self.status.show_message(f"Salvo em {path}", "ok")

    def _offer_saved(self, path: Path) -> None:
        self._saved_in = path.parent
        self.open_button.show()
        self._ready = (path, path.name)
        self.send_button.setText("Transcrever este arquivo")
        self._update()

    def _discard(self, artifact: Any) -> None:
        """Apaga da área temporária; nunca um arquivo que o usuário salvou."""
        try:
            if self.ctx.files.get(artifact.id).is_pending:
                self.ctx.files.discard(artifact.id)
        except (OSError, FileError):
            pass  # já removido, ou em uso: a limpeza da área temporária cuida dele

    def _failed(self, error: Exception) -> None:
        self._end()
        self.result_label.setText("Nada baixado.")
        if isinstance(error, logic.Cancelled):
            self.status.show_message("Cancelado.")
        else:
            self.status.show_message(str(error), "error")

    def shutdown(self) -> None:
        self._cancel.set()
        self._timer.stop()


if __name__ == "__main__":  # python -m youtube.ui
    from featherbox_kit.qt.host import StandaloneContext, run_page

    raise SystemExit(run_page(YoutubePage, StandaloneContext("youtube"), title="Baixar do YouTube"))
