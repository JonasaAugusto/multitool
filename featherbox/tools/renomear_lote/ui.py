"""Tela de renomear em lote: nada muda no disco sem o clique em Renomear, depois da prévia."""

from __future__ import annotations

import contextlib
import logging
import threading
from collections.abc import Callable, Iterable
from concurrent import futures
from functools import partial
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QLineEdit,
    QPlainTextEdit,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from featherbox_kit.data import JsonData, MemoryData
from featherbox_kit.files import FileError, same_file
from featherbox_kit.outgoing import Sending, sending
from featherbox_kit.qt import dialogs
from featherbox_kit.qt.ai_panel import AIPanel
from featherbox_kit.qt.widgets import (
    Card,
    FileDropArea,
    StatusLabel,
    ToolPage,
    button,
    muted,
    row,
)

from . import apply, cloud, names, plan, rules, suggest
from .journal import Batch, Journal, RenameError
from .table import Line, NamesTable

PRIVACY = (
    "“Revisar pedido” mostra o texto exato, e só “Enviar agora” o manda para a DeepSeek, fora "
    "deste computador. Só vão o pedido e os nomes dos arquivos marcados: nunca o conteúdo, a "
    "pasta, o tamanho nem a data."
)
BLIND = (
    "A IA só vê os nomes: não sabe o que há dentro de IMG_0001.jpg. Ela só sugere: os nomes "
    "aparecem na prévia, e nada muda sem o seu clique em Renomear. Para numerar, prefira as regras."
)
SYNCED = (
    "Esta pasta parece sincronizada com a nuvem: os nomes novos chegam também aos outros "
    "aparelhos. Não renomeie a mesma pasta em dois computadores ao mesmo tempo."
)
IN_USE = (
    "Durante a renomeação, os outros programas não conseguem abrir estes arquivos. Um lote grande "
    "pode levar alguns segundos."
)
VOLATILE = "O histórico fica só na memória: ao fechar esta janela, não dá mais para desfazer."
_POLL_MS = 200
_CLOSING = 60  # segundos de espera, ao fechar, até os nomes voltarem
_LISTED = 5  # quantos arquivos citar numa mensagem
_CASES = (("Manter", ""), ("minúsculas", "lower"), ("Título em Português", "title"))
_SIDES = (("Não", ""), ("Antes do nome", "before"), ("Depois do nome", "after"))
_SPACES = (("Manter", ""), ("Trocar por -", "-"), ("Trocar por _", "_"))
_log = logging.getLogger(__name__)


def _number(value: int) -> str:
    return f"{value:,}".replace(",", ".")


def _files(count: int) -> str:
    return f"{_number(count)} {'arquivo' if count == 1 else 'arquivos'}"


def _told(outcome: apply.Outcome) -> str:
    lines = [f"{names.visible(name)}: {reason}" for name, reason in outcome.failed[:_LISTED]]
    if len(outcome.failed) > _LISTED:
        lines.append(f"E mais {_number(len(outcome.failed) - _LISTED)}.")
    return "\n".join((outcome.message, *lines))


def _when(batch: Batch) -> str:
    return f"{batch.created.astimezone():%d/%m/%Y %H:%M}"


def _explain(error: Exception) -> str:
    if isinstance(error, RenameError | FileError):
        return str(error)
    # Só o tipo: a mensagem de um erro inesperado pode conter nomes de arquivo.
    _log.error("Falha inesperada ao renomear em lote: %s", type(error).__name__)
    return f"Falha inesperada ({type(error).__name__})."


class _Worker(QObject):
    """Uma thread para o disco, um trabalho por vez; o resultado volta à thread da tela."""

    _arrived = Signal(object)

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self._pool = futures.ThreadPoolExecutor(1, thread_name_prefix="renomear")
        self._closed = False
        self.waiting = 0  # trabalhos cujo resultado ainda não chegou à tela
        self._arrived.connect(self._deliver, Qt.ConnectionType.QueuedConnection)

    def submit(
        self,
        work: Callable[[], Any],
        done: Callable[[Any], None],
        failed: Callable[[Exception], None],
    ) -> futures.Future:
        def run() -> None:
            try:
                call = partial(done, work())
            except Exception as error:
                call = partial(failed, error)
            with contextlib.suppress(RuntimeError):  # a tela já pode ter sido destruída
                self._arrived.emit(call)

        self.waiting += 1
        return self._pool.submit(run)

    def _deliver(self, call: Callable[[], None]) -> None:
        if not self._closed:
            call()
            self.waiting -= 1  # depois: o retorno pode ter pedido outro trabalho

    def close(self) -> None:
        """Descarta a fila. O que já começou vai até o fim, mas não chama mais a tela."""
        self._closed = True
        self._pool.shutdown(wait=False, cancel_futures=True)


