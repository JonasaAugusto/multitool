"""Tela da separação de voz: testar e ouvir um trecho, separar a música inteira e salvar."""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import logging
import math
import multiprocessing
import threading
import time
from collections.abc import Callable, Coroutine, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSignalBlocker, QTime, QTimer
from PySide6.QtGui import QHideEvent
from PySide6.QtWidgets import QComboBox, QLabel, QProgressBar, QTimeEdit

from featherbox_kit.download import ModelError, downloaded_bytes
from featherbox_kit.files import FileError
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

from . import audio, catalog, logic
from .engine import RATE

_log = logging.getLogger(__name__)
SAMPLE_SECONDS = 20
_EXTENSIONS = (
    *("mp3", "wav", "flac", "m4a", "aac", "ogg", "opus", "wma", "aiff", "aif"),
    *("mp4", "m4v", "mov", "mkv", "webm", "avi"),
)


_SOUNDS = {"musica": "música", "voz": "voz", "instrumental": "instrumental"}  # audio.SOUNDS


def _can_play() -> bool:
    return importlib.util.find_spec("winsound") is not None


def _play(path: Path) -> None:
    """Começa a tocar e volta na hora. RuntimeError se o Windows recusar."""
    import winsound

    winsound.PlaySound(
        str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT
    )


def _stop_playing() -> None:
    import winsound

    winsound.PlaySound(None, 0)


def _explain(error: Exception) -> str:
    """Mensagem para o usuário; de um erro inesperado, só o tipo vai para o log."""
    if isinstance(error, logic.SeparationError | audio.AudioError | ModelError | FileError):
        return str(error)
    _log.error("Falha inesperada na separação de voz: %s", type(error).__name__)
    if isinstance(error, OSError):
        return "Não foi possível ler ou gravar. Confira o espaço em disco e o acesso à pasta."
    return "Erro inesperado. Tente de novo."


def _clock(seconds: float) -> str:
    return format_time(seconds).partition(",")[0]  # sem os milésimos


def _span(seconds: float) -> str:
    return f"{math.ceil(seconds)} s" if seconds < 90 else f"{math.ceil(seconds / 60)} min"


async def _in_thread(cancel: threading.Event, function: Callable[..., Any], /, *args, **options):
    """Roda fora da tela. Se a tarefa for encerrada, só sai depois que a função parar."""
    work = asyncio.ensure_future(asyncio.to_thread(function, *args, **options))
    try:
        return await asyncio.shield(work)
    except asyncio.CancelledError:
        cancel.set()
        with contextlib.suppress(Exception):
            await work
        raise


@dataclass(eq=False)
class _Result:
    """Música e voz sem compressão, numa pasta temporária que some em ``close``."""

    separated: logic.Separated
    track: int
    start: int | None  # segundo em que o trecho começa; None na música inteira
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
        """O Windows não apaga arquivo aberto: a pasta espera quem ainda a lê."""
        self._closed = True
        if not self._users:
            self._exit.close()


class _Progress:
    """Barra, mensagem e botão de cancelar, no fim de um cartão."""

    def __init__(self, card: Card, name: str, cancel: Callable[[], None]) -> None:
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.setAccessibleName(f"Andamento: {name}")
        self.message = StatusLabel()
        self.cancel_button = button("Cancelar", icon="stop")
        self.cancel_button.clicked.connect(cancel)
        card.body.addWidget(self.bar)
        card.body.addWidget(self.message)
        card.body.addLayout(row(self.cancel_button))
        self.show_busy(False)

    def show_busy(self, busy: bool) -> None:
        self.bar.setVisible(busy)
        self.cancel_button.setVisible(busy)


@dataclass(eq=False)
class _Job:
    signal: str
    progress: _Progress
    status: logic.Status = field(default_factory=logic.Status)
    cancel: threading.Event = field(default_factory=threading.Event)
    began: float = field(default_factory=time.monotonic)


class SeparationPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.model = catalog.CHOSEN
        self.model_card: ModelCard | None = None
        self.info: Info | None = None
        self._reading: threading.Event | None = None  # cancela a leitura em andamento
        self.job: _Job | None = None  # só o atual; os abandonados terminam sozinhos
        self.result: _Result | None = None
        self._request: object | None = None  # pedido de som atual, desde o clique
        self._playing: Path | None = None
        self._estimates: dict[int, float] = {}  # por faixa já testada: segundos da música inteira

        self._build_model()
        self._build_music()
        self._build_result()
        self.body.addStretch(1)
        self._timer = QTimer(self)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._tick)
        self._sound_end = QTimer(self)
        self._sound_end.setSingleShot(True)
        self._sound_end.timeout.connect(self.stop_sound)
        self._update()

    # -- montagem -------------------------------------------------------------
    def _build_model(self) -> None:
        model, ctx = self.model, self.ctx
        if model is None:
            card = Card("Modelo de separação")
            notice = StatusLabel()
            notice.show_message(logic.NOT_CHOSEN, "warn")
            card.body.addWidget(notice)
            self.body.addWidget(card)
            return
        card = self.model_card = ModelCard(
            ctx,
            ModelOffer(
                model.title,
                model.file.size,
                "descrita abaixo",
                f"huggingface.co/{model.repository}",
            ),
            is_ready=lambda: catalog.locate(model, ctx.models_dir) is not None,
            partial_bytes=lambda: downloaded_bytes(ctx.models_dir / model.folder, (model.file,)),
            download=lambda progress, cancel: catalog.download(
                model, ctx.models_dir, progress, cancel
            ),
            remove=lambda: catalog.remove(model, ctx.models_dir),
        )
        notes = muted(
            f"Licença: {model.license_note}\n"
            f"Dados de treino: {model.data_note}\n"
            f"Qualidade: {model.quality_note}"
        )
        # Antes do botão de baixar, para ser lido antes do clique.
        card.body.insertWidget(card.body.indexOf(card.details) + 1, notes)
        card.ready_changed.connect(lambda _ready: self._update())
        self.body.addWidget(card)

    def _build_music(self) -> None:
        card = Card("Música")
        self.drop = FileDropArea(
            "Arraste uma música ou um vídeo aqui ou clique para escolher", _EXTENSIONS
        )
        self.drop.files_selected.connect(lambda paths: self.open_file(paths[0]))
        self.file_label = muted("Nenhum arquivo escolhido. O original nunca é alterado.")
        self.file_status = StatusLabel()
        self.track = QComboBox()
        self.track.setAccessibleName("Faixa de som")
        self.track.currentIndexChanged.connect(self._choice_changed)
        self.track_note = muted("O arquivo tem mais de uma faixa de som. Só a escolhida é usada.")
        self.quality = StatusLabel()
        self.quality.show_message(logic.QUALITY_NOTE, "warn")
        self.start = QTimeEdit()
        self.start.setDisplayFormat("HH:mm:ss")
        self.start.setAccessibleName("Início do trecho, em horas, minutos e segundos")
        self.start.timeChanged.connect(self._choice_changed)
        start_label = QLabel(f"Trecho de {SAMPLE_SECONDS} s a partir de")
        start_label.setBuddy(self.start)
        self.test_button = button("Testar um trecho", "primary", "play")
        self.test_button.clicked.connect(self.test)
        self.whole_button = button("Separar a música inteira", icon="play")
        self.whole_button.clicked.connect(self.separate_whole)
        self.hint = muted("")
        for widget in (
            *(self.drop, self.file_label, self.file_status, self.track, self.track_note),
            self.quality,
        ):
            card.body.addWidget(widget)
        card.body.addLayout(row(start_label, self.start))
        card.body.addLayout(row(self.test_button, self.whole_button))
        card.body.addWidget(self.hint)
        self.separation = _Progress(card, "separação", self.cancel)
        self.body.addWidget(card)

    def _build_result(self) -> None:
        card = Card("Resultado")
        self.result_label = muted("")
        card.body.addWidget(self.result_label)
        self.listen_buttons = {name: button(f"Ouvir {text}") for name, text in _SOUNDS.items()}
        for name, control in self.listen_buttons.items():
            control.clicked.connect(lambda _checked=False, name=name: self.listen(name))
        self.stop_button = button("Parar som", icon="stop")
        self.stop_button.clicked.connect(self.stop_sound)
        card.body.addLayout(row(*self.listen_buttons.values(), self.stop_button))
        self.sound_message = StatusLabel()
        card.body.addWidget(self.sound_message)
        self.format = QComboBox()
        self.format.setAccessibleName("Formato das faixas")
        for name, kind in audio.FORMATS.items():
            self.format.addItem(kind.title, name)
        self.format.currentIndexChanged.connect(self._update)
        self.save_button = button("", "primary", "save")
        self.save_button.clicked.connect(self.save)
        card.body.addLayout(row(self.save_button, self.format))
        self.names_label = muted("")
        card.body.addWidget(self.names_label)
        self.saving = _Progress(card, "gravação", self.cancel)
        card.body.addWidget(
            muted(
                "A música e as faixas ficam numa pasta temporária, apagada ao trocar de arquivo ou "
                "fechar."
            )
        )
        self.body.addWidget(card)

    # -- arquivo --------------------------------------------------------------
    def open_file(self, path: Path) -> None:
        """Lê só as informações do arquivo. Nada é separado."""
        path = Path(path)
        self._abandon()
        self._drop_result()
        self._estimates.clear()
        self.separation.message.clear()
        self.saving.message.clear()
        self.info = None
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

        self.ctx.run_async(_in_thread(reading, audio.read_info, path, cancel=reading), done, failed)
        self._update()

    def _show_file(self, path: Path, info: Info) -> None:
        self.info = info
        self.file_status.clear()
        self.file_label.setText(f"{path.name}\nDuração: {_clock(info.duration)}.")
        with QSignalBlocker(self.track), QSignalBlocker(self.start):
            self.track.clear()
            for number, stream in enumerate(info.audios, 1):
                language = f", {stream.language}" if stream.language else ""
                channels = f"{stream.channels} canais" if stream.channels > 1 else "1 canal"
                self.track.addItem(f"Faixa {number}{language}, {channels}")
            last = min(max(0, math.ceil(info.duration) - 1), 24 * 3600 - 1)
            self.start.setTime(QTime(0, 0))
            self.start.setMaximumTime(QTime(0, 0).addSecs(last))
        self._update()

    # -- separação ------------------------------------------------------------
    def test(self) -> None:
        """Separa só o trecho escolhido, para ouvir e medir o tempo antes da música inteira."""
        if self.job is not None or self._problem() or self._current() is not None:
            return
        self._drop_result()
        track, start = self._track(), self._start()

        def done(result: _Result) -> None:
            self.result = result
            self._estimates[track] = logic.estimate(result.separated, self.info.duration)
            took = _span(result.separated.seconds)
            self.separation.message.show_message(f"Trecho separado em {took}.", "ok")

        self._separate("Separando um trecho", track, start, done)

    def separate_whole(self) -> None:
        track = self._track()
        if self.job is not None or self._problem() or self._whole_problem():
            return
        if self.result is not None and self.result.start is None:
            self._drop_result()  # de outra faixa; antes, para não ocupar o disco duas vezes

        def done(result: _Result) -> None:
            self._drop_result()  # o trecho ficou disponível até aqui
            self.result = result
            took = _span(result.separated.seconds)
            self.separation.message.show_message(
                f"Música separada em {took}. As faixas ainda não foram salvas.", "ok"
            )
            self.ctx.notify(self.ctx.manifest.name, "A música foi separada. Ouça e salve.")

        self._separate("Separando a música", track, None, done)

    def _separate(
        self, signal: str, track: int, start: int | None, done: Callable[[_Result], None]
    ) -> None:
        self.saving.message.clear()
        job = _Job(signal, self.separation)
        path, model, models_dir = self.info.path, self.model, self.ctx.models_dir
        part = {} if start is None else {"start": float(start), "seconds": float(SAMPLE_SECONDS)}

        async def work() -> _Result:
            with contextlib.ExitStack() as stack:
                folder = stack.enter_context(logic.workspace())
                separated = await _in_thread(
                    job.cancel,
                    logic.separate,
                    path,
                    folder,
                    model=model,
                    models_dir=models_dir,
                    track=track,
                    status=job.status,
                    cancel=job.cancel,
                    **part,
                )
                if job.cancel.is_set():
                    raise logic.Cancelled("Operação cancelada.")
                return _Result(separated, track, start, stack.pop_all())

        self._begin(job, work(), done, discard=lambda result: result.close())

    # -- som ------------------------------------------------------------------
    def listen(self, which: str) -> None:
        """Toca o mesmo trecho na versão ``which`` de ``audio.SOUNDS``; o som anterior para."""
        result = self._current()
        if result is None or not _can_play():
            return
        self.stop_sound()
        request = self._request = object()
        start = float(self._start()) if result.start is None else 0.0  # o trecho já começa nele

        async def prepare() -> Path:
            with result.in_use():
                return await _in_thread(
                    threading.Event(),
                    logic.sample,
                    result.separated,
                    which,
                    start=start,
                    seconds=float(SAMPLE_SECONDS),
                )

        def ready(path: Path) -> None:
            if self._request is not request:
                _delete(path)
                return
            try:
                _play(path)
            except RuntimeError:
                _delete(path)
                self.stop_sound()
                self.sound_message.show_message("O Windows não conseguiu tocar o som.", "error")
                return
            self._playing = path
            left = result.separated.song.samples / RATE - start
            self._sound_end.start(math.ceil(min(SAMPLE_SECONDS, left) * 1000))
            self.sound_message.show_message(f"Tocando: {_SOUNDS[which]}.", "busy")

        def failed(error: Exception) -> None:
            if self._request is request:
                self.stop_sound()
                self.sound_message.show_message(_explain(error), "error")

        self.ctx.run_async(prepare(), ready, failed)
        self._update()

    def stop_sound(self) -> None:
        self._sound_end.stop()
        if self._playing is not None:
            _stop_playing()
            _delete(self._playing)
            self._playing = None
        self.sound_message.clear()
        if self._request is not None:
            self._request = None
            self._update()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        if not event.spontaneous():  # outra ferramenta foi aberta; minimizar não conta
            self.stop_sound()

    # -- gravação -------------------------------------------------------------
    def _names(self) -> tuple[str, str]:
        return audio.names(self.info.path.stem, self.format.currentData())

    def save(self) -> None:
        """Pergunta a pasta e grava as duas faixas direto nela."""
        result = self._current()
        if self.job is not None or result is None or result.start is not None:
            return
        source, message = self.info.path, self.saving.message
        chosen = dialogs.ask_directory(self, str(source.parent))
        if not chosen:
            return
        message.clear()
        voice, instrumental = (Path(chosen) / name for name in self._names())
        existing = [path.name for path in (voice, instrumental) if path.exists()]
        try:
            logic.check_outputs(source, voice, instrumental, replace=bool(existing))
        except (logic.SeparationError, FileError, OSError) as error:
            message.show_message(_explain(error), "error")
            return
        if existing and not dialogs.confirm(
            self, "Trocar arquivos", "Já existe na pasta:\n" + "\n".join(existing), "Trocar"
        ):
            return
        job, kind = _Job("Salvando as faixas", self.saving), self.format.currentData()

        async def work() -> audio.Saved:
            with result.in_use():
                return await _in_thread(
                    job.cancel,
                    logic.save,
                    result.separated,
                    voice,
                    instrumental,
                    format=kind,
                    replace=bool(existing),
                    status=job.status,
                    cancel=job.cancel,
                )

        def done(saved: audio.Saved) -> None:
            self.separation.message.clear()  # dizia que faltava salvar
            text = f"Salvo em {voice.parent}:\n{saved.vocals.name}\n{saved.instrumental.name}"
            message.show_message("\n".join([text, *saved.notes]), "ok")
            self.ctx.notify(self.ctx.manifest.name, "A voz e o instrumental foram salvos.")

        self._begin(job, work(), done)

    # -- trabalho -------------------------------------------------------------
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
            if isinstance(error, logic.Cancelled):
                job.progress.message.show_message("Cancelado. Nada foi gravado.")
            else:
                job.progress.message.show_message(_explain(error), "error")
            self._end()

        self.job = job
        job.progress.show_busy(True)
        self.ctx.run_async(work, finished, failed)
        self._timer.start()
        self._tick()
        self._update()
        job.progress.cancel_button.setFocus()  # o botão clicado desligou e perderia o foco

    def _end(self) -> None:
        job, self.job = self.job, None
        self._timer.stop()
        focused = job.progress.cancel_button.hasFocus()
        job.progress.show_busy(False)
        self._update()
        if focused:
            choices = (self.listen_buttons["musica"], self.whole_button, self.test_button)
            if job.progress is self.saving:
                choices = (self.save_button,)
            next((choice for choice in choices if choice.isEnabled()), self.drop).setFocus()

    def cancel(self) -> None:
        if self.job is not None:
            self.job.cancel.set()
            self.job.progress.message.show_message("Cancelando…", "busy")

    def _tick(self) -> None:
        job = self.job
        if job is None or job.cancel.is_set():
            return
        status, bar = job.status, job.progress.bar
        text = status.stage or "Preparando"
        if status.blocks:
            text += f": bloco {min(status.block + 1, status.blocks)} de {status.blocks}"
        if status.fraction > 0:
            bar.setRange(0, 1000)
            bar.setValue(round(status.fraction * 1000))
        else:
            bar.setRange(0, 0)  # ainda sem medida
        if status.remaining is not None:
            text += f". Falta cerca de {_span(status.remaining)}"
        elapsed = int(time.monotonic() - job.began)
        job.progress.message.show_message(f"{text} ({elapsed} s até agora).", "busy")

    # -- estado ---------------------------------------------------------------
    def _track(self) -> int:
        return max(0, self.track.currentIndex())

    def _start(self) -> int:
        return QTime(0, 0).secsTo(self.start.time())

    def _current(self) -> _Result | None:
        """O que já foi separado, se vale para a faixa e o início que estão na tela."""
        result = self.result
        if result is None or result.track != self._track():
            return None
        return result if result.start in (None, self._start()) else None

    def _choice_changed(self) -> None:
        self.stop_sound()
        self.separation.message.clear()  # falava da escolha anterior
        self._update()

    def _whole_problem(self) -> str:
        """Por que ainda não dá para separar a música inteira; vazio se der."""
        if (current := self._current()) is not None and current.start is None:
            return "A música inteira já foi separada. Escolha um ponto para ouvir."
        if self.info.duration > audio.MAX_SECONDS:
            return "O arquivo tem mais de 1 hora, e esse é o limite. Dá para testar trechos dele."
        if self._track() not in self._estimates:
            return (
                "Teste um trecho antes: ele mostra a qualidade nesta música e mede o tempo neste "
                "computador."
            )
        return ""

    def _problem(self) -> str:
        """Por que ainda não dá para separar; vazio se der."""
        if self.model is None:
            return "Sem um modelo definido, não há como separar."
        if self.info is None:
            return "Lendo o arquivo…" if self._reading else "Escolha uma música para começar."
        if not self.model_card.ready:
            return "Falta o modelo: baixe-o no cartão acima."
        return ""

    def _update(self) -> None:
        problem, free, current = self._problem(), self.job is None, self._current()
        whole_problem = problem or self._whole_problem()
        several = self.info is not None and len(self.info.audios) > 1
        self.drop.setEnabled(self.model is not None)
        self.track.setVisible(several)
        self.track_note.setVisible(several)
        self.track.setEnabled(free)
        self.start.setEnabled(free and self.info is not None)
        self.test_button.setEnabled(free and not problem and current is None)
        self.whole_button.setEnabled(free and not whole_problem)
        hint = whole_problem
        if not hint:
            estimate = self._estimates[self._track()]
            hint = (
                f"Estimativa para a música inteira: cerca de {_span(estimate)} neste computador, "
                "sem contar leitura e gravação."
            )
        self.hint.setText(hint)
        self.result_label.setText(self._describe(current))
        for control in self.listen_buttons.values():
            control.setVisible(_can_play())
            control.setEnabled(current is not None)
        self.stop_button.setVisible(_can_play())
        self.stop_button.setEnabled(self._request is not None)
        whole = current is not None and current.start is None
        self.save_button.setText(
            "Para salvar, separe a música inteira"
            if current is not None and not whole
            else "Salvar as duas faixas"
        )
        self.save_button.setEnabled(free and whole)
        self.format.setEnabled(free)
        self.names_label.setVisible(whole)
        if whole:
            self.names_label.setText("Serão criados:\n" + "\n".join(self._names()))
        if self.model_card is not None:
            self.model_card.remove_button.setEnabled(free)
        if free:
            self.ctx.clear_signal()
        else:
            self.ctx.set_signal("busy", self.job.signal)

    def _describe(self, current: _Result | None) -> str:
        if current is None:
            return "Nada separado ainda."
        text = f"Trecho separado, a partir de {_clock(self._start())}."
        if current.start is None:
            text = f"Música inteira separada. O som começa em {_clock(self._start())}."
        return text if _can_play() else f"{text} Ouvir pela tela só funciona no Windows."

    def on_show(self) -> None:
        if self.model_card is not None:
            self.model_card.refresh()
        self._update()

    # -- encerramento ---------------------------------------------------------
    def _abandon(self) -> None:
        """Cancela sem esperar: o que ainda vier será descartado."""
        if self._reading is not None:
            self._reading.set()
            self._reading = None
        if self.job is not None:
            self.job.cancel.set()
            self._end()

    def _drop_result(self) -> None:
        self.stop_sound()  # antes: o arquivo que toca está na pasta
        if self.result is not None:
            self.result.close()
            self.result = None

    def shutdown(self) -> None:
        self._abandon()
        self._drop_result()
        if self.model_card is not None:
            self.model_card.shutdown()


def _delete(path: Path) -> None:
    with contextlib.suppress(OSError):  # ainda aberto: sai junto com a pasta
        path.unlink(missing_ok=True)


if __name__ == "__main__":  # python -m separar_voz.ui
    multiprocessing.freeze_support()
    from featherbox_kit.qt.host import StandaloneContext, run_page

    context = StandaloneContext("separar_voz", models_dir=logic.default_models_dir())
    raise SystemExit(run_page(SeparationPage, context, title="Separar voz e instrumental"))
