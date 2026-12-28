"""Tela da legenda gravada na imagem: a prévia sai do mesmo desenho que vai para o vídeo."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFontDatabase, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QProgressBar,
    QWidget,
)

from featherbox_kit import media
from featherbox_kit.files import FileError, same_file
from featherbox_kit.qt import dialogs
from featherbox_kit.qt.hardware_option import HardwareOption
from featherbox_kit.qt.widgets import (
    Card,
    FileDropArea,
    StatusLabel,
    ToolPage,
    button,
    muted,
    row,
)

from . import logic, subtitles

_log = logging.getLogger(__name__)
_VIDEOS = ("mp4", "m4v", "mov", "mkv", "webm", "ts", "mts", "m2ts", "avi", "flv", "wmv", "mpg")
_VIDEOS += ("mpeg", "3gp")
_WAIT = 300  # ms sem mudanças antes de desenhar a prévia
_PICTURE = (640, 400)  # espaço da prévia, em pixels
_EMPTY = "Escolha o vídeo e a legenda para ver como vai ficar."
_KINDS = {"srt": "SRT", "vtt": "VTT", "ass": "ASS"}


def _explain(error: Exception) -> str:
    """Mensagem para o usuário; de um erro inesperado, só o tipo vai para o log."""
    if isinstance(error, logic.BurnError | media.MediaError | FileError):
        return str(error)
    _log.error("Falha inesperada na legenda: %s", type(error).__name__)
    if isinstance(error, OSError):
        return "Não foi possível ler ou gravar o arquivo. Confira a pasta e a permissão."
    return "Erro inesperado. Tente de novo."


def _serves(font: str) -> bool:
    """Se a fonte deste computador é de texto e tem um nome que a legenda aceita."""
    try:
        subtitles.check_style(font, 5, "base")
    except subtitles.SubtitleError:
        return False
    if font.startswith("@") or font == logic.DEFAULT_FONT or QFontDatabase.isPrivateFamily(font):
        return False
    return set(QFontDatabase.writingSystems(font)) != {QFontDatabase.WritingSystem.Symbol}


def _beside(video: Path) -> Path | None:
    """Legenda com o mesmo nome do vídeo, na pasta dele."""
    options = (video.with_suffix(suffix) for suffix in subtitles.SUFFIXES)
    return next((path for path in options if path.is_file()), None)


class _Picture(QLabel):
    """O quadro com a legenda, ou o texto que explica por que ele não está ali."""

    def __init__(self) -> None:
        super().__init__(_EMPTY)
        self.setAccessibleName("Prévia da legenda sobre o vídeo")
        self.setFixedSize(*_PICTURE)  # fixo: a tela não pula a cada prévia
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setWordWrap(True)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setProperty("role", "muted")

    def show_png(self, data: bytes) -> bool:
        picture = QPixmap()
        if not picture.loadFromData(data, "PNG"):
            self.setText("A imagem não pôde ser mostrada.")
            return False
        ratio = self.devicePixelRatioF()
        picture = picture.scaled(
            self.size() * ratio,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        picture.setDevicePixelRatio(ratio)
        self.setPixmap(picture)
        return True


class BurnPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.tools: media.Tools | None = None  # só depois de conferir o ffmpeg e o libass
        self.video: Path | None = None
        self.subtitle: logic.Subtitle | None = None
        self.subtitle_path: Path | None = None
        self.suggestion: Path | None = None
        self.task: asyncio.Task | None = None  # gravação em andamento
        self._checking = False
        self._reading: object | None = None  # leitura que ainda interessa; outra resposta é velha

        self._fonts: Iterator[str] | None = None
        self._cue = 0
        # Cada prévia tem o próprio cancelamento; acionado, a resposta dela é descartada.
        self._looking: threading.Event | None = None
        self._burning = threading.Event()
        self._status = logic.Status()
        self._seen = False  # há uma prévia destes arquivos com este estilo
        self._started = 0.0
        self._wait = QTimer(self)
        self._wait.setSingleShot(True)
        self._wait.setInterval(_WAIT)
        self._wait.timeout.connect(self._look)
        self._clock = QTimer(self)
        self._clock.setInterval(200)
        self._clock.timeout.connect(self._tick)

        self._build_files()
        self._build_style()
        self._build_preview()
        self._build_burn()
        self._style_changed()
        self.body.addStretch(1)

        self._font_timer = QTimer(self)
        self._font_timer.setInterval(0)
        self._font_timer.timeout.connect(self._add_fonts)
        self._update_buttons()

    # -- montagem -------------------------------------------------------------
    def _build_files(self) -> None:
        card = Card("Arquivos")
        self.support = StatusLabel()
        self.retry = button("Verificar de novo", icon="refresh")
        self.retry.clicked.connect(self.check_tools)
        self.retry.hide()
        self.drop = FileDropArea(
            "Arraste o vídeo e a legenda aqui, juntos ou um de cada vez, ou clique para escolher",
            (*_VIDEOS, *subtitles.SUFFIXES),
            multiple=True,
        )
        self.drop.files_selected.connect(self.open_files)
        self.video_label = muted("Vídeo: nenhum. O original nunca é alterado.")
        self.subtitle_label = muted("Legenda: nenhuma. Pode ser .srt, .vtt, .ass ou .ssa.")
        self.suggest = button("", icon="file")
        self.suggest.clicked.connect(self._use_suggestion)
        self.read_status = StatusLabel()
        self.stop_reading = button("Cancelar leitura", icon="stop")
        self.stop_reading.clicked.connect(self.cancel_reading)
        for widget in (self.support, self.drop, self.video_label, self.subtitle_label):
            card.body.addWidget(widget)
        card.body.insertLayout(2, row(self.retry))
        card.body.addWidget(self.read_status)
        card.body.addLayout(row(self.suggest, self.stop_reading))
        self.body.addWidget(card)

    def _build_style(self) -> None:
        self.style_card = card = Card("Estilo da legenda")
        self.keep = QCheckBox("Manter o estilo do arquivo")
        self.keep.setChecked(True)
        self.keep.toggled.connect(self._style_changed)
        card.body.addWidget(self.keep)

        self.font_box = QComboBox()
        self.font_box.addItem(f"{logic.DEFAULT_FONT} (acompanha a ferramenta)", logic.DEFAULT_FONT)
        self.font_box.setMaxVisibleItems(20)
        self.font_box.currentIndexChanged.connect(self._style_changed)
        self.size_box = QDoubleSpinBox()
        self.size_box.setRange(2, 15)
        self.size_box.setSingleStep(0.5)
        self.size_box.setDecimals(1)
        self.size_box.setSuffix(" %")
        self.size_box.setValue(logic.Style().size)
        self.size_box.valueChanged.connect(self._style_changed)
        self.position_box = QComboBox()
        for text, value in (("Embaixo", "base"), ("Em cima", "topo")):
            self.position_box.addItem(text, value)
        self.position_box.currentIndexChanged.connect(self._style_changed)
        self.choices = QWidget()  # some quando vale o estilo do arquivo
        form = QFormLayout(self.choices)
        form.setContentsMargins(0, 0, 0, 0)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
        for text, field in (
            ("Fonte", self.font_box),
            ("Tamanho, em % do lado menor da imagem", self.size_box),
            ("Posição", self.position_box),
        ):
            field.setMinimumWidth(320 if field is self.font_box else 130)
            field.setAccessibleName(text)
            form.addRow(text, field)
        self.example = muted("")
        form.addRow(self.example)
        card.body.addWidget(self.choices)
        self.body.addWidget(card)

    def _build_preview(self) -> None:
        card = Card("Prévia")
        self.picture = _Picture()
        self.previous = button("Fala anterior")
        self.next = button("Próxima fala")
        self.previous.clicked.connect(lambda: self._move(-1))
        self.next.clicked.connect(lambda: self._move(1))
        self.cue_label = QLabel()
        self.cue_label.setTextFormat(Qt.TextFormat.PlainText)
        self.look_status = StatusLabel()
        self.stop_looking = button("Cancelar prévia", icon="stop")
        self.stop_looking.clicked.connect(self.cancel_preview)
        self.look_again = button("Desenhar de novo", icon="refresh")
        self.look_again.clicked.connect(self._schedule)
        self.notes = StatusLabel()
        card.body.addWidget(self.picture)
        card.body.addLayout(row(self.previous, self.next, self.cue_label))
        card.body.addWidget(self.look_status)
        card.body.addLayout(row(self.stop_looking, self.look_again))
        card.body.addWidget(self.notes)
        self.body.addWidget(card)

    def _build_burn(self) -> None:
        card = Card("Gerar o vídeo")
        card.body.addWidget(
            muted(
                "O vídeo é recodificado, o que demora e perde um pouco de qualidade. Depois de "
                "gravada na imagem, a legenda não pode ser desligada nem corrigida: guarde o "
                "original."
            )
        )
        self.quality_box, self.format_box = QComboBox(), QComboBox()
        for text, value in (
            ("Alta (arquivo maior)", "alta"),
            ("Média", "media"),
            ("Baixa (arquivo menor)", "baixa"),
        ):
            self.quality_box.addItem(text, value)
        for suffix in logic.OUTPUTS:
            self.format_box.addItem(suffix[1:].upper(), suffix)
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
        for text, field in (("Qualidade", self.quality_box), ("Formato", self.format_box)):
            field.setMinimumWidth(190)
            field.setAccessibleName(text)
            form.addRow(text, field)
        card.body.addLayout(form)
        self.gpu = HardwareOption(self.ctx)
        card.body.addWidget(self.gpu)
        self.burn_button = button("Gerar vídeo com legenda…", "primary", "save")
        self.burn_button.clicked.connect(self.start_burn)
        self.cancel_button = button("Cancelar gravação", icon="stop")
        self.cancel_button.clicked.connect(self.cancel_burn)
        card.body.addLayout(row(self.burn_button, self.cancel_button))
        self.bar = QProgressBar()
        self.bar.setAccessibleName("Andamento da gravação")
        self.bar.hide()
        self.status = StatusLabel()
        card.body.addWidget(self.bar)
        card.body.addWidget(self.status)
        self.body.addWidget(card)

    # -- ffmpeg ---------------------------------------------------------------
    def showEvent(self, event) -> None:
        super().showEvent(event)
        QTimer.singleShot(0, self, self.check_tools)
        if self._fonts is None:
            self._fonts = iter(QFontDatabase.families())
            self._font_timer.start()

    def _add_fonts(self) -> None:
        """Um punhado por vez: conferir todas passa de meio segundo e travaria a tela."""
        for _ in range(8):
            name = next(self._fonts, None)
            if name is None:
                self._font_timer.stop()
                return
            if _serves(name):
                self.font_box.addItem(name, name)

    def check_tools(self) -> None:
        """Confere o ffmpeg e o libass sem travar a tela; depois de achados, não repete."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return  # a janela ainda não está em execução
        if self.tools or self._checking:
            return
        self._checking = True
        self.retry.setEnabled(False)

        def done(tools: media.Tools) -> None:
            self.tools = tools
            finish("")
            self.gpu.check()
            self._schedule()

        def finish(problem: str) -> None:
            self._checking = False
            self.support.show_message(problem, "error")
            self.retry.setVisible(bool(problem))
            self.retry.setEnabled(True)
            self._update_buttons()

        self.ctx.run_async(
            asyncio.to_thread(logic.check_support), done, lambda error: finish(_explain(error))
        )

    # -- arquivos -------------------------------------------------------------
    def open_files(self, paths: list[Path]) -> None:
        """O primeiro vídeo e a primeira legenda da lista; o que não vier continua como está."""
        if self._busy():
            return
        self.check_tools()
        texts = [path for path in map(Path, paths) if path.suffix.lower() in subtitles.SUFFIXES]
        videos = [path for path in map(Path, paths) if path not in texts]
        if videos:
            self._set_video(videos[0], look=not texts)
        if texts:
            self._read_subtitle(texts[0])
        self._schedule()

    def _set_video(self, path: Path, *, look: bool) -> None:
        self.video, self.suggestion = path, None
        self._forget_preview()
        self.video_label.setText(f"Vídeo: {path.name}")
        if look:

            def found(subtitle: Path | None) -> None:
                if self.video == path and subtitle and subtitle != self.subtitle_path:
                    self.suggestion = subtitle
                    self.suggest.setText(f"Usar {subtitle.name}".replace("&", "&&"))
                    self._update_buttons()

            # Sem resposta da pasta, só não há sugestão.
            self.ctx.run_async(asyncio.to_thread(_beside, path), found, lambda _: None)

    def _use_suggestion(self) -> None:
        if self.suggestion:
            self.open_files([self.suggestion])

    def _read_subtitle(self, path: Path) -> None:
        self.subtitle = self.subtitle_path = self.suggestion = None
        self._forget_preview()
        self.subtitle_label.setText(f"Legenda: {path.name}")
        self._started = time.monotonic()
        self._clock.start()
        self.read_status.show_message("Lendo a legenda…", "busy")
        ticket = self._reading = object()

        def done(subtitle: logic.Subtitle) -> None:
            if self._reading is ticket:
                self._reading = None
                self._show_subtitle(path, subtitle)

        def failed(error: Exception) -> None:
            if self._reading is ticket:
                self._reading = None
                self._no_subtitle(_explain(error), "error")

        self.ctx.run_async(asyncio.to_thread(logic.read_subtitle, path), done, failed)

    def cancel_reading(self) -> None:
        if self._reading is not None:
            self._reading = None
            self._no_subtitle("Leitura cancelada.")

    def _no_subtitle(self, text: str, level: str = "") -> None:
        self.subtitle_label.setText("Legenda: nenhuma. Pode ser .srt, .vtt, .ass ou .ssa.")
        self.read_status.show_message(text, level)
        self._update_buttons()

    def _show_subtitle(self, path: Path, subtitle: logic.Subtitle) -> None:
        self.subtitle, self.subtitle_path, self._cue = subtitle, path, 0
        total = len(subtitle.cues)
        self.subtitle_label.setText(
            f"Legenda: {path.name}\n{_KINDS[subtitle.kind]}, {total} "
            f"{'fala' if total == 1 else 'falas'}, texto em {subtitle.encoding}."
        )
        self.read_status.clear()
        self.keep.setChecked(True)
        self._style_changed()

    # -- estilo ---------------------------------------------------------------
    def apply_params(self, params: dict[str, Any]) -> None:
        index = self.position_box.findData(params.get("posicao"))
        if index >= 0 and not self._busy():
            self.position_box.setCurrentIndex(index)

    def style_chosen(self) -> logic.Style:
        return logic.Style(
            self.font_box.currentData(),
            self.size_box.value(),
            self.position_box.currentData(),
            self.keep.isChecked(),
        )

    def _style_changed(self) -> None:
        own = self.subtitle is not None and self.subtitle.kind == "ass"
        self.keep.setVisible(own)
        self.choices.setVisible(not (own and self.keep.isChecked()))
        size = self.size_box.value()
        self.example.setText(
            f"Exemplo: {size:.1f}% dá letras de {1080 * size / 100:.0f} pixels de altura num vídeo "
            "de 1920 por 1080, deitado ou em pé.".replace(".", ",", 1)
        )
        self._seen = False
        self._schedule()

    # -- prévia ---------------------------------------------------------------
    def _forget_preview(self) -> None:
        self._stop_preview()
        self._seen = False
        self.status.clear()
        self.picture.setText(_EMPTY)
        self.look_status.clear()
        self.notes.clear()

    def _stop_preview(self) -> None:
        self._wait.stop()
        if self._looking:
            self._looking.set()
            self._looking = None

    def _move(self, step: int) -> None:
        if self.subtitle and 0 <= self._cue + step < len(self.subtitle.cues):
            self._cue += step
            self._schedule()

    def _schedule(self) -> None:
        """Pede uma prévia nova; a anterior, se ainda estiver em andamento, é encerrada."""
        self._stop_preview()
        if self.tools and self.video and self.subtitle:
            self.look_status.show_message("Desenhando a prévia…", "busy")
            self._wait.start()
        self._update_buttons()

    def _look(self) -> None:
        cancel = self._looking = threading.Event()
        start, end = self.subtitle.cues[self._cue]
        # A pasta é aberta aqui e fechada na thread, só depois de o ffmpeg sair dela.
        stack = contextlib.ExitStack()
        try:
            folder = stack.enter_context(self.ctx.files.temp_dir())
        except OSError as error:
            self._looking = None
            self._look_failed(error)
            return
        self._started = time.monotonic()
        self._clock.start()

        def work(video, subtitle, style, tools) -> tuple[bytes, tuple[str, ...]]:
            with stack:
                return logic.preview(
                    video, subtitle, style, (start + end) / 2, folder, tools=tools, cancel=cancel
                )

        def done(result: tuple[bytes, tuple[str, ...]]) -> None:
            if self._looking is cancel:
                self._looking = None
                self._show_preview(*result)

        def failed(error: Exception) -> None:
            if self._looking is cancel:
                self._looking = None
                self._look_failed(error)

        self.ctx.run_async(
            asyncio.to_thread(work, self.video, self.subtitle, self.style_chosen(), self.tools),
            done,
            failed,
        )
        self._update_buttons()

    def _show_preview(self, image: bytes, notes: tuple[str, ...]) -> None:
        self.look_status.clear()
        self._seen = self.picture.show_png(image)
        self.notes.show_message("\n".join(notes), "warn")
        self._update_buttons()

    def _look_failed(self, error: Exception) -> None:
        self.picture.setText("Sem prévia.")
        self.notes.clear()
        self.look_status.show_message(_explain(error), "error")
        self._update_buttons()

    def cancel_preview(self) -> None:
        self._stop_preview()
        self.look_status.show_message("Prévia cancelada.")
        self._update_buttons()

    # -- gravação -------------------------------------------------------------
    def start_burn(self) -> None:
        if not self._seen or self._busy():
            return
        video, subtitle = self.video, self.subtitle
        suggested = f"{video.stem} (com legenda){self.format_box.currentData()}"
        chosen = dialogs.ask_save_path(self, suggested)
        if not chosen:
            return
        target = Path(chosen)
        if any(same_file(target, source) for source in (video, self.subtitle_path)):
            self.status.show_message(
                "Os arquivos originais nunca são alterados. Escolha outro destino.", "error"
            )
            return
        if target.suffix.lower() not in logic.OUTPUTS:
            self.status.show_message("O nome do vídeo precisa terminar em .mp4 ou .mkv.", "error")
            return
        style, quality = self.style_chosen(), self.quality_box.currentData()
        gpu = self.gpu.chosen()
        tools, status, cancel = self.tools, logic.Status("Preparando"), threading.Event()
        self._status, self._burning = status, cancel

        def work() -> logic.Result:
            # Tudo fica na thread: se a tela fechar, é ela que apaga o parcial e a pasta.
            with (
                self.ctx.files.temp_dir() as folder,
                self.ctx.files.saving_to(target, replace=True) as partial,  # o diálogo já perguntou
            ):
                result = logic.burn(
                    video,
                    subtitle,
                    style,
                    partial,
                    folder,
                    quality=quality,
                    tools=tools,
                    status=status,
                    cancel=cancel,
                    gpu=gpu,
                )
                if cancel.is_set():
                    raise logic.Cancelled("Operação cancelada.")
                return result

        self._started = time.monotonic()
        self.bar.setRange(0, 0)
        self.bar.show()
        self.ctx.set_signal("busy", "Gravando a legenda no vídeo")
        self.task = self.ctx.run_async(
            asyncio.to_thread(work),
            lambda result: self._burn_done(target, result),
            self._burn_failed,
        )
        self._clock.start()
        self._tick()
        self._update_buttons()

    def cancel_burn(self) -> None:
        if self._busy():
            self._burning.set()
            self.status.show_message("Cancelando…", "busy")

    def _end_burn(self) -> None:
        self.task = None
        self.bar.hide()
        self.ctx.clear_signal()
        self._update_buttons()

    def _burn_done(self, target: Path, result: logic.Result) -> None:
        self._end_burn()
        self.status.show_message(
            "\n".join(
                [
                    f"Salvo em {target}",
                    f"Duração: {media.format_time(result.duration)}.",
                    *result.notes,
                ]
            ),
            "ok",
        )
        self.ctx.notify("Queimar legenda no vídeo", "O vídeo com a legenda foi salvo.")

    def _burn_failed(self, error: Exception) -> None:
        self._end_burn()
        if isinstance(error, logic.Cancelled):
            self.status.show_message("Gravação cancelada. Nada foi salvo.")
        else:
            self.status.show_message(_explain(error), "error")

    # -- estado ---------------------------------------------------------------
    def _busy(self) -> bool:
        return self.task is not None

    def _update_buttons(self) -> None:
        self.stop_reading.setVisible(self._reading is not None)
        self.suggest.setVisible(self.suggestion is not None and self._reading is None)
        looking = self._looking is not None or self._wait.isActive()
        busy = self._busy()
        ready = bool(self.tools and self.video and self.subtitle) and not busy
        self.stop_looking.setVisible(looking)
        self.look_again.setVisible(ready and not looking and not self._seen)
        cues = self.subtitle.cues if self.subtitle else ()
        self.previous.setEnabled(ready and self._cue > 0)
        self.next.setEnabled(ready and self._cue + 1 < len(cues))
        if cues:
            start, end = map(media.format_time, cues[self._cue])
            self.cue_label.setText(f"Fala {self._cue + 1} de {len(cues)}: {start} a {end}")
        else:
            self.cue_label.clear()
        self.burn_button.setEnabled(self._seen and not looking and not busy)
        self.cancel_button.setVisible(busy)
        for widget in (self.drop, self.suggest, self.style_card, self.quality_box, self.format_box):
            widget.setEnabled(not busy)
        self.gpu.allow(not busy)

    def _tick(self) -> None:
        """Leitura e prévia não informam porcentagem: aparece o tempo decorrido."""
        elapsed = f"{int(time.monotonic() - self._started)} s"
        if self._reading is not None:
            self.read_status.show_message(f"Lendo a legenda… {elapsed}", "busy")
        elif self._looking is not None:
            self.look_status.show_message(f"Desenhando a prévia… {elapsed}", "busy")
        elif self._busy():
            if self._burning.is_set():
                return
            stage, fraction = self._status.stage, self._status.fraction
            self.bar.setRange(0, 1000 if fraction else 0)
            self.bar.setValue(int(fraction * 1000))
            done = f" {fraction:.0%}" if fraction else ""
            self.status.show_message(f"{stage}…{done} ({elapsed})", "busy")
        elif not self._wait.isActive():
            self._clock.stop()

    def shutdown(self) -> None:
        self._reading = None
        self._stop_preview()
        self._burning.set()
        self._font_timer.stop()
        self._clock.stop()


if __name__ == "__main__":  # python -m queimar_legenda.ui
    from featherbox_kit.qt.host import StandaloneContext, run_page

    raise SystemExit(
        run_page(BurnPage, StandaloneContext("queimar_legenda"), title="Queimar legenda no vídeo")
    )
