"""Tela do corte de vídeo: mostra onde o corte cai antes de liberar o botão."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QRadioButton,
    QVBoxLayout,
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

from . import logic
from .timeline import Timeline

_log = logging.getLogger(__name__)
_EXTENSIONS = ("mp4", "m4v", "mov", "mkv", "webm", "ts", "mts", "m2ts", "avi", "flv", "wmv", "mpg")
_EXTENSIONS += ("mpeg", "3gp")
_WAIT = 300  # ms sem mudanças antes de buscar as imagens
_EXACT = "exato"
_PICTURE = (300, 200)  # espaço de cada imagem, em pixels
_LOCATION = (
    "Este vídeo guarda o local da gravação, que pode continuar no corte. Para tirar, use a "
    "ferramenta Limpar metadados."
)


def _explain(error: Exception) -> str:
    """Mensagem para o usuário; de um erro inesperado, só o tipo vai para o log."""
    if isinstance(error, logic.CutError | media.MediaError | FileError):
        return str(error)
    _log.error("Falha inesperada no corte: %s", type(error).__name__)
    if isinstance(error, OSError):
        return "Não foi possível ler ou gravar o arquivo. Confira a pasta e a permissão."
    return "Erro inesperado. Tente de novo."


def _seconds(value: float) -> str:
    return f"{value:.1f}".replace(".", ",") + " s"


class _Picture(QLabel):
    """Um quadro do vídeo, ou o texto que explica por que ele não está ali."""

    def __init__(self, name: str) -> None:
        super().__init__()
        self.setAccessibleName(name)
        self.setFixedSize(*_PICTURE)  # fixo: a tela não pula a cada imagem
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setWordWrap(True)
        self.setProperty("role", "muted")

    def show_png(self, data: bytes) -> bool:
        picture = QPixmap()
        if not picture.loadFromData(data, "PNG"):
            self.setText("A imagem não pôde ser mostrada.")
            return False
        self.setPixmap(
            picture.scaled(
                self.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )
        return True


class CutPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.source: logic.Source | None = None
        self.plan: logic.Plan | None = None  # o que está na tela; é o que será cortado
        self.task: asyncio.Task | None = None  # corte em andamento
        # Cada leitura e cada prévia tem o próprio cancelamento; acionado, a resposta é descartada.
        self._reading: threading.Event | None = None
        self._looking = threading.Event()
        self._cutting = threading.Event()
        self._status = logic.Status()
        self._started = 0.0
        self._seen = False  # o primeiro quadro do plano atual está na tela
        self._requested: dict[str, str] = {}

        self._build_file()
        self._build_range()
        self._build_cut()
        self.body.addStretch(1)

        self._wait = QTimer(self)
        self._wait.setSingleShot(True)
        self._wait.setInterval(_WAIT)
        self._wait.timeout.connect(self._look)
        self._clock = QTimer(self)
        self._clock.setInterval(200)
        self._clock.timeout.connect(self._tick)
        self._update_buttons()

    # -- montagem -------------------------------------------------------------
    def _build_file(self) -> None:
        card = Card("Vídeo")
        self.drop = FileDropArea("Arraste um vídeo aqui ou clique para escolher", _EXTENSIONS)
        self.drop.files_selected.connect(lambda paths: self.open_file(paths[0]))
        self.file_label = muted("Nenhum vídeo escolhido. O original nunca é alterado.")
        self.location = StatusLabel()
        self.read_bar = QProgressBar()
        self.read_bar.setRange(0, 0)  # o ffprobe não informa quanto já leu
        self.read_bar.setAccessibleName("Leitura do vídeo")
        self.read_bar.hide()
        self.read_status = StatusLabel()
        self.stop_reading = button("Cancelar leitura", icon="stop")
        self.stop_reading.clicked.connect(self.cancel_reading)
        for widget in (self.drop, self.file_label, self.location, self.read_bar, self.read_status):
            card.body.addWidget(widget)
        card.body.addLayout(row(self.stop_reading))
        self.body.addWidget(card)

    def _build_range(self) -> None:
        self.range_card = card = Card("Trecho")
        self.timeline = Timeline()
        self.timeline.start_moved.connect(lambda t: self.start.setText(media.format_time(t)))
        self.timeline.end_moved.connect(lambda t: self.end.setText(media.format_time(t)))
        card.body.addWidget(self.timeline)
        self.legend = muted("")
        card.body.addWidget(self.legend)

        self.start, self.end = QLineEdit(), QLineEdit()
        self.start_error, self.end_error = StatusLabel(), StatusLabel()
        grid = QGridLayout()
        grid.setColumnStretch(2, 1)
        for line, (name, field, error) in enumerate(
            (("Início", self.start, self.start_error), ("Fim", self.end, self.end_error))
        ):
            label = QLabel(name)
            label.setBuddy(field)
            field.setAccessibleName(f"{name} do trecho")
            field.setPlaceholderText("horas:minutos:segundos")
            field.setFixedWidth(190)
            field.textChanged.connect(self._changed)
            grid.addWidget(label, line, 0)
            grid.addWidget(field, line, 1)
            grid.addWidget(error, line, 2)
        card.body.addLayout(grid)

        self.modes = QButtonGroup(self)
        self.options = {name: QRadioButton() for name in (*logic.SNAPS, _EXACT)}
        for option in self.options.values():
            self.modes.addButton(option)
            card.body.addWidget(option)
        self.options["anterior"].setChecked(True)
        self.modes.buttonToggled.connect(lambda _, checked: self._changed() if checked else None)
        self.only_exact = muted("")
        card.body.addWidget(self.only_exact)
        self.gpu = HardwareOption(self.ctx)  # só o corte exato recodifica
        self.gpu.allow(False)
        self.options[_EXACT].toggled.connect(self.gpu.allow)
        card.body.addWidget(self.gpu)

        self.real = StatusLabel()
        self.notes = muted("")
        card.body.addWidget(self.real)
        card.body.addWidget(self.notes)
        self.first = _Picture("Primeiro quadro do corte")
        self.last = _Picture("Último quadro do corte")
        pictures = QHBoxLayout()
        pictures.setSpacing(16)
        for title, picture in (("Primeiro quadro", self.first), ("Último quadro", self.last)):
            column = QVBoxLayout()
            column.addWidget(QLabel(title))
            column.addWidget(picture)
            pictures.addLayout(column)
        pictures.addStretch(1)
        card.body.addLayout(pictures)
        card.hide()
        self.body.addWidget(card)

    def _build_cut(self) -> None:
        self.cut_card = card = Card("Salvar")
        self.cut_button = button("Cortar e salvar…", "primary", "save")
        self.cut_button.clicked.connect(self.start_cut)
        self.cancel_button = button("Cancelar corte", icon="stop")
        self.cancel_button.clicked.connect(self.cancel_cut)
        card.body.addLayout(row(self.cut_button, self.cancel_button))
        self.bar = QProgressBar()
        self.bar.setAccessibleName("Andamento do corte")
        self.bar.hide()
        self.status = StatusLabel()
        card.body.addWidget(self.bar)
        card.body.addWidget(self.status)
        card.hide()
        self.body.addWidget(card)

    # -- arquivo --------------------------------------------------------------
    def apply_params(self, params: dict[str, Any]) -> None:
        if self._busy():
            return
        given = {name: str(params[name]) for name in ("inicio", "fim") if params.get(name)}
        if self.source:
            self._fill(given)
        elif given:
            self._requested = given
            names = {"inicio": "início", "fim": "fim"}
            text = ", ".join(f"{names[name]} em {value}" for name, value in given.items())
            self.read_status.show_message(f"Pedido: {text}. Escolha o vídeo para continuar.")

    def _fill(self, given: dict[str, str]) -> None:
        if "inicio" in given:
            self.start.setText(given["inicio"])
        if "fim" in given:
            self.end.setText(given["fim"])

    def open_file(self, path: Path) -> None:
        if self._busy():
            return
        self.cancel_reading()
        self._forget_plan()
        self.source = None
        self.range_card.hide()
        self.cut_card.hide()
        self.location.clear()
        self.status.clear()
        self.file_label.setText(Path(path).name)
        cancel = self._reading = threading.Event()
        self._started = time.monotonic()
        self.read_bar.show()
        self._clock.start()
        self._tick()
        self._update_buttons()

        def done(source: logic.Source) -> None:
            if self._finish_reading(cancel):
                self._show_source(source)

        def failed(error: Exception) -> None:
            if self._finish_reading(cancel):
                self.read_status.show_message(_explain(error), "error")

        self.ctx.run_async(
            asyncio.to_thread(logic.open_source, Path(path), cancel=cancel), done, failed
        )

    def _finish_reading(self, cancel: threading.Event) -> bool:
        """Se a resposta ainda interessa: outro arquivo ou um cancelamento a descarta."""
        if cancel.is_set() or self._reading is not cancel:
            return False
        self._end_reading()
        return True

    def _end_reading(self) -> None:
        self._reading = None
        self.read_bar.hide()
        self.read_status.clear()
        self._update_buttons()

    def cancel_reading(self) -> None:
        if self._reading is None:
            return
        self._reading.set()
        self._end_reading()
        self.file_label.setText("Nenhum vídeo escolhido. O original nunca é alterado.")
        self.read_status.show_message("Leitura cancelada.")

    def _show_source(self, source: logic.Source) -> None:
        self.source = source
        info = source.info
        size = f"{info.size / 1_000_000:.1f}".replace(".", ",")
        self.file_label.setText(
            f"{info.path.name}\nDuração: {media.format_time(info.duration)}. Tamanho: {size} MB."
        )
        self.location.show_message(_LOCATION if source.has_location else "", "warn")
        self.timeline.set_video(info.duration, source.keyframes)
        marks = " Os riscos são os quadros-chave." if source.keyframes else ""
        self.legend.setText(
            f"Em cima, o trecho pedido; embaixo, o corte real.{marks} Clique ou arraste. No "
            "teclado, as setas movem o início e, com Shift, o fim."
        )
        only_exact = bool(source.copy_problem)
        for name in logic.SNAPS:
            self.options[name].setEnabled(not only_exact)
        self.options[_EXACT if only_exact else "anterior"].setChecked(True)
        self.only_exact.setText(source.copy_problem)
        self.only_exact.setVisible(only_exact)
        self.start.setText(media.format_time(0))
        self.end.setText(media.format_time(int(info.duration * 1000) / 1000))
        self._fill(self._requested)
        self._requested = {}
        self.range_card.show()
        self.cut_card.show()
        self.gpu.check()
        self._changed()

    # -- trecho ---------------------------------------------------------------
    def _times(self) -> tuple[float, float] | None:
        found = []
        for field, error in ((self.start, self.start_error), (self.end, self.end_error)):
            try:
                found.append(media.parse_time(field.text()))
                error.clear()
            except media.MediaError as problem:
                error.show_message(str(problem), "error")
        return (found[0], found[1]) if len(found) == 2 else None

    def _forget_plan(self) -> None:
        self._looking.set()
        self.plan, self._seen = None, False
        self.timeline.set_real(None)
        self.real.clear()
        self.notes.clear()
        self.notes.hide()
        self.first.clear()
        self.last.clear()

    def _changed(self) -> None:
        if self.source is None or self._busy():
            return
        self._forget_plan()
        self._wait.stop()
        self.status.clear()
        asked = self._times()
        self.timeline.set_asked(asked)
        self._name_options(asked)
        if asked:
            self.real.show_message("Calculando onde o corte cai…", "busy")
            self._wait.start()
        self._update_buttons()

    def _name_options(self, asked: tuple[float, float] | None) -> None:
        """Os tempos de cada opção aparecem quando o plano fica pronto."""
        self.options["anterior"].setText("Começar no quadro-chave anterior")
        self.options["seguinte"].setText("Começar no quadro-chave seguinte")
        exact = f" em {media.format_time(asked[0])}" if asked else " no instante pedido"
        self.options[_EXACT].setText(f"Corte exato: começar{exact}, recodificando o vídeo")

    def _look(self) -> None:
        asked = self._times()
        if self.source is None or asked is None:
            return
        self._looking = threading.Event()
        mode = next(name for name, option in self.options.items() if option.isChecked())
        self.ctx.run_async(
            self._study(self.source, asked, mode, self._looking), None, self._study_failed
        )

    async def _study(
        self,
        source: logic.Source,
        asked: tuple[float, float],
        mode: str,
        cancel: threading.Event,
    ) -> None:
        """Calcula o corte e busca as imagens. Fora da thread da tela, tudo o que demora."""
        exact = mode == _EXACT
        snap = "anterior" if exact else mode
        try:
            plan = await asyncio.to_thread(logic.plan, source, *asked, exact=exact, snap=snap)
        except Exception as error:
            if not cancel.is_set():
                self.real.show_message(_explain(error), "error")
            return
        if cancel.is_set():
            return
        self._show_plan(plan)
        for picture, moment in ((self.first, plan.start), (self.last, None)):
            picture.setText("Buscando a imagem…")
            try:
                if moment is None:
                    moment = await asyncio.to_thread(logic.last_frame, source, plan)
                data = await asyncio.to_thread(
                    logic.preview, source, moment, cancel=cancel, max_side=_PICTURE[0]
                )
            except Exception as error:
                if cancel.is_set():
                    return
                picture.setText(_explain(error))
                continue
            if cancel.is_set():
                return
            if picture.show_png(data) and picture is self.first:
                self._seen = True
            self._update_buttons()

    def _study_failed(self, error: Exception) -> None:
        self.real.show_message(_explain(error), "error")

    def _show_plan(self, plan: logic.Plan) -> None:
        self.plan = plan
        self.timeline.set_real((plan.start, plan.end))
        for name, moment in (("anterior", plan.earlier), ("seguinte", plan.later)):
            if moment is not None:
                self.options[name].setText(
                    f"Começar em {media.format_time(moment)}, no quadro-chave {name}"
                )
        moved = plan.start - plan.asked_start
        where = f"Vai começar em {media.format_time(plan.start)}"
        if abs(moved) >= 0.05:
            side = "depois" if moved > 0 else "antes"
            where += f" ({_seconds(abs(moved))} {side} do pedido)"
        self.real.show_message(
            f"{where} e terminar em {media.format_time(plan.end)}. "
            f"Duração: {media.format_time(plan.end - plan.start)}.",
            "ok" if abs(moved) < 0.05 else "warn",
        )
        self.notes.setText("\n".join(plan.notes))
        self.notes.setVisible(bool(plan.notes))

    # -- corte ----------------------------------------------------------------
    def _busy(self) -> bool:
        return self.task is not None

    def _update_buttons(self) -> None:
        busy = self._busy()
        self.stop_reading.setVisible(self._reading is not None)
        self.cut_button.setEnabled(self.plan is not None and self._seen and not busy)
        self.cancel_button.setVisible(busy)
        self.drop.setEnabled(not busy)
        self.range_card.setEnabled(not busy)

    def start_cut(self) -> None:
        source, plan = self.source, self.plan
        if source is None or plan is None or not self._seen or self._busy():
            return
        chosen = dialogs.ask_save_path(self, logic.suggested_name(source, plan))
        if not chosen:
            return
        target = Path(chosen)
        if same_file(target, source.info.path):
            self.status.show_message(
                "O arquivo original nunca é alterado. Escolha outro destino.", "error"
            )
            return
        self._cutting = threading.Event()
        self._status = logic.Status("Cortando")
        self._started = time.monotonic()
        self.bar.setRange(0, 0)
        self.bar.show()
        self.ctx.set_signal("busy", "Cortando vídeo")
        self.task = self.ctx.run_async(
            asyncio.to_thread(
                *(self._cut, source, plan, target, self._status, self._cutting),
                plan.exact and self.gpu.chosen(),
            ),
            lambda result: self._cut_done(target, plan, result),
            self._cut_failed,
        )
        self._clock.start()
        self._tick()
        self._update_buttons()

    def _cut(
        self,
        source: logic.Source,
        plan: logic.Plan,
        target: Path,
        status: logic.Status,
        cancel: threading.Event,
        gpu: bool = False,
    ) -> logic.Result:
        # A gravação inteira fica na thread: se a tela fechar, é ela que apaga o parcial.
        with self.ctx.files.saving_to(target, replace=True) as partial:  # o diálogo já perguntou
            result = logic.cut(source, plan, partial, status=status, cancel=cancel, gpu=gpu)
            if cancel.is_set():
                raise logic.Cancelled("Operação cancelada.")
            return result

    def cancel_cut(self) -> None:
        if self._busy():
            self._cutting.set()
            self.status.show_message("Cancelando…", "busy")

    def _end_cut(self) -> None:
        self.task = None
        self.bar.hide()
        self.ctx.clear_signal()
        self._update_buttons()

    def _cut_done(self, target: Path, plan: logic.Plan, result: logic.Result) -> None:
        self._end_cut()
        extra = result.notes[len(plan.notes) :]
        self.status.show_message(
            "\n".join(
                [
                    f"Salvo em {target}",
                    f"Começa em {media.format_time(result.start)} do original e dura "
                    f"{media.format_time(result.duration)}.",
                    *extra,
                ]
            ),
            "ok",
        )
        self.ctx.notify("Cortar vídeo", "O trecho foi salvo.")

    def _cut_failed(self, error: Exception) -> None:
        self._end_cut()
        if isinstance(error, logic.Cancelled):
            self.status.show_message("Corte cancelado. Nada foi salvo.")
        else:
            self.status.show_message(_explain(error), "error")

    def _tick(self) -> None:
        """Andamento da leitura ou do corte; sem porcentagem, mostra o tempo decorrido."""
        elapsed = f"{int(time.monotonic() - self._started)} s"
        if self._reading is not None:
            self.read_status.show_message(f"Lendo o vídeo inteiro… {elapsed}", "busy")
        elif self._busy():
            if self._cutting.is_set():
                return
            stage, fraction = self._status.stage, self._status.fraction
            self.bar.setRange(0, 1000 if fraction else 0)
            self.bar.setValue(int(fraction * 1000))
            done = f" {fraction:.0%}" if fraction else ""
            self.status.show_message(f"{stage}…{done} ({elapsed})", "busy")
        else:
            self._clock.stop()

    def shutdown(self) -> None:
        for cancel in (self._reading, self._looking, self._cutting):
            if cancel is not None:
                cancel.set()
        self._wait.stop()
        self._clock.stop()


if __name__ == "__main__":  # python -m cortar_video.ui
    from featherbox_kit.qt.host import StandaloneContext, run_page

    raise SystemExit(run_page(CutPage, StandaloneContext("cortar_video"), title="Cortar vídeo"))
