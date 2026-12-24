"""Tela da ata: gravação ou texto, revisão, envio e resultado com a prova de cada item."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from PySide6.QtCore import QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QPlainTextEdit,
    QProgressBar,
    QVBoxLayout,
    QWidget,
)

from featherbox_kit.data import MemoryData
from featherbox_kit.download import downloaded_bytes, total_size
from featherbox_kit.files import FileError
from featherbox_kit.qt import dialogs
from featherbox_kit.qt.ai_panel import AIPanel
from featherbox_kit.qt.model_card import ModelCard, ModelOffer
from featherbox_kit.qt.widgets import (
    Card,
    FileDropArea,
    StatusLabel,
    ToolPage,
    button,
    muted,
    row,
    subtitle,
)
from featherbox_kit.transcription import model
from featherbox_kit.transcription.audio import EXTENSIONS

from . import audio, export, logic, minutes, overview, saved
from .edits import Overview
from .result_view import ResultView
from .transcript import (
    Transcript,
    TranscriptError,
    clock,
    from_segments,
    to_editable,
)

CONSENT = (
    "Grave e envie só com o conhecimento de quem participou. As falas de outras pessoas vão à "
    "DeepSeek se você enviar; o áudio não sai deste computador."
)
PRIVACY = (
    "“Fazer a ata” mostra o texto exato que vai sair. Ele só é enviado à DeepSeek depois que você "
    "clicar em “Enviar agora”. Nomes de pessoas, endereços e o assunto da reunião vão sem máscara."
)
OVERVIEW_PRIVACY = (
    "Outro pedido à DeepSeek, só com os itens que têm trecho, e com a própria prévia. O resumo é "
    "escrito pela IA e não tem prova: ela pode omitir ou misturar itens."
)
KEPT = (
    "Para uma queda não perder o trabalho, a transcrição, a sua revisão e as respostas da IA ficam "
    "guardadas neste computador, nos dados desta ferramenta, até você apagar ou começar outra "
    "reunião. Elas contêm o que foi dito, sem máscara, e entram na cópia de segurança, se houver."
)
NOT_KEPT = (
    "Aqui nada fica guardado: ao fechar a janela, a transcrição e a ata se perdem. Salve o que "
    "quiser manter."
)
TEXTS = ("txt", "srt", "vtt")
LANGUAGES = (
    ("pt", "Português"),
    ("en", "Inglês"),
    ("es", "Espanhol"),
    ("fr", "Francês"),
    ("de", "Alemão"),
    ("it", "Italiano"),
    ("ja", "Japonês"),
    ("zh", "Chinês"),
    ("auto", "Detectar"),
)
_POLL_MS = 300
_SETTLE_MS = 800  # depois da última tecla
SAVE_SECONDS = 15  # entre uma gravação e outra do que já foi transcrito
_MAX_RETRY = 4  # botões de parte que falta; acima disso, um só para todas
_log = logging.getLogger(__name__)


def _box(name: str, placeholder: str, height: int) -> QPlainTextEdit:
    box = QPlainTextEdit()
    box.setAccessibleName(name)
    box.setPlaceholderText(placeholder)
    box.setTabChangesFocus(True)
    box.setMinimumHeight(height)
    return box


class MinutesPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.source: Path | None = None
        self.original: Transcript | None = None  # como veio, com os horários exatos
        self.built: Transcript | None = None  # o texto da revisão, já lido
        self.request: minutes.Request | None = None  # o da ata que está na tela
        self.summary: Overview | None = None
        self.task: asyncio.Task | None = None
        self.drafts = saved.Drafts(ctx.data)
        self._personal = True  # como a ata da tela foi mascarada
        self._sending: minutes.Request | None = None
        self._names: tuple[str, ...] = ()  # as que a caixa de pessoas mostra
        self._transcribing = False
        self._cancel = threading.Event()
        self._status = audio.Status()
        self._kept: list[tuple[float, float, str]] = []  # o que já foi guardado da gravação
        self._shown = 0
        self._saved_at = 0.0
        self._loading = False
        self._closed = False

        self._build_saved()
        self._build_entry()
        self._build_review()
        self._build_minutes()
        self._build_result()
        self.body.addStretch(1)

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(_POLL_MS)
        self._poll_timer.timeout.connect(self._poll)
        self._settle_timer = QTimer(self)
        self._settle_timer.setSingleShot(True)
        self._settle_timer.setInterval(_SETTLE_MS)
        self._settle_timer.timeout.connect(self._settle)
        self._changes_timer = QTimer(self)
        self._changes_timer.setSingleShot(True)
        self._changes_timer.setInterval(_SETTLE_MS)
        self._changes_timer.timeout.connect(self._keep_changes)
        self._unsubscribe = ctx.data_restored.subscribe(self._data_restored)
        self._show_saved()
        self._gate()

    # -- montagem --------------------------------------------------------------
    def _build_saved(self) -> None:
        self.saved_card = Card("Reunião guardada")
        self.saved_status = StatusLabel()
        self.open_button = button("Continuar de onde parou", "primary", "restore")
        self.open_button.clicked.connect(self.open_saved)
        self.forget_saved_button = button("Apagar", "danger", "trash")
        self.forget_saved_button.clicked.connect(self.forget)
        self.saved_card.body.addWidget(self.saved_status)
        self.saved_card.body.addLayout(row(self.open_button, self.forget_saved_button))
        self.body.addWidget(self.saved_card)

    def _build_entry(self) -> None:
        card = Card("Gravação ou transcrição")
        self.consent = StatusLabel()
        self.consent.show_message(CONSENT, "warn")
        self.drop = FileDropArea(
            "Arraste a gravação (áudio ou vídeo) ou a transcrição (TXT, SRT ou VTT), ou clique "
            "para escolher",
            (*EXTENSIONS, *TEXTS),
        )
        self.drop.files_selected.connect(lambda paths: self.choose(paths[0]))
        self.language = QComboBox()
        for value, label in LANGUAGES:
            self.language.addItem(label, value)
        self.recording_box = QWidget()
        recording = QVBoxLayout(self.recording_box)
        recording.setContentsMargins(0, 0, 0, 0)
        self.file_label = muted("")
        self.model_card = self._model_card()
        self.model_card.ready_changed.connect(self._model_changed)
        form = QFormLayout()
        form.addRow("Idioma falado", self.language)
        self.transcribe_button = button("Transcrever neste computador", "primary", "audio")
        self.transcribe_button.clicked.connect(self.transcribe)
        recording.addWidget(self.file_label)
        recording.addWidget(self.model_card)
        recording.addLayout(form)
        recording.addLayout(row(self.transcribe_button))
        self.recording_box.hide()
        self.cancel_button = button("Parar e ficar com o que já saiu", icon="stop")
        self.cancel_button.clicked.connect(self.cancel)
        self.cancel_button.hide()
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setAccessibleName("Andamento da transcrição")
        self.bar.hide()
        self.status = StatusLabel()
        self.paste = _box("Transcrição colada", "Ou cole aqui uma transcrição pronta", 70)
        self.paste.setMaximumHeight(90)
        self.paste.textChanged.connect(self._gate)
        self.paste_button = button("Usar o texto colado")
        self.paste_button.clicked.connect(self.use_pasted)
        for widget in (self.consent, self.drop, self.recording_box, self.bar, self.status):
            card.body.addWidget(widget)
        card.body.addLayout(row(self.cancel_button))
        card.body.addWidget(self.paste)
        card.body.addLayout(row(self.paste_button))
        self.body.addWidget(card)

    def _model_card(self) -> ModelCard:
        def folder() -> Path:
            return model.shared_dir(self.ctx.models_dir)

        # Sem ``remove``: apagaria o modelo também da ferramenta de transcrição.
        return ModelCard(
            self.ctx,
            ModelOffer(
                "Modelo de transcrição Whisper large-v3",
                total_size(model.FILES),
                "MIT",
                f"huggingface.co/{model.REPOSITORY}",
                shared=True,
            ),
            is_ready=lambda: model.locate(folder()) is not None,
            partial_bytes=lambda: downloaded_bytes(folder() / model.FOLDER, model.FILES),
            download=lambda progress, cancel: model.download(
                folder() / model.FOLDER, progress, cancel
            ),
        )

    def _build_review(self) -> None:
        self.review_card = card = Card("Revisão da transcrição")
        self.review_title = muted("")
        self.notices = StatusLabel()
        self.review = _box("Transcrição para revisar", "", 260)
        self.review.textChanged.connect(self._text_changed)
        self.people_box = QCheckBox("Estes nomes são de quem falou")
        self.people_box.toggled.connect(self._people_toggled)
        self.people_note = muted("")
        self.reviewed = QCheckBox("Revisei a transcrição")
        self.reviewed.toggled.connect(self._reviewed_toggled)
        self.save_text_button = button("Salvar transcrição", icon="save")
        self.save_text_button.clicked.connect(self.save_text)
        self.forget_button = button("Apagar esta reunião", "danger", "trash")
        self.forget_button.clicked.connect(self.forget)
        self.kept_status = StatusLabel()
        card.body.addWidget(self.review_title)
        card.body.addWidget(self.notices)
        card.body.addWidget(
            muted(
                "Corrija nomes, números e siglas e apague o que não deve ser enviado. Mantenha o "
                "horário entre colchetes no começo de cada linha."
            )
        )
        for widget in (self.review, self.people_box, self.people_note, self.reviewed):
            card.body.addWidget(widget)
        card.body.addLayout(row(self.save_text_button, self.forget_button))
        card.body.addWidget(muted(NOT_KEPT if type(self.ctx.data) is MemoryData else KEPT))
        card.body.addWidget(self.kept_status)
        card.hide()
        self.body.addWidget(card)

    def _build_minutes(self) -> None:
        self.minutes_card = card = Card("Ata")
        self.ai = AIPanel(self.ctx, PRIVACY, "Fazer a ata", maskable=True)
        self.ai.run_button.clicked.connect(lambda: self.make_minutes())
        self.ai.cancel_button.clicked.connect(self._interrupted)
        self.ai.back_button.clicked.connect(self._gate)
        self.ai.mask_changed.connect(self._gate)
        self.gate_note = muted("Para enviar, revise o texto e marque “Revisei a transcrição”.")
        self.stale = StatusLabel()
        self.missing = StatusLabel()
        self.retry_box = QWidget()
        self.retry_layout = QVBoxLayout(self.retry_box)
        self.retry_layout.setContentsMargins(0, 0, 0, 0)
        self.retry_buttons: list[Any] = []
        for widget in (self.gate_note, self.ai, self.stale, self.missing, self.retry_box):
            card.body.addWidget(widget)
        card.hide()
        self.body.addWidget(card)

    def _build_result(self) -> None:
        self.result_card = card = Card("Ata da reunião")
        self.view = ResultView()
        self.view.changed.connect(self._items_changed)
        self.overview_ai = AIPanel(
            self.ctx, OVERVIEW_PRIVACY, "Escrever um resumo único", maskable=True
        )
        self.overview_ai.run_button.clicked.connect(self.make_overview)
        self.overview_ai.cancel_button.clicked.connect(self._gate)
        self.overview_status = StatusLabel()
        self.overview_text = _box("Resumo único", "", 110)
        self.overview_text.setReadOnly(True)
        self.overview_text.setMaximumHeight(150)
        self.format = QComboBox()
        self.format.setAccessibleName("Formato da ata")
        self.format.addItem("Markdown (.md)", "md")
        self.format.addItem("Texto (.txt)", "txt")
        self.copy_button = button("Copiar ata")
        self.copy_button.clicked.connect(self.copy)
        self.save_button = button("Salvar ata", "primary", "save")
        self.save_button.clicked.connect(self.save)
        self.export_status = StatusLabel()
        card.body.addWidget(self.view)
        card.body.addWidget(subtitle("Resumo único"))
        for widget in (self.overview_ai, self.overview_status, self.overview_text):
            card.body.addWidget(widget)
        card.body.addLayout(row(self.format, self.copy_button, self.save_button))
        card.body.addWidget(self.export_status)
        card.hide()
        self.body.addWidget(card)

    # -- vida da tela ----------------------------------------------------------
    def apply_params(self, params: dict[str, Any]) -> None:
        index = self.language.findData(params.get("idioma"))
        if index >= 0:
            self.language.setCurrentIndex(index)

    def on_show(self) -> None:
        self.model_card.refresh()
        self._gate()

    def shutdown(self) -> None:
        self._closed = True
        self._unsubscribe()
        self._poll_timer.stop()
        if self._transcribing:
            self._keep_segments()  # segue marcada como incompleta
        self._cancel.set()
        if self._settle_timer.isActive():
            self._settle_timer.stop()
            self._keep_review()
        if self._changes_timer.isActive():
            self._changes_timer.stop()
            self._keep_changes()
        self.ai.shutdown()
        self.overview_ai.shutdown()
        self.model_card.shutdown()

    def _data_restored(self) -> None:
        """Os dados foram trocados por fora: a reunião aberta continua e volta a ser guardada."""
        if self.original is None and not self._transcribing:
            self._show_saved()

    # -- estado ----------------------------------------------------------------
    @property
    def asking(self) -> bool:
        """Se há pedido à IA em andamento."""
        panels = (self.ai, self.overview_ai)
        return any(not panel.cancel_button.isHidden() for panel in panels)

    @property
    def reading(self) -> bool:
        return self.task is not None and not self.task.done()

    def _gate(self, *_: Any) -> None:
        """Nada é enviado sem revisão: o painel religa o botão, e aqui ele volta a esperar."""
        free = not self.asking and not self.reading
        reviewed = self.reviewed.isChecked() and self.original is not None
        waiting = not self.ai.preview_box.isHidden()
        self.ai.run_button.setEnabled(free and reviewed and not waiting)
        self.gate_note.setVisible(not reviewed)
        self.drop.setEnabled(free)
        self.language.setEnabled(free)
        self.transcribe_button.setEnabled(free and self.model_card.ready)
        self.paste_button.setEnabled(free and bool(self.paste.toPlainText().strip()))
        self.open_button.setEnabled(free)
        self.forget_saved_button.setEnabled(free)
        self.forget_button.setEnabled(free)
        self.review.setReadOnly(self._transcribing)
        self.reviewed.setEnabled(not self.reading)
        self.save_text_button.setEnabled(not self.reading)
        current = self._is_current()
        for item in self.retry_buttons:
            item.setEnabled(free and reviewed and not waiting and current)

    def _is_current(self) -> bool:
        """Se a ata da tela é do texto que está na revisão."""
        if self.request is None or self.built is None:
            return False
        return self.built.lines == self.request.transcript.lines

    def _store(self, write: Callable[[], None]) -> None:
        """Grava nos dados da ferramenta. Falhar não pode interromper o trabalho."""
        try:
            write()
        except Exception as error:  # banco, disco ou arquivo: cada lugar tem o seu erro
            _log.error("Falha ao guardar a reunião: %s", type(error).__name__)
            self.kept_status.show_message(
                "Não foi possível guardar o andamento. Se o programa fechar agora, o trabalho se "
                "perde: salve a transcrição e a ata em arquivo.",
                "error",
            )
        else:
            self.kept_status.clear()

    # -- reunião guardada ------------------------------------------------------
    def _show_saved(self) -> None:
        found = self.original is None and not self._transcribing and self.drafts.exists()
        self.saved_card.setVisible(found)
        if not found:
            return
        title = self.drafts.title()
        self.open_button.setVisible(bool(title))
        if title:
            self.saved_status.show_message(f"Há uma reunião guardada neste computador: {title}.")
        else:
            self.saved_status.show_message(
                "Há uma reunião guardada, mas ela não pôde ser lida.", "error"
            )

    def open_saved(self) -> None:
        if self.asking or self.reading:
            return
        try:
            draft = self.drafts.load()
        except saved.SavedError as error:
            self.saved_status.show_message(str(error), "error")
            return
        if draft is None:
            self._show_saved()
            return
        self._load(draft.transcript, draft.text, draft.names)
        if draft.problems:
            self.status.show_message("\n".join(draft.problems), "warn")
        if draft.request is not None:
            self.request, self._personal = draft.request, draft.personal
            self.ai.mask_box.setChecked(draft.personal)
            self.summary = draft.overview
            self._show_minutes(draft.edits)
        self._settle()

    def forget(self) -> None:
        if self.asking or self.reading:
            return
        if not dialogs.confirm(
            self,
            "Apagar a reunião guardada?",
            "A transcrição, a sua revisão, a ata e as respostas já pagas da IA serão apagadas dos "
            "dados desta ferramenta. Os arquivos que você salvou e as cópias de segurança já "
            "feitas continuam como estão.",
            "Apagar",
        ):
            return
        self._settle_timer.stop()
        self._changes_timer.stop()
        try:
            self.drafts.clear()
        except Exception as error:
            _log.error("Falha ao apagar a reunião: %s", type(error).__name__)
            self.status.show_message("Não foi possível apagar. Tente de novo.", "error")
            return
        self._reset()
        self._show_saved()
        self.status.show_message("A reunião guardada foi apagada.", "ok")

    def _may_replace(self) -> bool:
        return not self.drafts.exists() or dialogs.confirm(
            self,
            "Começar outra reunião?",
            "Só uma reunião fica guardada. A nova toma o lugar da anterior, com a revisão, a ata e "
            "as respostas já pagas dela. Salve antes em arquivo o que quiser manter.",
            "Começar outra",
        )

    def _reset(self) -> None:
        self.original = self.built = self.request = self.summary = None
        self._names = ()
        self.ai.withdraw()
        self.ai.status.clear()
        self.ai.show_usage(None)
        self.overview_ai.withdraw()
        self.reviewed.setChecked(False)
        self._set_text("")
        self.view.clear()
        self.stale.clear()
        self._show_missing(())
        for widget in (self.review_card, self.minutes_card, self.result_card):
            widget.hide()
        self._gate()

    # -- entrada ---------------------------------------------------------------
    def choose(self, path: Path) -> None:
        """Texto abre na hora; gravação espera o clique, porque demora."""
        if self.asking or self.reading:
            return
        path = Path(path)
        self.status.clear()
        if path.suffix.lower().lstrip(".") in TEXTS:
            self.recording_box.hide()
            self.open_text(path)
            return
        self.source = path
        self.file_label.setText(f"Gravação: {path.name}")
        self.model_card.refresh()
        self.recording_box.show()
        if not self.model_card.ready:
            self.status.show_message(
                "Para transcrever a gravação neste computador, baixe antes o modelo, uma única "
                "vez. Uma transcrição pronta (TXT, SRT ou VTT) dispensa o modelo.",
                "warn",
            )
        self._gate()

    def _model_changed(self, ready: bool) -> None:
        if ready and not self.reading:
            self.status.clear()
        self._gate()

    def open_text(self, path: Path) -> None:
        if not self._may_replace():
            return
        self.status.show_message("Lendo a transcrição…", "busy")
        self._run(asyncio.to_thread(saved.read_file, path), self._opened, self._not_opened)

    def use_pasted(self) -> None:
        if self.asking or self.reading or not self._may_replace():
            return
        try:
            found = saved.from_text(self.paste.toPlainText())
        except TranscriptError as error:
            self.status.show_message(str(error), "error")
            return
        self.recording_box.hide()
        self._opened(found)
        self.paste.clear()

    def _run(self, work, on_done, on_error) -> None:
        def ended(deliver: Callable[[Any], None], value: Any) -> None:
            self.task = None
            if not self._closed:
                deliver(value)
                self._gate()

        self.task = self.ctx.run_async(
            work, lambda value: ended(on_done, value), lambda error: ended(on_error, error)
        )
        self._gate()

    def _opened(self, found: Transcript) -> None:
        self.status.clear()
        self._load(found, to_editable(found), ())
        self._store(lambda: self.drafts.start(found))
        self._settle()

    def _not_opened(self, error: Exception) -> None:
        if isinstance(error, TranscriptError):
            self.status.show_message(str(error), "error")
            return
        _log.error("Falha ao abrir a transcrição: %s", type(error).__name__)
        self.status.show_message("Não foi possível ler o arquivo.", "error")

    # -- gravação --------------------------------------------------------------
    def transcribe(self) -> None:
        if self.source is None or self.asking or self.reading:
            return
        self.model_card.refresh()
        if not self.model_card.ready:
            self.status.show_message("Baixe o modelo antes de transcrever.", "warn")
            return
        if not self._may_replace():
            return
        self._reset()
        self._cancel = threading.Event()
        self._status = audio.Status(stage="Preparando…")
        self._kept, self._shown, self._saved_at = [], 0, 0.0
        self._transcribing = True
        self.saved_card.hide()
        self.review_title.setText(f"{self.source.name}: as falas aparecem aqui conforme saem.")
        self.notices.clear()
        self.people_box.hide()
        self.people_note.hide()
        self.review_card.show()
        self.bar.setValue(0)
        self.bar.show()
        self.cancel_button.setEnabled(True)
        self.cancel_button.show()
        self.status.show_message("Preparando…", "busy")
        self.ctx.set_signal("busy", "Transcrevendo a reunião")
        work = asyncio.to_thread(
            audio.transcribe,
            self.source,
            self.ctx.models_dir,
            language=self.language.currentData(),
            status=self._status,
            cancel=self._cancel,
        )
        self._run(work, self._transcribed, self._not_transcribed)
        self._poll_timer.start()

    def cancel(self) -> None:
        self._cancel.set()
        self.cancel_button.setEnabled(False)
        self.status.show_message("Parando…", "busy")

    def _poll(self) -> None:
        segments = list(self._status.segments)
        if len(segments) < self._shown:  # a GPU falhou e a CPU recomeçou
            self._shown = 0
            self._set_text("")
        if new := segments[self._shown :]:
            self._loading = True
            self.review.appendPlainText(
                "\n".join(f"[{clock(start)}] {' '.join(text.split())}" for start, _, text in new)
            )
            self._loading = False
            self._shown = len(segments)
        if time.monotonic() - self._saved_at >= SAVE_SECONDS:
            self._keep_segments()
        self.bar.setValue(int(self._status.fraction * 1000))
        if not self._cancel.is_set():
            until = f" Até agora: {clock(segments[-1][1])}." if segments else ""
            self.status.show_message(f"{self._status.stage}{until}", "busy")

    def _keep_segments(self) -> None:
        """Guarda o que já saiu, sem trocar por menos: ao recomeçar na CPU, vale o da GPU."""
        segments = list(self._status.segments)
        if not segments or (self._kept and segments[-1][1] <= self._kept[-1][1]):
            return
        self._kept = segments
        self._saved_at = time.monotonic()
        partial = replace(from_segments(segments), source=self.source.name)
        self._store(lambda: self.drafts.start(partial, running=True))

    def _stopped_transcribing(self) -> None:
        self._transcribing = False
        self._poll_timer.stop()
        self.bar.hide()
        self.cancel_button.hide()
        self.ctx.clear_signal()

    def _transcribed(self, result: audio.AudioResult) -> None:
        self._stopped_transcribing()
        self._opened(result.transcript)
        if result.complete:
            self.status.show_message("Transcrição pronta. Revise antes de fazer a ata.", "ok")
        else:
            self.status.show_message(
                f"A transcrição vai só até {clock(result.covered)} de {clock(result.duration)}. "
                "O que saiu foi mantido.",
                "warn",
            )
        self.ctx.notify("Ata de reunião", "A transcrição terminou e espera a sua revisão.")

    def _not_transcribed(self, error: Exception) -> None:
        self._keep_segments()
        self._stopped_transcribing()
        self._reset()
        if isinstance(error, audio.AudioCancelled):
            self.status.show_message(str(error))
        elif isinstance(error, audio.AudioError):
            self.status.show_message(str(error), "error")
        else:
            _log.error("Falha inesperada na transcrição: %s", type(error).__name__)
            self.status.show_message("Não foi possível transcrever a gravação.", "error")
        self._show_saved()

    # -- revisão ---------------------------------------------------------------
    def _set_text(self, text: str) -> None:
        self._loading = True
        self.review.setPlainText(text)
        self._loading = False

    def _load(self, found: Transcript, text: str, names: tuple[str, ...]) -> None:
        self._reset()
        self.original = found
        self._names = names
        self._set_text(text)
        self._loading = True
        self.people_box.setChecked(bool(names))
        self._loading = False
        self.saved_card.hide()
        self.review_card.show()
        self.minutes_card.show()

    def _text_changed(self) -> None:
        if self._loading:
            return
        self.reviewed.setChecked(False)
        self.ai.withdraw()
        self._settle_timer.start()
        self._gate()

    def _people_toggled(self) -> None:
        if self._loading:
            return
        self.ai.withdraw()
        self._settle()

    def _reviewed_toggled(self, checked: bool) -> None:
        if checked:
            self._settle()
            if self.built is None or not self.built.lines:
                self.reviewed.setChecked(False)
                self.ai.status.show_message(
                    "A transcrição não tem nenhuma fala; não há o que enviar.", "error"
                )
                return
            self.ai.status.clear()
        else:
            self.ai.withdraw()
        self._gate()

    def _settle(self) -> None:
        """Lê o texto da revisão, atualiza avisos e pessoas e guarda."""
        self._settle_timer.stop()
        if self.original is None:
            return
        try:
            text = self.review.toPlainText()
            found = logic.reviewed(text, self.original)
        except TranscriptError as error:
            self.built = None
            self.reviewed.setChecked(False)
            self.notices.show_message(str(error), "error")
            self._gate()
            return
        self._show_people(found)
        if self.people_box.isChecked() and not found.speakers_confirmed:
            found = logic.reviewed(text, self.original, self._names)
        self.built = found
        self.notices.show_message("\n".join(found.warnings), "warn")
        last = next((line for line in reversed(found.lines) if line.start is not None), None)
        count = f"{len(found.lines)} falas" if len(found.lines) != 1 else "1 fala"
        until = f", até {clock(last.start)}" if last else ", sem horário"
        self.review_title.setText(f"{found.source or 'Texto colado'}: {count}{until}.")
        self._keep_review()
        self._show_stale()
        self._gate()

    def _show_people(self, found: Transcript) -> None:
        """Sugestão de nomes; se eles mudam, a confirmação antiga não vale."""
        names = found.speakers
        if found.speakers_confirmed:
            self.people_box.hide()
            self.people_note.setText(f"Pessoas marcadas no texto: {', '.join(names)}.")
            self.people_note.show()
            return
        if set(names) != set(self._names):
            self._loading = True
            self.people_box.setChecked(False)
            self._loading = False
        self._names = names
        self.people_box.setVisible(bool(names))
        self.people_note.setVisible(bool(names))
        if names:
            examples = []
            for name in names[:3]:
                line = next(item for item in found.lines if item.text.startswith(f"{name}: "))
                examples.append(f"“{line.text[:80]}”")
            self.people_note.setText(
                f"Nomes achados no começo das falas: {', '.join(names)}. Exemplos: "
                f"{'; '.join(examples)}. Sem a sua confirmação, ninguém é apontado como autor."
            )

    def _keep_review(self) -> None:
        if self.original is None:
            return
        names = self._names if self.people_box.isChecked() else ()
        text = self.review.toPlainText()
        self._store(lambda: self.drafts.review(text, names))

    def save_text(self) -> None:
        self._settle()
        if self.built is None:
            return
        self._save(
            f"{Path(self.built.source or 'reuniao').stem}-transcricao.txt",
            saved.to_file(self.built),
            self.status,
        )

    # -- ata -------------------------------------------------------------------
    def make_minutes(self, only: tuple[int, ...] = ()) -> None:
        """Mostra o que sairia. Quem envia é o “Enviar agora” do painel."""
        self._settle()
        if not self.reviewed.isChecked() or self.built is None or self.asking or self.reading:
            return
        personal = self.ai.mask_personal
        try:
            request = minutes.prepare(self.built, personal=personal)
        except minutes.InputError as error:
            self.ai.status.show_message(str(error), "error")
            return
        fresh = True
        if self.request is not None and self.request.replies:
            try:  # o que já foi pago para este texto não é pedido de novo
                minutes.load(request, minutes.dump(self.request))
                request.errors = dict(self.request.errors)
                fresh = False
            except minutes.InputError:
                only = ()
                if not dialogs.confirm(
                    self,
                    "Fazer outra ata?",
                    "O texto ou a máscara mudou, e as respostas já pagas não servem para ele. "
                    "Quando a primeira resposta nova chegar, ela toma o lugar da ata atual e das "
                    "suas correções. Salve antes a ata, se quiser mantê-la.",
                    "Continuar",
                ):
                    return
        if not request.pending:
            self.ai.status.show_message(
                "Nada a enviar: todas as partes deste texto já foram recebidas.", "ok"
            )
            return
        self.ai.propose(
            minutes.preview(request, only=only),
            lambda: self._ask(request, only, personal, fresh),
            lambda result: self._received(request, result),
            lambda _: self._interrupted(),
            model=self.ctx.ai_model,
        )
        self._gate()

    async def _ask(
        self, request: minutes.Request, only: tuple[int, ...], personal: bool, fresh: bool
    ) -> minutes.Minutes:
        client = self.ctx.ai
        self._sending = request
        self._gate()
        if not fresh:  # a mesma ata: vale também o motivo novo do que ainda faltar
            self._adopt(request, personal, fresh)
        before = len(request.replies)
        count = len(only or request.pending)
        self.ai.show_progress(1, count)

        def received(done: int, _total: int) -> None:
            # Só agora a ata anterior sai: um pedido que falha não custa a que já existia.
            if self.request is not request:
                self._adopt(request, personal, fresh)
            self._store(lambda: self.drafts.answers(request, personal))
            if done - before < count:
                self.ai.show_progress(done - before + 1, count)

        return await minutes.extract(
            client, self.ctx.ai_model, request, only=only, on_progress=received
        )

    def _adopt(self, request: minutes.Request, personal: bool, fresh: bool) -> None:
        self.request, self._personal = request, personal
        if fresh:
            self.summary = None
            self.view.edits = {}
            self._keep_changes()

    def _received(self, request: minutes.Request, result: minutes.Minutes) -> None:
        self._sending = None
        self.ai.show_usage(result.usage, result.model or self.ctx.ai_model)
        if self.request is request:
            self._store(lambda: self.drafts.answers(request, self._personal))
            self._show_minutes(self.view.edits)
        if not result.summaries:
            self.ai.status.show_message(
                f"Nenhuma parte foi recebida. {result.missing[0][1]}", "error"
            )
        elif result.missing:
            self.ai.status.show_message("A ata ficou incompleta.", "warn")
        else:
            self.ai.status.show_message("Ata pronta. Confira os trechos.", "ok")
        self._gate()

    def _interrupted(self, *_: Any) -> None:
        """Erro ou desistência: o que já chegou aparece."""
        request, self._sending = self._sending, None
        if request is not None and self.request is request:
            self._show_minutes(self.view.edits)
        self._gate()

    def _show_minutes(self, edits) -> None:
        result = minutes.assemble(self.request)
        self.overview_ai.withdraw()
        self.view.show_minutes(result, self.request.transcript, edits)
        self._show_missing(result.missing)
        self._show_overview()
        self._show_stale()
        self.export_status.clear()
        self.result_card.show()
        self._gate()

    def _show_missing(self, missing: tuple[tuple[str, str], ...]) -> None:
        for item in self.retry_buttons:
            self.retry_layout.removeWidget(item)
            item.hide()
            item.deleteLater()
        self.retry_buttons = []
        self.missing.show_message(
            "\n".join(["Faltam na ata:", *(f"{label}: {reason}" for label, reason in missing)])
            if missing
            else "",
            "error",
        )
        numbers = self.request.pending if missing and self.request else ()
        if len(numbers) <= _MAX_RETRY:
            for number, (label, _) in zip(numbers, missing, strict=True):
                self._add_retry(f"Tentar de novo {label}", (number,))
        if len(numbers) > 1:
            self._add_retry(f"Pedir as {len(numbers)} partes que faltam", ())
        self.retry_box.setVisible(bool(self.retry_buttons))

    def _add_retry(self, text: str, only: tuple[int, ...]) -> None:
        item = button(text, icon="refresh")
        item.clicked.connect(lambda: self.make_minutes(only))
        self.retry_layout.addWidget(item)
        self.retry_buttons.append(item)

    def _show_stale(self) -> None:
        old = self.request is not None and not self._is_current()
        self.stale.show_message(
            "O texto da revisão mudou depois desta ata, que continua a ser do texto anterior."
            if old
            else "",
            "warn",
        )

    # -- resumo único ----------------------------------------------------------
    def make_overview(self) -> None:
        result = self.view.result()
        if result is None or self.asking:
            return
        request = self.request
        items = result.items
        try:
            asked = overview.prepare(items, personal=self.overview_ai.mask_personal)
        except minutes.InputError as error:
            self.overview_ai.status.show_message(str(error), "error")
            return

        async def ask() -> overview.Result:
            client = self.ctx.ai
            self._gate()
            return await overview.write(client, self.ctx.ai_model, asked)

        def done(found: overview.Result) -> None:
            self.overview_ai.show_usage(found.usage, found.model or self.ctx.ai_model)
            if self.request is request:
                current = self.view.result()
                stale = current is None or current.items != items
                self.summary = Overview(found.text, found.warnings, stale)
                self._keep_changes()
                self._show_overview()
            self._gate()

        self.overview_ai.propose(
            overview.preview(asked), ask, done, lambda _: self._gate(), model=self.ctx.ai_model
        )

    def _show_overview(self) -> None:
        found = self.summary
        self.overview_text.setVisible(found is not None)
        self.overview_text.setPlainText(found.text if found else "")
        notes = [*found.warnings, *([export.STALE] if found.stale else [])] if found else []
        self.overview_status.show_message("\n".join(f"Atenção: {note}" for note in notes), "warn")

    def _items_changed(self) -> None:
        self.overview_ai.withdraw()
        if self.summary is not None and not self.summary.stale:
            self.summary = replace(self.summary, stale=True)
            self._show_overview()
        self.export_status.clear()
        self._changes_timer.start()

    def _keep_changes(self) -> None:
        if self.request is not None:
            edits, found = self.view.edits, self.summary
            self._store(lambda: self.drafts.changes(edits, found))

    # -- levar embora ----------------------------------------------------------
    def exported(self) -> str:
        """A ata como está na tela, com os avisos da transcrição."""
        result = self.view.result()
        if result is None or self.request is None:
            return ""
        render = export.to_markdown if self.format.currentData() == "md" else export.to_text
        return render(result, self.request.transcript, self.summary)

    def copy(self) -> None:
        QGuiApplication.clipboard().setText(self.exported())
        self.export_status.show_message("Ata copiada.", "ok")

    def save(self) -> None:
        if self.request is None:
            return
        stem = Path(self.request.transcript.source or "reuniao").stem
        self._save(f"{stem}-ata.{self.format.currentData()}", self.exported(), self.export_status)

    def _save(self, name: str, text: str, status: StatusLabel) -> None:
        """Direto no destino: uma cópia temporária deixaria a reunião em outro lugar."""
        chosen = dialogs.ask_save_path(self, name)
        if not chosen:
            return
        try:
            # O diálogo já perguntou se podia substituir.
            with self.ctx.files.saving_to(chosen, replace=True) as partial:
                partial.write_text(text, "utf-8")
        except (OSError, FileError) as error:
            _log.error("Falha ao salvar: %s", type(error).__name__)
            status.show_message("Não foi possível salvar nesse lugar. Escolha outro.", "error")
        else:
            status.show_message(f"Salvo em {chosen}", "ok")


if __name__ == "__main__":
    import multiprocessing

    from featherbox_kit.cli_ai import deepseek_client
    from featherbox_kit.qt.host import StandaloneContext, run_page

    multiprocessing.freeze_support()
    context = StandaloneContext("ata_reuniao", ai=deepseek_client())
    raise SystemExit(run_page(MinutesPage, context, title="Ata de reunião"))
