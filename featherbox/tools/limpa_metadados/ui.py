"""Tela do limpador de metadados: vários arquivos de uma vez, com o que saiu e o que ficou."""

from __future__ import annotations

import asyncio
import logging
import multiprocessing
import threading
from collections.abc import Iterable
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QVBoxLayout,
    QWidget,
)

from featherbox_kit.qt import dialogs
from featherbox_kit.qt.widgets import (
    Card,
    FileDropArea,
    StatusLabel,
    ToolPage,
    button,
    muted,
    plain_tip,
    row,
    subtitle,
)

from . import logic, media
from .report import Cancelled, CleanError, Finding, NeedsConsent, Report

NOTE = (
    "Confira em cada arquivo o que restou: nem todo dado pode ser tirado. O conteúdo visível, como "
    "rostos, placas, textos e vozes, não muda. Os originais não são alterados."
)
MAX_FILES = 500
_log = logging.getLogger(__name__)
_Job = tuple[Path, Path]  # original e cópia


class _DropArea(FileDropArea):
    """Aceita qualquer arquivo arrastado: o recusado aparece no resultado, com o motivo."""

    def accepted(self, paths: Iterable[Path]) -> list[Path]:
        return [path for path in paths if path.is_file()]


class CleanerPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.task: asyncio.Task | None = None
        self.stop: threading.Event | None = None  # existe enquanto há limpeza em andamento
        self._build_files()
        self._build_action()
        self._build_results()
        self.body.addStretch(1)
        self._changed()

    # -- montagem -------------------------------------------------------------------
    def _build_files(self) -> None:
        self.files_card = card = Card("1. Arquivos")
        extensions = [suffix for group in logic.EXTENSIONS.values() for suffix in group]
        drop = _DropArea(
            "Arraste fotos, PDF, Word, Excel, PowerPoint, áudio e vídeo aqui, ou clique para "
            "escolher",
            extensions=extensions,
            multiple=True,
        )
        drop.files_selected.connect(self.add_files)
        card.body.addWidget(drop)
        self.files = QListWidget()
        self.files.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.files.setMinimumHeight(110)
        card.body.addWidget(self.files)
        self.remove_button = button("Tirar da lista")
        self.remove_button.clicked.connect(self.remove_selected)
        self.clear_button = button("Esvaziar lista")
        self.clear_button.clicked.connect(self.clear_files)
        self.count = muted("")
        self.count.setWordWrap(False)
        card.body.addLayout(row(self.remove_button, self.clear_button, self.count))
        try:
            media.programs()
        except CleanError as error:
            card.body.addWidget(muted(str(error)))
        self.body.addWidget(card)

    def _build_action(self) -> None:
        card = Card("2. Cópias sem metadados")
        self.run_button = button("Limpar e salvar em…", "primary", "save")
        self.run_button.clicked.connect(self.start)
        self.cancel_button = button("Cancelar", "danger")
        self.cancel_button.clicked.connect(self.cancel)
        self.cancel_button.setEnabled(False)
        card.body.addLayout(row(self.run_button, self.cancel_button))
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.hide()
        self.status = StatusLabel()
        for widget in (self.progress, self.status, muted(NOTE)):
            card.body.addWidget(widget)
        self.body.addWidget(card)

    def _build_results(self) -> None:
        self.results = QWidget()
        self.results_box = QVBoxLayout(self.results)
        self.results_box.setContentsMargins(0, 0, 0, 0)
        self.results_box.setSpacing(12)
        self.body.addWidget(self.results)

    # -- lista de arquivos ------------------------------------------------------------
    def paths(self) -> list[Path]:
        return [
            self.files.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.files.count())
        ]

    def add_files(self, paths: list[Path]) -> None:
        known = {path.resolve() for path in self.paths()}
        refused = 0
        for path in map(Path, paths):
            if path.resolve() in known:
                continue
            refused += len(known) >= MAX_FILES
            if len(known) < MAX_FILES:
                known.add(path.resolve())
                item = QListWidgetItem(path.name)
                item.setToolTip(plain_tip(str(path)))
                item.setData(Qt.ItemDataRole.UserRole, path)
                self.files.addItem(item)
        self._changed()
        if refused:
            text = f"O limite é de {MAX_FILES} arquivos por vez: {refused} ficaram de fora."
            self.status.show_message(text, "warn")

    def remove_selected(self) -> None:
        for item in self.files.selectedItems():
            self.files.takeItem(self.files.row(item))
        self._changed()

    def clear_files(self) -> None:
        self.files.clear()
        self._changed()

    def _changed(self) -> None:
        total = self.files.count()
        self.count.setText(f"{total} arquivo(s)." if total else "Nenhum arquivo.")
        self.run_button.setEnabled(total > 0)

    # -- limpeza ----------------------------------------------------------------------
    def start(self) -> None:
        sources = self.paths()
        if not sources or self.stop is not None:
            return
        folder = dialogs.ask_directory(self, str(sources[0].parent))
        if not folder:
            return
        while item := self.results_box.takeAt(0):
            item.widget().deleteLater()
        targets = logic.destinations(sources, Path(folder), skip_existing=True)
        self._saved = self._failed = 0
        self._launch(list(zip(sources, targets, strict=True)), accept_loss=False)

    def _launch(self, jobs: list[_Job], accept_loss: bool) -> None:
        self.stop = threading.Event()
        self._busy(True)
        self.progress.setRange(0, len(jobs) if len(jobs) > 1 else 0)
        self.task = self.ctx.run_async(
            self._clean_all(jobs, accept_loss, self.stop), self._done, self._crashed
        )

    async def _clean_all(
        self, jobs: list[_Job], accept_loss: bool, stop: threading.Event
    ) -> list[_Job]:
        """Limpa um por vez e devolve os que dependem de o usuário aceitar uma perda."""
        waiting = []
        for number, (source, target) in enumerate(jobs, start=1):
            self.status.show_message(f"Limpando {number} de {len(jobs)}: {source.name}…", "busy")
            try:
                # A gravação inteira fica na thread: se a tela fechar, é ela que apaga o parcial.
                report = await asyncio.to_thread(self._clean, source, target, accept_loss, stop)
            except Cancelled:
                break
            except NeedsConsent:
                waiting.append((source, target))
            except Exception as error:  # um arquivo ruim não impede os outros
                self._failed += 1
                text = logic.explain(error)
                if text.startswith("Erro inesperado"):  # a exceção pode trazer dados do arquivo
                    _log.error("Falha inesperada na limpeza: %s", type(error).__name__)
                self._add_failure(source, text)
            else:
                self._saved += 1
                self._show_report(source, target, report)
            self.progress.setValue(number)
        return waiting

    def _clean(
        self, source: Path, target: Path, accept_loss: bool, stop: threading.Event
    ) -> Report:
        with self.ctx.files.saving_to(target) as partial:
            return logic.clean(source, partial, accept_loss=accept_loss, cancel=stop)

    def _done(self, waiting: list[_Job]) -> None:
        cancelled = self.stop is not None and self.stop.is_set()
        self._finished()
        if waiting and not cancelled:
            names = "\n".join(source.name for source, _ in waiting[:10])
            if len(waiting) > 10:
                names += f"\n… e mais {len(waiting) - 10}"
            question = (
                "A assinatura digital destes arquivos não sobrevive à limpeza: a cópia não terá "
                f"mais validade de documento assinado.\n\n{names}\n\nLimpar mesmo assim?"
            )
            if dialogs.confirm(
                self, "Assinatura digital", question, "Limpar e perder a assinatura"
            ):
                self._launch(waiting, accept_loss=True)
                return
        for source, _ in waiting:
            self._failed += 1
            self._add_failure(source, "Tem assinatura digital, que se perderia na limpeza.")
        self._summarize(cancelled)

    def _summarize(self, cancelled: bool) -> None:
        parts = ["Cancelado."] if cancelled else []
        parts.append(f"{self._saved} cópia(s) salva(s).")
        if self._failed:
            parts.append(f"{self._failed} arquivo(s) não foram salvos: veja o motivo abaixo.")
        if self._saved:
            parts.append("Confira abaixo o que restou em cada uma.")
        level = "warn" if cancelled or (self._failed and self._saved) else "ok"
        self.status.show_message(" ".join(parts), level if self._saved or cancelled else "error")

    def _crashed(self, error: Exception) -> None:
        self._finished()
        _log.error("Falha inesperada na limpeza: %s", type(error).__name__)
        self.status.show_message(logic.explain(error), "error")

    def _finished(self) -> None:
        self.stop = None
        self._busy(False)

    def _busy(self, busy: bool) -> None:
        self.files_card.setEnabled(not busy)
        self.run_button.setEnabled(not busy and self.files.count() > 0)
        self.cancel_button.setEnabled(busy)
        self.progress.setVisible(busy)
        self.progress.setValue(0)

    def cancel(self) -> None:
        if self.stop is not None:
            self.stop.set()
            self.cancel_button.setEnabled(False)
            self.status.show_message("Cancelando…", "busy")

    # -- resultado --------------------------------------------------------------------
    def _show_report(self, source: Path, target: Path, report: Report) -> None:
        card = self._add_card(source)
        card.body.addWidget(muted(f"Salvo como {target.name}"))
        card.body.addWidget(_message(_listed("Removido", report.removed, "nada encontrado"), "ok"))
        left = _listed("Restou", report.remaining, "nada que a ferramenta reconheça")
        card.body.addWidget(_message(left, "warn" if report.remaining else ""))
        for warning in report.warnings:
            card.body.addWidget(muted(f"Aviso: {warning}"))

    def _add_failure(self, source: Path, reason: str) -> None:
        self._add_card(source).body.addWidget(_message(f"Não foi salvo. {reason}", "error"))

    def _add_card(self, source: Path) -> Card:
        card = Card()
        title = subtitle(source.name)
        title.setToolTip(plain_tip(str(source)))
        card.body.addWidget(title)
        self.results_box.addWidget(card)
        return card

    def shutdown(self) -> None:
        if self.stop is not None:
            self.stop.set()


def _message(text: str, level: str) -> StatusLabel:
    label = StatusLabel()
    label.show_message(text, level)
    return label


def _listed(title: str, findings: tuple[Finding, ...], empty: str) -> str:
    if not findings:
        return f"{title}: {empty}."
    lines = (
        f"• {item.name}: {item.detail}" if item.detail else f"• {item.name}" for item in findings
    )
    return "\n".join([f"{title}:", *lines])


if __name__ == "__main__":  # a limpeza de PDF abre outro processo, que passa por aqui
    from featherbox_kit.qt.host import StandaloneContext, run_page

    multiprocessing.freeze_support()
    context = StandaloneContext("limpa_metadados")
    raise SystemExit(run_page(CleanerPage, context, title="Limpar metadados"))
