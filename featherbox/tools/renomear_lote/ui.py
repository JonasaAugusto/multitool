"""Tela de renomear em lote: nada muda no disco sem o clique em Renomear, depois da prévia."""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Callable, Iterable
from concurrent import futures
from functools import partial
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QLineEdit,
    QSpinBox,
    QWidget,
)

from featherbox_kit.files import FileError
from featherbox_kit.qt import dialogs
from featherbox_kit.qt.widgets import (
    Card,
    FileDropArea,
    StatusLabel,
    ToolPage,
    button,
    muted,
    row,
)

from . import cloud, names, plan, rules, suggest
from .journal import RenameError
from .table import Line, NamesTable

SYNCED = (
    "Esta pasta parece sincronizada com a nuvem: os nomes novos chegam também aos outros "
    "aparelhos. Não renomeie a mesma pasta em dois computadores ao mesmo tempo."
)
_CASES = (("Manter", ""), ("minúsculas", "lower"), ("Título em Português", "title"))
_SIDES = (("Não", ""), ("Antes do nome", "before"), ("Depois do nome", "after"))
_SPACES = (("Manter", ""), ("Trocar por -", "-"), ("Trocar por _", "_"))
_log = logging.getLogger(__name__)


def _number(value: int) -> str:
    return f"{value:,}".replace(",", ".")


def _files(count: int) -> str:
    return f"{_number(count)} {'arquivo' if count == 1 else 'arquivos'}"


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

        return self._pool.submit(run)

    def _deliver(self, call: Callable[[], None]) -> None:
        if not self._closed:
            call()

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


class RenamePage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.sources: list[Path] = []  # o que a pessoa escolheu: arquivos e pastas
        self.plan: plan.Plan | None = None  # None enquanto a prévia não foi conferida
        self.busy = ""  # o trabalho em andamento, em palavras
        self._version = 0  # muda a cada edição; a conferência de outra versão não vale
        self._checking = False
        self._worker = _Worker(self)
        for card in (self._build_files(), self._build_rules(), self._build_preview()):
            self.body.addWidget(card)
        self.body.addStretch(1)
        self._refresh()

    # --- Montagem ---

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

    def _build_preview(self) -> Card:
        card = Card("Prévia")
        self.summary = StatusLabel()
        self.table = NamesTable()
        self.names = self.table.names
        self.names.changed.connect(self._changed)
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

    # --- Estado da tela ---

    def _locked(self) -> bool:
        return bool(self.busy)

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
        self.leave_button.setEnabled(free and any(line.blocked for line in lines))
        self.summary.show_message(*self._summary())
        self._show_detail()

    def _summary(self) -> tuple[str, str]:
        lines = self.names.lines
        if self.busy:
            return self.busy, "busy"
        if not lines:
            return "Escolha os arquivos para ver a prévia.", ""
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
        self._worker.close()
