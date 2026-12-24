"""Tela da legenda gravada na imagem: a prévia sai do mesmo desenho que vai para o vídeo."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from PySide6.QtCore import QTimer
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout

from featherbox_kit import media
from featherbox_kit.files import FileError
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

        self._build_files()
        self._build_style()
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
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
        for text, field in (
            ("Fonte", self.font_box),
            ("Tamanho, em % do lado menor da imagem", self.size_box),
            ("Posição", self.position_box),
        ):
            field.setMinimumWidth(320 if field is self.font_box else 130)
            field.setAccessibleName(text)
            form.addRow(text, field)
        card.body.addLayout(form)
        self.example = muted("")
        card.body.addWidget(self.example)
        self.body.addWidget(card)
        self._style_changed()

    # -- ffmpeg ---------------------------------------------------------------
    def showEvent(self, event) -> None:
        super().showEvent(event)
        QTimer.singleShot(0, self, self.check_tools)
        if self._fonts is None:
            self._fonts = iter(QFontDatabase.families())
            self._font_timer.start()

    def _add_fonts(self) -> None:
        """Um punhado por vez, para a lista de fontes não travar a tela: conferir todas passa de meio segundo."""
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
        self._update_buttons()

    def _set_video(self, path: Path, *, look: bool) -> None:
        self.video, self.suggestion = path, None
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
        self.subtitle_label.setText(f"Legenda: {path.name}")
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
        self.subtitle, self.subtitle_path = subtitle, path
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
        for field in (self.font_box, self.size_box, self.position_box):
            field.setEnabled(not (own and self.keep.isChecked()))
        size = self.size_box.value()
        self.example.setText(
            f"Exemplo: {size:.1f}% dá letras de {1080 * size / 100:.0f} pixels de altura num vídeo "
            "de 1920 por 1080, deitado ou em pé.".replace(".", ",", 1)
        )
        self._update_buttons()

    # -- estado ---------------------------------------------------------------
    def _busy(self) -> bool:
        return self.task is not None

    def _update_buttons(self) -> None:
        self.stop_reading.setVisible(self._reading is not None)
        self.suggest.setVisible(self.suggestion is not None and self._reading is None)

    def shutdown(self) -> None:
        self._reading = None
        self._font_timer.stop()


if __name__ == "__main__":  # python -m queimar_legenda.ui
    from featherbox_kit.qt.host import StandaloneContext, run_page

    raise SystemExit(
        run_page(BurnPage, StandaloneContext("queimar_legenda"), title="Queimar legenda no vídeo")
    )