class _DropArea(FileDropArea):
    """Aceita também pastas."""

    def accepted(self, paths: Iterable[Path]) -> list[Path]:
        return [path for path in paths if path.exists()]


def _choices(name: str, options: Iterable[tuple[str, str]]) -> QComboBox:
    box = QComboBox()
    box.setAccessibleName(name)
    for text, value in options:
        box.addItem(text, value)
    return box


def _list(name: str) -> QPlainTextEdit:
    box = QPlainTextEdit()
    box.setReadOnly(True)
    box.setTabChangesFocus(True)
    box.setAccessibleName(name)
    box.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
    box.setFixedHeight(120)
    return box


class RenamePage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.sources: list[Path] = []  # o que a pessoa escolheu: arquivos e pastas
        self.plan: plan.Plan | None = None  # None enquanto a prévia não foi conferida
        self.busy = ""  # o trabalho em andamento, em palavras
        self._asking = False  # há um pedido à IA em andamento
        self._stamp = 0  # muda com a entrada do pedido; um pedido de outra entrada não vale
        self._request = suggest.Request(())  # o que está na prévia do envio ou em andamento
        self._remaining: suggest.Request | None = None  # os pedidos que não deram certo
        self._received: dict[int, suggest.Suggestions] = {}
        self._version = 0  # muda a cada edição; a conferência de outra versão não vale
        self._checking = False
        self._worker = _Worker(self)
        self._journal = Journal(ctx.data)
        self.last: Batch | None = None  # o que "Desfazer esta renomeação" desfaz
        self.pending: Batch | None = None  # interrompido por uma queda; espera uma decisão
        self._reachable = False  # se algum arquivo do interrompido está neste computador
        self._fraction = 0.0
        self._cancel: threading.Event | None = None  # o da renomeação em curso
        self._moving: futures.Future | None = None
        self._timer = QTimer(self, interval=_POLL_MS)
        self._timer.timeout.connect(self._show_progress)
        for card in (
            self._build_pending(),
            self._build_files(),
            self._build_rules(),
            self._build_ai(),
            self._build_preview(),
            self._build_history(),
        ):
            self.body.addWidget(card)
        self.body.addStretch(1)
        self._unsubscribe = ctx.data_restored.subscribe(self._load_history)
        self._load_history()

    # --- Montagem ---

    def _build_pending(self) -> QWidget:
        """Só aparece se houver um lote interrompido. Nada é recuperado sem um clique."""
        area = QWidget()
        layout = QVBoxLayout(area)
        layout.setContentsMargins(0, 0, 0, 0)
        self.pending_card = card = Card("Uma renomeação foi interrompida")
        self.pending_text = StatusLabel()
        self.pending_list = _list("Arquivos da renomeação interrompida")
        self.pending_undo = button("Desfazer", "primary")
        self.pending_undo.clicked.connect(self.undo_pending)
        self.pending_finish = button("Concluir")
        self.pending_finish.clicked.connect(self.finish_pending)
        self.pending_possible = button("Desfazer só os que podem voltar")
        self.pending_possible.clicked.connect(lambda: self.undo_pending(only_possible=True))
        self.pending_possible.hide()
        self.pending_status = StatusLabel()  # fora do cartão, que some quando o lote se resolve
        card.body.addWidget(self.pending_text)
        card.body.addWidget(self.pending_list)
        card.body.addLayout(row(self.pending_undo, self.pending_finish, self.pending_possible))
        card.hide()
        layout.addWidget(card)
        layout.addWidget(self.pending_status)
        return area

    def _build_files(self) -> Card:
        card = Card("Arquivos")
        self.drop = _DropArea(
            "Arraste arquivos ou pastas aqui, ou clique para escolher arquivos", multiple=True
        )
        self.drop.files_selected.connect(self.add_paths)
        self.folder_button = button("Escolher pasta…", icon="folder")
        self.folder_button.clicked.connect(self.choose_folder)
        self.clear_button = button("Limpar lista")
        self.clear_button.clicked.connect(self.clear)
        self.recursive = QCheckBox("Incluir subpastas")
        self.recursive.toggled.connect(self._recursive_changed)
        self.files_status = StatusLabel()
        self.cloud_note = StatusLabel()
        card.body.addWidget(self.drop)
        card.body.addLayout(row(self.folder_button, self.recursive, self.clear_button))
        card.body.addWidget(
            muted(
                f"Até {_number(plan.MAX_ITEMS)} arquivos por vez. Escolher só mostra os nomes: o "
                "conteúdo não é aberto, e atalhos não são seguidos."
            )
        )
        card.body.addWidget(self.files_status)
        card.body.addWidget(self.cloud_note)
        return card

    def _build_rules(self) -> Card:
        card = Card("Regras, sem IA")
        self.find, self.replace = QLineEdit(), QLineEdit()
        self.prefix, self.suffix = QLineEdit(), QLineEdit()
        self.match_case = QCheckBox("Diferenciar maiúsculas ao localizar")
        self.strip_accents = QCheckBox("Tirar os acentos")
        self.case = _choices("Maiúsculas e minúsculas", _CASES)
        self.number = _choices("Numerar", _SIDES)
        self.date = _choices("Data de modificação", _SIDES)
        self.spaces = _choices("Espaços", _SPACES)
        self.start, self.digits = QSpinBox(), QSpinBox()
        self.start.setRange(0, 999_999)
        self.start.setValue(1)
        self.digits.setRange(1, 20)
        self.digits.setValue(3)
        fields = QFormLayout()
        for text, field in (
            ("Localizar", self.find),
            ("Trocar por", self.replace),
            ("Prefixo", self.prefix),
            ("Sufixo, antes da extensão", self.suffix),
            ("Maiúsculas", self.case),
            ("Numerar", self.number),
            ("Primeiro número", self.start),
            ("Dígitos", self.digits),
            ("Data de modificação", self.date),
            ("Espaços", self.spaces),
        ):
            fields.addRow(text, field)
        self.rules_button = button("Preencher com as regras")
        self.rules_button.clicked.connect(self.fill_with_rules)
        self.restore_button = button("Voltar aos nomes atuais")
        self.restore_button.clicked.connect(self.restore_names)
        self.rules_status = StatusLabel()
        card.body.addLayout(fields)
        card.body.addLayout(row(self.match_case, self.strip_accents))
        card.body.addLayout(row(self.rules_button, self.restore_button))
        card.body.addWidget(
            muted(
                "Preenche a prévia dos arquivos marcados, a partir do nome atual, e ainda não "
                "renomeia nada."
            )
        )
        card.body.addWidget(self.rules_status)
        return card

    def _build_ai(self) -> Card:
        card = Card("Sugestões da IA")
        self.instruction = QPlainTextEdit()
        self.instruction.setAccessibleName("Como você quer os nomes")
        self.instruction.setPlaceholderText(
            "Ex.: deixe os nomes claros em português, com a data no formato 2026-12-24 no começo"
        )
        self.instruction.setTabChangesFocus(True)
        self.instruction.setFixedHeight(80)
        self.ai = AIPanel(self.ctx, PRIVACY, "Revisar pedido", maskable=True)
        self.ai.run_button.clicked.connect(self.review)
        self.ai.cancel_button.clicked.connect(self._stopped)
        self.instruction.textChanged.connect(self._withdraw)
        self.ai.mask_changed.connect(self._withdraw)
        self.retry_button = button("Refazer o que faltou", icon="refresh")
        self.retry_button.clicked.connect(self.review_remaining)
        self.retry_button.hide()
        card.body.addWidget(self.instruction)
        card.body.addWidget(muted(BLIND))
        card.body.addWidget(self.ai)
        card.body.addLayout(row(self.retry_button))
        return card

    def apply_params(self, params: dict[str, Any]) -> None:
        """Só preenche o pedido: escolher arquivos e enviar dependem de clique."""
        if isinstance(params.get("instrucao"), str):
            self.instruction.setPlainText(params["instrucao"])

    def _build_preview(self) -> Card:
        card = Card("Prévia")
        self.summary = StatusLabel()
        self.table = NamesTable()
        self.names = self.table.names
        self.names.changed.connect(self._changed)
        self.names.chosen.connect(self._withdraw)
        self.names.modelReset.connect(self._withdraw)
        self.table.selectionModel().currentChanged.connect(lambda *_: self._show_detail())
        self.only_problems = QCheckBox("Mostrar só os problemas")
        self.only_problems.toggled.connect(self.table.show_only_problems)
        self.all_button = button("Marcar todos")
        self.all_button.clicked.connect(lambda: self.names.use(self.names.lines, True))
        self.none_button = button("Desmarcar todos")
        self.none_button.clicked.connect(lambda: self.names.use(self.names.lines, False))
        self.leave_button = button("Desmarcar os com problema")
        self.leave_button.clicked.connect(self.leave_blocked)
        self.detail = StatusLabel()
        card.body.addWidget(self.summary)
        card.body.addLayout(
            row(self.only_problems, self.all_button, self.none_button, self.leave_button)
        )
        card.body.addWidget(self.table)
        card.body.addWidget(self.detail)
        card.body.addWidget(
            muted(
                "Para mudar um nome, dê dois cliques nele ou aperte F2. A extensão não muda. Quem "
                "está desmarcado fica com o nome atual."
            )
        )
        self.rename_button = button("Renomear", "primary")
        self.rename_button.clicked.connect(self.rename)
        self.cancel_button = button("Cancelar e voltar os nomes")
        self.cancel_button.clicked.connect(self.cancel)
        self.cancel_button.hide()
        self.why = muted("")
        self.status = StatusLabel()
        card.body.addWidget(muted(IN_USE))
        card.body.addLayout(row(self.rename_button, self.cancel_button))
        card.body.addWidget(self.why)
        card.body.addWidget(self.status)
        return card

    def _build_history(self) -> Card:
        card = Card("Desfazer")
        self.history_text = StatusLabel()
        self.history_list = _list("Arquivos da última renomeação")
        self.undo_button = button("Desfazer esta renomeação")
        self.undo_button.clicked.connect(lambda: self.undo(self.last))
        self.possible_button = button("Desfazer só os que podem voltar")
        self.possible_button.clicked.connect(lambda: self.undo(self.last, only_possible=True))
        self.possible_button.hide()
        self.forget_button = button("Apagar histórico…", "danger")
        self.forget_button.clicked.connect(self.forget)
        self.history_status = StatusLabel()
        card.body.addWidget(self.history_text)
        card.body.addWidget(self.history_list)
        card.body.addLayout(row(self.undo_button, self.possible_button, self.forget_button))
        card.body.addWidget(self.history_status)
        if type(self.ctx.data) is MemoryData:
            card.body.addWidget(muted(VOLATILE))
        return card

    # --- Arquivos ---

    def choose_folder(self) -> None:
        if chosen := dialogs.ask_directory(self):
            self.add_paths([Path(chosen)])

    def add_paths(self, paths: Iterable[Path]) -> None:
        if self._locked():
            return
        self.sources += [path for path in paths if path not in self.sources]
        self._read()

    def _recursive_changed(self) -> None:
        if self.sources and not self._locked():
            self._read()

    def clear(self) -> None:
        if self._locked():
            return
        self.sources = []
        self.files_status.clear()
        self.cloud_note.clear()
        self.names.set_items([])

    def _read(self) -> None:
        """Lê de novo o que foi escolhido. Quem continua igual mantém o nome pedido."""
        sources, recursive = list(self.sources), self.recursive.isChecked()

        def work() -> tuple[list[plan.Item], list[str], bool]:
            items, warnings = plan.collect(sources, recursive=recursive)
            return items, warnings, any(map(cloud.synced, {item.path.parent for item in items}))

        def done(found: tuple[list[plan.Item], list[str], bool]) -> None:
            items, warnings, synced = found
            self._set_busy("")
            self.names.set_items(items)
            if not items:
                warnings = ["Nenhum arquivo para renomear.", *warnings]
            self.files_status.show_message("\n".join(warnings), "warn")
            self.cloud_note.show_message(SYNCED if synced else "", "warn")

        def failed(error: Exception) -> None:
            self._set_busy("")
            self.names.set_items([])
            self.files_status.show_message(_explain(error), "error")

        self._set_busy("Lendo os nomes…")
        self._worker.submit(work, done, failed)

    # --- Nomes novos ---

    def _rules(self) -> rules.Rules:
        return rules.Rules(
            find=self.find.text(),
            replace=self.replace.text(),
            match_case=self.match_case.isChecked(),
            prefix=self.prefix.text(),
            suffix=self.suffix.text(),
            case=self.case.currentData(),
            number=self.number.currentData(),
            start=self.start.value(),
            digits=self.digits.value(),
            date=self.date.currentData(),
            strip_accents=self.strip_accents.isChecked(),
            spaces=self.spaces.currentData(),
        )

    def fill_with_rules(self) -> None:
        if self._locked():
            return
        chosen = self._rules()
        if chosen == rules.Rules(
            match_case=chosen.match_case, start=chosen.start, digits=chosen.digits
        ):
            self.rules_status.show_message("Preencha ao menos uma regra.", "warn")
            return
        self.rules_status.clear()
        items = [line.item for line in self.names.used()]
        self.names.propose(rules.apply_rules(items, chosen))

    def restore_names(self) -> None:
        if not self._locked():
            self.names.propose({line.item.path: None for line in self.names.lines})

    def leave_blocked(self) -> None:
        if not self._locked():
            self.names.use([line for line in self.names.lines if line.blocked], False)

    # --- Sugestões da IA ---

    def _withdraw(self) -> None:
        """A entrada do pedido mudou: a prévia do envio e o que faltava dela não valem mais."""
        self._stamp += 1
        self._remaining = None
        self.retry_button.hide()
        self.ai.withdraw()

    def review(self) -> None:
        """Mostra o que sairia. Só "Enviar agora" envia, e envia as mesmas mensagens."""
        if self._locked():
            return
        self._withdraw()
        self.ai.status.clear()
        stamp, instruction = self._stamp, self.instruction.toPlainText()
        items = [line.item for line in self.names.used()]
        personal = self.ai.mask_personal

        def work() -> tuple[suggest.Request, Sending]:
            request = suggest.prepare(items, instruction, personal=personal)
            return request, sending(request.conversations, request.protected)

        def done(found: tuple[suggest.Request, Sending]) -> None:
            self._set_busy("")
            if stamp == self._stamp:
                self._propose(*found)

        def failed(error: Exception) -> None:
            self._set_busy("")
            self.ai.status.show_message(_explain(error), "error")

        self._set_busy("Montando o pedido…")
        self._worker.submit(work, done, failed)

    def review_remaining(self) -> None:
        """Refazer também é um envio pago: tem a própria prévia e o próprio clique."""
        request = self._remaining
        if request is not None and not self._locked():
            self._propose(request, sending(request.conversations, request.protected))

    def _propose(self, request: suggest.Request, shown: Sending) -> None:
        async def ask() -> suggest.Suggestions:
            self._received = {}
            self._asking = True
            self._refresh()
            return await suggest.suggest(
                self.ctx.ai,
                self.ctx.ai_model,
                request,
                on_progress=self.ai.show_progress,
                on_batch=self._received.__setitem__,
            )

        self._request = request
        self.ai.propose(shown, ask, self._suggested, self._not_suggested, model=self.ctx.ai_model)

    def _suggested(self, found: suggest.Suggestions) -> None:
        self._asking = False
        self.ai.show_usage(found.usage, found.model or self.ctx.ai_model)
        self._fill(found)
        self._offer_remaining(found.failed)
        text = f"Sugestões na prévia: {_files(len(found.names))}. Confira antes de renomear."
        if found.warnings:
            self.ai.status.show_message("\n".join((text, *found.warnings)), "warn")
        else:
            self.ai.status.show_message(text, "ok")

    def _not_suggested(self, _: Exception) -> None:
        self._asking = False
        self._refresh()

    def _stopped(self) -> None:
        """Cancelar não joga fora os pedidos que já tinham voltado."""
        if not self._asking:
            return
        self._asking = False
        for found in self._received.values():
            self._fill(found)
        if self._received:
            missing = [i for i in range(len(self._request.batches)) if i not in self._received]
            self._offer_remaining(missing)
            self.ai.status.show_message(
                "Cancelado. As sugestões que já tinham chegado estão na prévia.", "warn"
            )
            used = [found.usage for found in self._received.values()]
            self.ai.show_usage(sum(used[1:], used[0]), self.ctx.ai_model)
        self._refresh()

    def _fill(self, found: suggest.Suggestions) -> None:
        """Só preenche a tabela, que confere tudo de novo. Quem ficou sem sugestão não muda."""
        waiting = dict.fromkeys((*found.missing, *found.notes))
        self.names.propose({**waiting, **found.names}, found.notes)

    def _offer_remaining(self, failed: Iterable[int]) -> None:
        failed = set(failed)
        self._remaining = self._request.only(failed) if failed else None
        self.retry_button.setVisible(bool(failed))

    # --- Conferência ---

    def _changed(self) -> None:
        self._version += 1
        self.plan = None
        if not self._checking:
            self._check()
        self._refresh()

    def _check(self) -> None:
        """Confere o lote inteiro fora da tela. Mudanças durante a conferência pedem outra."""
        self._checking, version = True, self._version
        used = self.names.used()
        items = [line.item for line in used]
        wanted = {line.item.path: line.wanted for line in used if line.wanted is not None}
        notes = {line.item.path: line.note for line in used if line.note}

        def finish(checked: plan.Plan | None, problem: str = "") -> None:
            self._checking = False
            if version != self._version:
                self._check()
                return
            self.plan = checked
            if checked is not None:
                self.names.show_plan(checked)
                self.table.refilter()
            self._refresh()
            if problem:
                self.summary.show_message(problem, "error")

        self._worker.submit(
            lambda: suggest.review(items, wanted, notes),
            finish,
            lambda error: finish(None, _explain(error)),
        )

    # --- Renomear e desfazer ---

    def rename(self) -> None:
        """Aplica a prévia que está na tela. Se a pasta mudou, nada muda e a prévia é refeita."""
        preview, data = self.plan, self.ctx.data
        if preview is None or self._why_not() or self._locked():
            return

        def work(cancel: threading.Event) -> apply.Outcome:
            for found in preview.rows:
                changes = found.status == plan.CHANGES
                if changes and isinstance(data, JsonData) and same_file(found.item.path, data.path):
                    raise RenameError("O histórico está entre os arquivos. Nada foi renomeado.")
            return apply.rename(preview, self._journal, cancel=cancel, on_progress=self._advance)

        moved = {
            found.item.path: found.item.path.with_name(found.new_name)
            for found in preview.rows
            if found.status == plan.CHANGES
        }
        self._move("Renomeando…", work, self.status, moved)

    def undo(self, batch: Batch | None, *, only_possible: bool = False) -> None:
        if batch is None or self._locked():
            return
        self._undo(batch, only_possible, self.history_status, self.possible_button)

    def undo_pending(self, _checked: bool = False, *, only_possible: bool = False) -> None:
        if self.pending is not None and not self._locked():
            self._undo(self.pending, only_possible, self.pending_status, self.pending_possible)

    def _undo(
        self, batch: Batch, only_possible: bool, label: StatusLabel, possible: QWidget
    ) -> None:
        def work(cancel: threading.Event) -> apply.Outcome:
            return apply.undo(
                batch,
                self._journal,
                only_possible=only_possible,
                cancel=cancel,
                on_progress=self._advance,
            )

        moved = {entry.folder / entry.new: entry.folder / entry.old for entry in batch.entries}
        self._move("Desfazendo…", work, label, moved, possible)

    def finish_pending(self) -> None:
        batch = self.pending
        if batch is None or self._locked():
            return

        def work(cancel: threading.Event) -> apply.Outcome:
            return apply.finish(batch, self._journal, cancel=cancel, on_progress=self._advance)

        moved = {entry.folder / entry.old: entry.folder / entry.new for entry in batch.entries}
        self._move("Concluindo…", work, self.pending_status, moved)

    def _move(
        self,
        what: str,
        work: Callable[[threading.Event], apply.Outcome],
        label: StatusLabel,
        moved: dict[Path, Path],
        possible: QWidget | None = None,
    ) -> None:
        """Faz ``work`` fora da tela e, no fim, lê de novo a pasta e o histórico.

        ``moved`` diz onde foi parar cada arquivo; ``possible`` é o botão que aparece se alguns não
        puderem voltar.
        """
        cancel = threading.Event()

        def ended(text: str, level: str) -> None:
            self._timer.stop()
            self._cancel = self._moving = None
            self.cancel_button.hide()
            self._set_busy("")
            self.ctx.clear_signal()
            label.show_message(text, level)
            self._load_history()
            if self.sources:
                self._read()

        def done(outcome: apply.Outcome) -> None:
            if outcome.complete:
                self.sources = [moved.get(path, path) for path in self.sources]
            if possible is not None:
                possible.setVisible(not outcome.complete and bool(outcome.failed))
            ended(_told(outcome), "ok" if outcome.complete else "warn")

        def failed(error: Exception) -> None:
            text = _explain(error)
            if not isinstance(error, RenameError | FileError):
                text += " Confira abaixo como ficaram os arquivos."
            ended(text, "error")

        for old in (self.status, self.history_status, self.pending_status):
            old.clear()
        for offer in (self.possible_button, self.pending_possible):
            offer.hide()
        self._fraction, self._cancel = 0.0, cancel
        self.cancel_button.setEnabled(True)
        self.cancel_button.show()
        self._set_busy(what)
        self.ctx.set_signal("busy", "Renomeando arquivos")
        self._timer.start()
        self._moving = self._worker.submit(lambda: work(cancel), done, failed)

    def _advance(self, fraction: float) -> None:
        self._fraction = fraction  # vem da outra thread: a tela lê no próprio ritmo

    def _show_progress(self) -> None:
        if self._cancel is None:
            return
        text = f"{self.busy} {self._fraction:.0%}"
        if self._cancel.is_set():
            text = "Cancelando: os nomes estão voltando…"
        self.summary.show_message(text, "busy")

    def cancel(self) -> None:
        if self._cancel is not None:
            self._cancel.set()
            self.cancel_button.setEnabled(False)
            self._show_progress()

    # --- Histórico ---

    def _load_history(self) -> None:
        """Lê os lotes guardados e procura os arquivos do interrompido, sem mudar nada."""

        def work() -> tuple[Batch | None, Batch | None, list[apply.Found], str]:
            pending = self._journal.pending()
            places = apply.inspect(pending) if pending else []
            return self._journal.last(), pending, places, self._journal.warning()

        def done(found: tuple[Batch | None, Batch | None, list[apply.Found], str]) -> None:
            self.last, self.pending, places, warning = found
            self._show_pending(places)
            self._show_history()
            if warning:
                self.history_status.show_message(warning, "warn")
            self._refresh()

        def failed(error: Exception) -> None:
            self.last = self.pending = None
            self._show_pending([])
            self._show_history()
            self.history_status.show_message(_explain(error), "error")
            self._refresh()

        self._worker.submit(work, done, failed)

    def _show_pending(self, places: list[apply.Found]) -> None:
        self._reachable = any(found.place != apply.MISSING for found in places)
        self.pending_card.setVisible(self.pending is not None)
        if self.pending is None:
            self.pending_list.clear()
            return
        text = f"Em {_when(self.pending)}, {_files(len(places))}. "
        if self._reachable:
            text += (
                "Alguns podem estar com um nome provisório, como “~renomeando-…”. Escolha voltar "
                "aos nomes originais ou terminar de renomear; até lá, nada é alterado."
            )
        else:
            text += (
                "Nenhum deles foi encontrado: a pasta pode ter mudado de lugar, ser de um disco "
                "desconectado ou de outro computador. Você pode renomear outros arquivos."
            )
        self.pending_text.show_message(text, "warn")
        lines, folder = [], None
        for found in places:
            entry = found.entry
            if entry.folder != folder:
                folder = entry.folder
                lines.append(f"{names.visible(str(folder))}:")
            now = f"agora “{names.visible(found.name)}”" if found.name else "não encontrado"
            lines.append(f"    {names.visible(entry.old)}  →  {names.visible(entry.new)}  ({now})")
        self.pending_list.setPlainText("\n".join(lines))

    def _show_history(self) -> None:
        batch = self.last
        self.history_list.setVisible(batch is not None)
        if batch is None:
            self.history_text.show_message("Nenhuma renomeação para desfazer.")
            self.history_list.clear()
            return
        folders = sorted({str(entry.folder) for entry in batch.entries})
        where = names.visible(folders[0])
        if len(folders) > 1:
            where += f" e mais {_number(len(folders) - 1)}"
        self.history_text.show_message(
            f"Última renomeação: {_when(batch)}, {_files(len(batch.entries))} em {where}."
        )
        self.history_list.setPlainText(
            "\n".join(
                f"{names.visible(entry.old)}  →  {names.visible(entry.new)}"
                for entry in batch.entries
            )
        )

    def forget(self) -> None:
        if self._locked() or not dialogs.confirm(
            self,
            "Apagar histórico",
            "Os nomes antigos guardados serão apagados, e as renomeações já feitas não poderão "
            "mais ser desfeitas. Nenhum arquivo é alterado.",
            "Apagar",
        ):
            return

        def done(_: None) -> None:
            self._set_busy("")
            self.possible_button.hide()
            self.history_status.show_message("Histórico apagado.", "ok")
            self._load_history()

        def failed(error: Exception) -> None:
            self._set_busy("")
            self.history_status.show_message(_explain(error), "error")

        self._set_busy("Apagando o histórico…")
        self._worker.submit(self._journal.clear, done, failed)

    # --- Estado da tela ---

    def _locked(self) -> bool:
        return bool(self.busy) or self._asking

    def _set_busy(self, what: str) -> None:
        self.busy = what
        self._refresh()

    def _refresh(self) -> None:
        """Textos e botões conforme a prévia e o que está rodando."""
        free, lines = not self._locked(), self.names.lines
        self.names.locked = not free
        inputs: tuple[QWidget, ...] = (self.drop, self.folder_button, self.recursive)
        for widget in inputs:
            widget.setEnabled(free)
        for widget in (
            self.clear_button,
            self.rules_button,
            self.restore_button,
            self.all_button,
            self.none_button,
        ):
            widget.setEnabled(free and bool(lines))
        self.instruction.setEnabled(free)
        if not self._asking:  # durante o pedido, o botão é do painel
            closed = self.ai.preview_box.isHidden()
            self.ai.run_button.setEnabled(free and closed and bool(lines))
        self.retry_button.setEnabled(free)
        self.leave_button.setEnabled(free and any(line.blocked for line in lines))
        reason = self._why_not()
        self.rename_button.setEnabled(free and not reason)
        changes = self.plan.changes if self.plan else 0
        self.rename_button.setText(f"Renomear {_files(changes)}" if changes else "Renomear")
        self.why.setText(reason)
        self.why.setVisible(free and bool(reason) and bool(lines))
        for widget in (self.pending_undo, self.pending_finish, self.pending_possible):
            widget.setEnabled(free and self._reachable)
        self.undo_button.setEnabled(free and self.last is not None)
        self.possible_button.setEnabled(free and self.last is not None)
        self.forget_button.setEnabled(free and self.last is not None)
        self.summary.show_message(*self._summary())
        self._show_detail()

    def _why_not(self) -> str:
        """Por que ainda não dá para renomear, ou ``""``."""
        if self.pending is not None and self._reachable:
            return "Antes, desfaça ou conclua a renomeação interrompida, no topo da tela."
        if self.plan is None:
            return "Espere a conferência dos nomes."
        blocked = sum(found.status == plan.BLOCKED for found in self.plan.rows)
        if blocked:
            what = "Um arquivo tem" if blocked == 1 else f"{_number(blocked)} arquivos têm"
            return f"{what} problema. Corrija o nome ou desmarque a linha para renomear os outros."
        return "" if self.plan.changes else "Nenhum nome vai mudar."

    def _summary(self) -> tuple[str, str]:
        lines = self.names.lines
        if self.busy:
            return self.busy, "busy"
        if not lines:
            return "Escolha os arquivos para ver a prévia.", ""
        if self._asking:
            return "Esperando as sugestões da IA. A lista fica parada até elas chegarem.", "busy"
        if self.plan is None:
            return "Conferindo os nomes…", "busy"
        blocked = sum(found.status == plan.BLOCKED for found in self.plan.rows)
        same = len(self.plan.rows) - blocked - self.plan.changes
        parts = [f"Mudam: {_number(self.plan.changes)}", f"Com problema: {_number(blocked)}"]
        parts += [f"Sem mudança: {_number(same)}"]
        parts += [f"Ficam de fora: {_number(len(lines) - len(self.plan.rows))}"]
        return f"{'. '.join(parts)}.", "warn" if blocked else ""

    def _selected(self) -> Line | None:
        index = self.table.filter.mapToSource(self.table.currentIndex())
        return self.names.lines[index.row()] if index.isValid() else None

    def _show_detail(self) -> None:
        """A linha escolhida por extenso: na tabela, um nome comprido é cortado."""
        line = self._selected()
        text = ""
        if line is not None:
            old = names.visible(line.item.path.name)
            new = names.visible(line.row.new_name if line.row and line.used else "") or old
            text = f"{old}  →  {new}\n{line.state()}"
        self.detail.show_message(text)

    def shutdown(self) -> None:
        """Se estiver renomeando, espera os nomes voltarem ou o lote terminar."""
        self.ai.shutdown()
        self._unsubscribe()
        self._timer.stop()
        if self._cancel is not None:
            self._cancel.set()
        self._worker.close()
        if self._moving is not None and not self._moving.cancelled():
            # Passado o prazo, a thread segue, e o lote já anotado aparece como interrompido.
            futures.wait([self._moving], _CLOSING)


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    from .cli import default_history

    # O mesmo arquivo da linha de comando: dá para desfazer lá o que foi feito aqui.
    context = StandaloneContext("renomear_lote", data=JsonData(default_history()))
    raise SystemExit(run_page(RenamePage, context, title="Renomear em lote"))
