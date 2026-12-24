"""Tela da redução de ruído: ouvir um trecho, tratar o arquivo inteiro e salvar."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import multiprocessing
import threading
import time
from collections.abc import Callable, Coroutine, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QTime, QTimer
from PySide6.QtGui import QHideEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QLabel,
    QProgressBar,
    QRadioButton,
    QSlider,
    QTimeEdit,
)

from featherbox_kit.download import ModelError, downloaded_bytes
from featherbox_kit.files import FileError, same_file
from featherbox_kit.media import Info, format_time
from featherbox_kit.qt.model_card import ModelCard, ModelOffer
from featherbox_kit.qt.widgets import (
    Card,
    FileDropArea,
    StatusLabel,
    ToolPage,
    button,
    dialogs,
    muted,
    row,
)

from . import dsp, logic, model, player

_log = logging.getLogger(__name__)
_EXTENSIONS = (
    *("wav", "mp3", "m4a", "flac", "ogg", "opus", "aac", "wma", "aiff", "aif"),
    *("mp4", "m4v", "mov", "mkv", "webm", "ts", "mts", "m2ts", "avi"),
)
_METHODS = {"modelo": "Para voz (recomendado)", "rapido": "Rápido"}
_NO_FILE = "Nenhum arquivo escolhido. O original nunca é alterado."
_CANCELLED = "Cancelado. Nada foi gravado."


def _explain(error: Exception) -> str:
    """Mensagem para o usuário; de um erro inesperado, só o tipo vai para o log."""
    if isinstance(error, logic.NoiseError | ModelError | FileError):
        return str(error)
    _log.error("Falha inesperada na redução de ruído: %s", type(error).__name__)
    if isinstance(error, OSError):
        return (
            "Não foi possível ler ou gravar o arquivo. Confira o espaço em disco e se a pasta "
            "permite gravação."
        )
    return "Erro inesperado. Tente de novo."


def spent(seconds: float) -> str:
    return f"{math.ceil(seconds)} s" if seconds < 90 else f"{math.ceil(seconds / 60)} min"


def _clock(seconds: float) -> str:
    return format_time(seconds).partition(",")[0]  # sem os milésimos


async def _in_thread(stop: threading.Event, function: Callable[..., Any], /, *args, **options):
    """Se a tarefa for cancelada, espera a função parar: só então a pasta dela pode ser apagada."""
    running = asyncio.ensure_future(asyncio.to_thread(function, *args, **options))
    try:
        return await asyncio.shield(running)
    except asyncio.CancelledError:
        stop.set()
        await asyncio.wait([running])
        if not running.cancelled():
            running.exception()
        raise


@dataclass(eq=False)
class _Treated:
    """Som original e tratado, numa pasta temporária que some em ``close``."""

    choice: tuple  # opções com que foi feito
    folder: Path
    audio: logic.Audio
    path: Path
    _exit: contextlib.ExitStack
    _users: int = 0
    _closed: bool = False

    @contextlib.contextmanager
    def in_use(self) -> Iterator[None]:
        self._users += 1
        try:
            yield
        finally:
            self._users -= 1
            if self._closed:
                self.close()

    def close(self) -> None:
        """No Windows, um arquivo aberto não é apagado: espera quem ainda o lê."""
        self._closed = True
        if not self._users:
            self._exit.close()


class _Follow:
    """Andamento, cancelamento e mensagens de um cartão."""

    def __init__(self, card: Card, name: str, cancel: Callable[[], None]) -> None:
        self.cancel_button = button("Cancelar", icon="stop")
        self.cancel_button.clicked.connect(cancel)
        self.cancel_button.hide()
        self.bar = QProgressBar()
        self.bar.setAccessibleName(f"Andamento: {name}")
        self.bar.hide()
        self.status = StatusLabel()
        card.body.addWidget(self.bar)
        card.body.addWidget(self.status)
        card.body.addLayout(row(self.cancel_button))

    def show_busy(self, busy: bool) -> None:
        self.bar.setRange(0, 0)
        self.bar.setVisible(busy)
        self.cancel_button.setVisible(busy)


@dataclass(eq=False)
class _Job:
    signal: str
    follow: _Follow
    saving: bool = False
    status: logic.Status = field(default_factory=logic.Status)
    cancel: threading.Event = field(default_factory=threading.Event)
    started: float = field(default_factory=time.monotonic)
    stage: str = ""
    stage_started: float = 0.0


class NoisePage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.info: Info | None = None
        self.excerpt: _Treated | None = None
        self.whole: _Treated | None = None
        self.job: _Job | None = None  # o trabalho que interessa; os abandonados só terminam
        self.task: asyncio.Task | None = None
        self._reading: threading.Event | None = None
        self._listening: object | None = None  # pedido de som atual
        self._sound: tuple[_Treated, Path] | None = None  # o que está tocando
        self._offset = 0.0  # ponto do trecho em que o som começou ou parou, em segundos
        self._since = 0.0
        self._sounds = 0

        self._build_file()
        self.model_card = ModelCard(
            ctx,
            ModelOffer(
                "Modelo do método para voz",
                model.FILE.size,
                "Apache-2.0",
                f"huggingface.co/{model.REPOSITORY}",
            ),
            is_ready=lambda: model.locate(ctx.models_dir) is not None,
            partial_bytes=lambda: downloaded_bytes(ctx.models_dir / model.FOLDER, (model.FILE,)),
            download=lambda progress, cancel: model.download(ctx.models_dir, progress, cancel),
            remove=lambda: model.remove(ctx.models_dir),
        )
        self.model_card.ready_changed.connect(lambda _ready: self._update())
        self.body.addWidget(self.model_card)
        self._build_listen()
        self._build_whole()
        self.body.addStretch(1)

        self._timer = QTimer(self)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._tick)
        self._end_of_sound = QTimer(self)
        self._end_of_sound.setSingleShot(True)
        self._end_of_sound.timeout.connect(self.stop_sound)
        self._update()

    # -- montagem -------------------------------------------------------------
    def _build_file(self) -> None:
        card = Card("Áudio ou vídeo")
        self.drop = FileDropArea(
            "Arraste um áudio ou vídeo aqui ou clique para escolher", _EXTENSIONS
        )
        self.drop.files_selected.connect(lambda paths: self.open_file(paths[0]))
        self.file_label = muted(_NO_FILE)
        self.file_status = StatusLabel()
        self.track = QComboBox()
        self.track.setAccessibleName("Faixa de som")
        self.track.currentIndexChanged.connect(self._choice_changed)
        self.track_note = muted("Só a faixa escolhida é tratada e vai para o resultado.")
        for widget in (self.drop, self.file_label, self.file_status, self.track, self.track_note):
            card.body.addWidget(widget)
        card.body.addWidget(QLabel("Método"))
        group = QButtonGroup(self)
        self.methods = {name: QRadioButton(text) for name, text in _METHODS.items()}
        for name, note in (("modelo", logic.MUSIC_WARNING), ("rapido", logic.FAST_NOTE)):
            group.addButton(self.methods[name])
            card.body.addWidget(self.methods[name])
            card.body.addWidget(muted(note))
        self.methods["modelo"].setChecked(True)
        group.buttonToggled.connect(lambda _, checked: self._choice_changed() if checked else None)
        self.body.addWidget(card)

    def _build_listen(self) -> None:
        card = Card("Ouvir um trecho")
        self.warning = StatusLabel()
        self.warning.show_message(logic.QUALITY_WARNING, "warn")
        self.start = QTimeEdit()
        self.start.setDisplayFormat("HH:mm:ss")
        self.start.setAccessibleName("Início do trecho, em horas, minutos e segundos")
        self.start.timeChanged.connect(self._choice_changed)
        label = QLabel(f"Trecho de {logic.SAMPLE_SECONDS} s a partir de")
        label.setBuddy(self.start)
        self.prepare_button = button("Preparar trecho", icon="play")
        self.prepare_button.clicked.connect(self.prepare)
        self.listen_hint = muted("")
        card.body.addWidget(self.warning)
        card.body.addLayout(row(label, self.start, self.prepare_button))
        card.body.addWidget(self.listen_hint)
        self.sample_follow = _Follow(card, "trecho", self.cancel)

        self.strength_label = QLabel()
        self.strength = QSlider(Qt.Orientation.Horizontal)
        self.strength.setRange(0, 100)
        self.strength.setPageStep(5)
        self.strength.setValue(logic.DEFAULT_STRENGTH)
        self.strength.setAccessibleName("Intensidade da redução, de 0 a 100")
        self.strength.valueChanged.connect(self._strength_changed)
        self.strength_label.setBuddy(self.strength)
        card.body.addWidget(self.strength_label)
        card.body.addWidget(self.strength)
        card.body.addWidget(
            muted(
                "0 é o som original e 100 é só o som tratado. Mudar a intensidade não exige tratar "
                "de novo. Use 100 só com ruído muito forte e constante."
            )
        )
        self.original_button = button("Ouvir original")
        self.original_button.clicked.connect(lambda: self.listen(treated=False))
        self.treated_button = button("Ouvir tratado")
        self.treated_button.clicked.connect(lambda: self.listen(treated=True))
        self.stop_button = button("Parar som", icon="stop")
        self.stop_button.clicked.connect(self.stop_sound)
        card.body.addLayout(row(self.original_button, self.treated_button, self.stop_button))
        self.sound_status = StatusLabel()
        card.body.addWidget(self.sound_status)
        self.body.addWidget(card)
        self._show_strength()

    def _build_whole(self) -> None:
        card = Card("Arquivo inteiro")
        card.body.addWidget(
            muted(
                "O arquivo é tratado uma vez. Depois, ouça qualquer ponto, ajuste a intensidade e "
                "salve. O som em tratamento fica numa pasta temporária, apagada ao trocar de "
                "arquivo ou fechar."
            )
        )
        self.run_button = button("Tratar arquivo inteiro", "primary", "play")
        self.run_button.clicked.connect(self.treat)
        self.save_button = button("Salvar", "primary", "save")
        self.save_button.clicked.connect(self.save)
        self.format = QComboBox()
        self.format.setAccessibleName("Formato do resultado")
        card.body.addLayout(row(self.run_button, self.save_button, self.format))
        self.run_hint = muted("")  # por que o botão está desligado
        card.body.addWidget(self.run_hint)
        self.whole_follow = _Follow(card, "arquivo inteiro", self.cancel)
        self.body.addWidget(card)

    # -- arquivo --------------------------------------------------------------
    def apply_params(self, params: dict[str, Any]) -> None:
        value = params.get("intensidade")
        if self.job is None and type(value) is int and 0 <= value <= 100:
            self.strength.setValue(value)

    def open_file(self, path: Path) -> None:
        """Troca o arquivo: cancela o trabalho em andamento e apaga o som do anterior."""
        path = Path(path)
        self._abandon()
        self._discard()
        self.info = None
        for label in (self.sample_follow.status, self.whole_follow.status, self.sound_status):
            label.clear()
        self.file_label.setText(path.name)
        self.file_status.show_message("Lendo o arquivo…", "busy")
        reading = self._reading = threading.Event()

        def done(info: Info) -> None:
            if self._reading is reading:
                self._reading = None
                self._show_file(path, info)

        def failed(error: Exception) -> None:
            if self._reading is reading:
                self._reading = None
                self.file_status.show_message(_explain(error), "error")
                self._update()

        self.ctx.run_async(_in_thread(reading, logic.read_info, path, cancel=reading), done, failed)
        self._update()

    def _show_file(self, path: Path, info: Info) -> None:
        self.file_status.clear()
        kind = "Vídeo" if info.video else "Áudio"
        self.file_label.setText(f"{path.name}\n{kind} de {_clock(info.duration)}.")
        with _quiet(self.track, self.start, self.format):
            self.track.clear()
            for number, stream in enumerate(info.audios, 1):
                language = f", {stream.language}" if stream.language else ""
                channels = f"{stream.channels} canais" if stream.channels > 1 else "1 canal"
                self.track.addItem(f"Faixa {number}{language}, {channels}")
            last = min(max(0, math.ceil(info.duration) - 1), 24 * 3600 - 1)
            self.start.setTime(QTime(0, 0))
            self.start.setMaximumTime(QTime(0, 0).addSecs(last))
            self.format.clear()
            for suffix in logic.output_suffixes(info):
                self.format.addItem(suffix[1:].upper(), suffix)
        self.info = info
        self._update()

    # -- opções ---------------------------------------------------------------
    def _method(self) -> str:
        return next(name for name, option in self.methods.items() if option.isChecked())

    def _start(self) -> int:
        return QTime(0, 0).secsTo(self.start.time())

    def _choice(self) -> tuple[str, int]:
        return self._method(), max(0, self.track.currentIndex())

    def _whole(self) -> _Treated | None:
        """O arquivo inteiro já tratado, se foi com as opções que estão na tela."""
        whole = self.whole
        return whole if whole is not None and whole.choice == self._choice() else None

    def _heard(self) -> tuple[_Treated, float] | None:
        """O que os botões de ouvir tocam e em que segundo começa."""
        if whole := self._whole():
            return whole, self._start()
        if self.excerpt is not None and self.excerpt.choice == (*self._choice(), self._start()):
            return self.excerpt, 0.0
        return None

    def _problem(self) -> str:
        """Por que ainda não dá para tratar; vazio se der."""
        if self.info is None:
            return "Lendo o arquivo…" if self._reading else "Escolha um arquivo para começar."
        if self._method() == "modelo" and not self.model_card.ready:
            return "Falta o modelo: baixe-o no cartão acima ou escolha o método rápido."
        return ""

    def _choice_changed(self) -> None:
        self.stop_sound()
        self.sample_follow.status.clear()  # falava do trecho anterior
        self._update()

    def _update(self) -> None:
        job, problem = self.job, self._problem()
        free = job is None
        whole, heard = self._whole(), self._heard()
        for option in self.methods.values():
            option.setEnabled(free)
        several = self.track.count() > 1 and self.info is not None
        self.track.setVisible(several)
        self.track_note.setVisible(several)
        self.track.setEnabled(free)
        self.start.setEnabled(free and self.info is not None)
        self.prepare_button.setVisible(whole is None)
        self.prepare_button.setEnabled(free and not problem and heard is None)
        self.listen_hint.setText(self._listen_hint(problem, whole, heard))
        self.listen_hint.setVisible(bool(self.listen_hint.text()))
        can_play = player.available()
        for widget in (self.original_button, self.treated_button, self.stop_button):
            widget.setVisible(can_play)
        self.original_button.setEnabled(heard is not None)
        self.treated_button.setEnabled(heard is not None)
        self.stop_button.setEnabled(self._listening is not None)
        self.strength.setEnabled(free or not job.saving)

        self.run_button.setEnabled(free and not problem and whole is None)
        self.save_button.setEnabled(free and whole is not None)
        self.format.setVisible(self.format.count() > 1 and self.info is not None)
        self.format.setEnabled(free)
        self.run_hint.setText(problem if free else "")
        self.run_hint.setVisible(bool(self.run_hint.text()))
        self.model_card.remove_button.setEnabled(free or job.saving)
        if job:
            self.ctx.set_signal("busy", job.signal)
        else:
            self.ctx.clear_signal()

    def _listen_hint(self, problem: str, whole: Any, heard: Any) -> str:
        if not player.available():
            return "Ouvir pela tela só funciona no Windows."
        if self.job is not None:
            return ""
        if problem:
            return problem
        if whole is not None:
            return "O arquivo inteiro já foi tratado: escolha um ponto e ouça."
        return "" if heard else "Prepare o trecho para comparar o som original com o tratado."

    def _show_strength(self) -> None:
        self.strength_label.setText(f"Intensidade: {self.strength.value()}%")

    def _strength_changed(self) -> None:
        self._show_strength()
        self._silence(keep=True)

    def on_show(self) -> None:
        self.model_card.refresh()
        self._update()

    # -- tratamento -----------------------------------------------------------
    def prepare(self) -> None:
        """Trata só o trecho escolhido, para ouvir antes."""
        if self.job is not None or self._problem() or self._heard():
            return
        self._drop_excerpt()
        start = self._start()
        job = _Job("Preparando trecho", self.sample_follow)
        choice = (*self._choice(), start)

        def done(treated: _Treated) -> None:
            self.excerpt = treated
            job.follow.status.show_message(
                "Trecho pronto. Alterne entre o original e o tratado: o som continua do mesmo "
                "ponto.",
                "ok",
            )

        work = self._treat(job, choice, start=start, seconds=logic.SAMPLE_SECONDS)
        self._begin(job, work, done, lambda treated: treated.close())

    def treat(self) -> None:
        if self.job is not None or self._problem() or self._whole():
            return
        self._drop_whole()  # antes, para não ocupar o disco duas vezes
        job = _Job("Reduzindo ruído", self.whole_follow)

        def done(treated: _Treated) -> None:
            self._drop_excerpt()
            self.sample_follow.status.clear()
            self.whole = treated
            took = spent(time.monotonic() - job.started)
            job.follow.status.show_message(
                f"Arquivo tratado em {took}. Ainda não salvo: ouça, ajuste a intensidade e salve.",
                "ok",
            )
            self.ctx.notify("Reduzir ruído", "O arquivo foi tratado. Ouça antes de salvar.")

        self._begin(job, self._treat(job, self._choice()), done, lambda treated: treated.close())

    async def _treat(self, job: _Job, choice: tuple, **excerpt: float) -> _Treated:
        info, method, track = self.info, choice[0], choice[1]
        with contextlib.ExitStack() as stack:
            folder = stack.enter_context(self.ctx.files.temp_dir())
            follow = {"status": job.status, "cancel": job.cancel}
            audio = await _in_thread(
                job.cancel, logic.extract, info.path, folder, track=track, **excerpt, **follow
            )
            path = await _in_thread(
                job.cancel,
                logic.clean,
                audio,
                folder,
                method=method,
                models_dir=self.ctx.models_dir,
                **follow,
            )
            if job.cancel.is_set():
                raise logic.Cancelled(_CANCELLED)
            return _Treated(choice, folder, audio, path, stack.pop_all())

    def _begin(
        self,
        job: _Job,
        work: Coroutine[Any, Any, Any],
        done: Callable[[Any], None],
        discard: Callable[[Any], None] = lambda _result: None,
    ) -> None:
        def finished(result: Any) -> None:
            if self.job is not job:
                discard(result)
                return
            done(result)
            self._end()

        def failed(error: Exception) -> None:
            if self.job is not job:
                return
            self._end()
            if isinstance(error, logic.Cancelled):
                job.follow.status.show_message(_CANCELLED)
            else:
                job.follow.status.show_message(_explain(error), "error")

        self.job = job
        job.follow.show_busy(True)
        self.task = self.ctx.run_async(work, finished, failed)
        self._timer.start()
        self._tick()
        self._update()
        job.follow.cancel_button.setFocus()  # o botão clicado desligou e perderia o foco

    def _end(self) -> None:
        job, self.job, self.task = self.job, None, None
        self._timer.stop()
        focused = job.follow.cancel_button.hasFocus()
        job.follow.show_busy(False)
        self._update()
        if focused:
            choices = (self.treated_button, self.save_button, self.prepare_button, self.run_button)
            if job.follow is self.whole_follow:
                choices = (self.save_button, self.run_button)
            next((b for b in choices if b.isEnabled()), self.drop).setFocus()

    def cancel(self) -> None:
        if self.job is not None:
            self.job.cancel.set()
            self.job.follow.status.show_message("Cancelando…", "busy")

    def _abandon(self) -> None:
        """Cancela sem esperar: o que vier desse trabalho será descartado."""
        if self._reading is not None:
            self._reading.set()
            self._reading = None
        if self.job is not None:
            self.job.cancel.set()
            self._end()

    def _tick(self) -> None:
        job = self.job
        if job is None or job.cancel.is_set():
            return
        now, stage, fraction = time.monotonic(), job.status.stage, job.status.fraction
        if stage != job.stage:
            job.stage, job.stage_started = stage, now
        text, elapsed = stage or "Preparando", now - job.stage_started
        if 0 < fraction < 1:
            job.follow.bar.setRange(0, 1000)
            job.follow.bar.setValue(round(fraction * 1000))
            text += f": {fraction:.0%}"
            # O tempo restante só aparece depois de medido neste computador, com este arquivo.
            if elapsed >= 5 and fraction >= 0.05:
                text += f". Falta cerca de {spent(elapsed * (1 - fraction) / fraction)}"
        else:
            job.follow.bar.setRange(0, 0)
        job.follow.status.show_message(f"{text} ({int(now - job.started)} s até agora).", "busy")

    # -- som ------------------------------------------------------------------
    def listen(self, *, treated: bool) -> None:
        """Toca o trecho. Se já havia som, continua do mesmo ponto, com a outra versão."""
        heard = self._heard()
        if heard is None or not player.available():
            return
        source, base = heard
        self._silence(keep=True)
        length = min(logic.SAMPLE_SECONDS, source.audio.samples / dsp.RATE - base)
        if self._offset > length - 0.3:
            self._offset = 0.0
        offset, request = self._offset, object()
        self._listening = request
        self._sounds += 1
        wav = source.folder / f"ouvir-{self._sounds}.wav"
        strength = self.strength.value() if treated else 0

        async def mix() -> None:
            with source.in_use():
                arguments = (source.audio, source.path, strength, base + offset)
                await _in_thread(
                    threading.Event(), logic.mix_sample, *arguments, length - offset, wav
                )

        def ready(_result: None) -> None:
            if self._listening is not request:
                _delete(wav)
                return
            try:
                player.play(wav)
            except RuntimeError as error:
                failed(error)
                return
            self._sound, self._since = (source, wav), time.monotonic()
            self._end_of_sound.start(math.ceil((length - offset) * 1000))
            name = f"tratado, com {strength}% de intensidade" if treated else "original"
            self.sound_status.show_message(f"Tocando o som {name}.", "busy")

        def failed(error: Exception) -> None:
            _delete(wav)
            if self._listening is request:
                self._silence()
                refused = isinstance(error, RuntimeError)
                self.sound_status.show_message(
                    "O Windows não conseguiu tocar o som." if refused else _explain(error), "error"
                )

        self.ctx.run_async(mix(), ready, failed)
        self._update()

    def stop_sound(self) -> None:
        self._silence()

    def _silence(self, *, keep: bool = False) -> None:
        """Para o som. Com ``keep``, o próximo pedido continua do ponto em que ele estava."""
        if self._sound is not None:
            player.stop()
            _delete(self._sound[1])
            self._offset += time.monotonic() - self._since
            self._sound = None
        self._end_of_sound.stop()
        if not keep:
            self._offset = 0.0
        if self._listening is not None:
            self._listening = None
            self.sound_status.clear()
            self._update()

    # -- gravação -------------------------------------------------------------
    def save(self) -> None:
        whole = self._whole()
        if self.job is not None or whole is None:
            return
        source, suffix = self.info.path, self.format.currentData()
        chosen = dialogs.ask_save_path(self, f"{source.stem}-sem-ruido{suffix}")
        if not chosen:
            return
        destination, status = Path(chosen), self.whole_follow.status
        suffixes = logic.output_suffixes(self.info)
        if destination.suffix.lower() not in suffixes:
            status.show_message(f"O nome precisa terminar em {' ou '.join(suffixes)}.", "error")
            return
        if same_file(destination, source):
            status.show_message(
                "O arquivo original nunca é alterado. Escolha outro nome ou outra pasta.", "error"
            )
            return
        strength = self.strength.value()
        job = _Job("Salvando arquivo tratado", self.whole_follow, saving=True)

        def write() -> logic.Result:
            # O diálogo já perguntou se podia substituir.
            with self.ctx.files.saving_to(destination, replace=True) as partial:
                result = logic.export(
                    whole.audio, whole.path, strength, partial, status=job.status, cancel=job.cancel
                )
                if job.cancel.is_set():
                    raise logic.Cancelled(_CANCELLED)
                return result

        async def work() -> logic.Result:
            with whole.in_use():
                return await _in_thread(job.cancel, write)

        def done(result: logic.Result) -> None:
            text = f"Salvo em {destination}\nDuração: {_clock(result.duration)}. "
            text += f"Intensidade: {strength}%."
            status.show_message("\n".join([text, *result.notes]), "ok")
            self.ctx.notify("Reduzir ruído", "O arquivo tratado foi salvo.")

        self._begin(job, work(), done)

    # -- encerramento ---------------------------------------------------------
    def _drop_excerpt(self) -> None:
        self._drop(self.excerpt)
        self.excerpt = None

    def _drop_whole(self) -> None:
        self._drop(self.whole)
        self.whole = None

    def _drop(self, treated: _Treated | None) -> None:
        if treated is None:
            return
        self._silence()
        treated.close()

    def _discard(self) -> None:
        self._silence()
        self._drop_excerpt()
        self._drop_whole()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        if not event.spontaneous():  # minimizar a janela não conta
            self.stop_sound()

    def shutdown(self) -> None:
        self._abandon()
        self._discard()
        self.model_card.shutdown()


@contextlib.contextmanager
def _quiet(*widgets: Any) -> Iterator[None]:
    """Preenche os campos sem avisar a tela a cada um."""
    for widget in widgets:
        widget.blockSignals(True)
    try:
        yield
    finally:
        for widget in widgets:
            widget.blockSignals(False)


def _delete(path: Path) -> None:
    with contextlib.suppress(OSError):  # se ainda estiver aberto, sai junto com a pasta
        path.unlink(missing_ok=True)


if __name__ == "__main__":  # python -m reduzir_ruido.ui
    multiprocessing.freeze_support()
    from featherbox_kit.qt.host import StandaloneContext, run_page

    context = StandaloneContext("reduzir_ruido", models_dir=logic.default_models_dir())
    raise SystemExit(run_page(NoisePage, context, title="Reduzir ruído"))
