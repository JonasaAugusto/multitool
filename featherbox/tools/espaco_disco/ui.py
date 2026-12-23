"""Tela da análise de espaço. Só mostra: nada aqui apaga, move ou altera arquivos."""

from __future__ import annotations

import asyncio
import heapq
import os
import threading
import time
from pathlib import Path

from PySide6.QtCore import QDir, QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from featherbox_kit.qt import dialogs
from featherbox_kit.qt.widgets import Card, StatusLabel, ToolPage, button, muted, row

from . import explorer, logic
from .treemap import Treemap, count, plain_tip

MAX_ROWS = 200
_REFRESH_MS = 200
_CANCEL_PATIENCE = 2.0  # segundos até a tela deixar de esperar uma pasta que não responde
_TRAIL_END = 3  # pastas mostradas no fim da trilha, além da primeira
_TRAIL_CHARS = 32


def _breakable(text: str) -> str:
    """Deixa um caminho comprido quebrar de linha, em vez de alargar a tela."""
    return text.replace("\\", "\\\u200b")


def _message(error: Exception) -> str:
    if isinstance(error, logic.DiskError):
        return _breakable(str(error))
    return f"Falha inesperada ({type(error).__name__})."


class _ElidedLabel(QLabel):
    """Uma linha em texto puro, cortada no meio quando não cabe; a dica traz o texto inteiro."""

    def __init__(self) -> None:
        super().__init__()
        self.full = ""
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def show_text(self, text: str) -> None:
        self.full = text
        self.setToolTip(plain_tip(text) if text else "")
        self._fit()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._fit()

    def _fit(self) -> None:
        middle = Qt.TextElideMode.ElideMiddle
        self.setText(self.fontMetrics().elidedText(self.full, middle, self.width()))


def _state(item: logic.Folder | logic.FileItem) -> str:
    if isinstance(item, logic.Folder):
        return "incompleta" if item.partial else ""
    if not item.online_only:
        return ""
    return "parte na nuvem" if item.allocated else "só na nuvem"


class _ItemTable(QTableWidget):
    """Itens do maior ao menor. Cada linha guarda o item e o caminho dele."""

    def __init__(self, title: str, share: str = "% do total") -> None:
        self.headers = (title, "No disco", "Aparente", share, "Arquivos", "Situação")
        super().__init__(0, len(self.headers))
        self.entries: list[tuple[logic.Folder | logic.FileItem, str]] = []
        self.setHorizontalHeaderLabels(self.headers)
        self.verticalHeader().hide()
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setTabKeyNavigation(False)
        self.setWordWrap(False)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.setMinimumHeight(260)
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)

    def fill(
        self,
        items: list[tuple[logic.Folder | logic.FileItem, str]],
        base: str,
        total: int,
    ) -> None:
        """``base`` é a pasta de onde partem os nomes; ``total``, os bytes que valem 100%."""
        with QSignalBlocker(self):
            self.entries = items
            self.clearContents()
            self.setRowCount(len(items))
            for index, (item, path) in enumerate(items):
                files = f"{item.file_count:,}" if isinstance(item, logic.Folder) else ""
                share = 100 * item.allocated / total if total else 0
                values = (
                    logic.visible(path.removeprefix(base).lstrip("\\/")),
                    logic.format_size(item.allocated),
                    logic.format_size(item.logical),
                    f"{share:.1f}%".replace(".", ","),
                    files.replace(",", "."),
                    _state(item),
                )
                for column, value in enumerate(values):
                    cell = QTableWidgetItem(value)
                    if 1 <= column <= 4:
                        cell.setTextAlignment(
                            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                        )
                    self.setItem(index, column, cell)
                self.item(index, 0).setToolTip(plain_tip(logic.visible(path)))

    def select(self, item: logic.Folder | logic.FileItem | None) -> None:
        """Marca a linha de ``item``, se houver, sem avisar."""
        found = next((i for i, (other, _) in enumerate(self.entries) if other is item), -1)
        with QSignalBlocker(self):
            self.setCurrentCell(found, 0 if found >= 0 else -1)
        self.viewport().update()


class DiskPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.task: asyncio.Task | None = None
        self.reveal_task: asyncio.Task | None = None
        self.selection: tuple[logic.Folder | logic.FileItem | None, str] = (None, "")
        self.report: logic.Report | None = None
        self.folder: logic.Folder | None = None  # a que está no mapa
        self._progress = logic.Progress()
        self._cancel: threading.Event | None = None  # o da análise em curso; None sem análise
        self._latest: threading.Event | None = None  # só o resultado desta análise é mostrado
        self._folders: list[str] = []  # pastas escolhidas, além das unidades
        self._cancelled_at = 0.0
        self._timer = QTimer(self, interval=_REFRESH_MS)
        self._timer.timeout.connect(self._tick)
        self.body.addWidget(self._build_choice())
        self.results = self._build_results()
        self.results.hide()
        self.body.addWidget(self.results, 1)
        self.body.addStretch()
        self.on_show()

    # -- escolha ------------------------------------------------------------
    def _build_choice(self) -> Card:
        card = Card("O que analisar")
        self.places = QComboBox()
        self.places.setPlaceholderText("Escolha uma unidade ou uma pasta")
        self.places.setMinimumContentsLength(28)
        self.places.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.places.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.places.setAccessibleName("Unidade ou pasta a analisar")
        self.places.currentIndexChanged.connect(self._update_buttons)
        self.choose_button = button("Escolher pasta…", icon="folder")
        self.choose_button.clicked.connect(self.choose)
        self.run_button = button("Analisar", "primary")
        self.run_button.clicked.connect(self._run_clicked)
        line = row(self.places, self.choose_button, self.run_button, stretch=False)
        line.setStretch(0, 1)
        card.body.addLayout(line)
        card.body.addWidget(
            muted(
                "Só leitura: nada é apagado, movido, aberto nem baixado da nuvem. "
                "Links e junções não são seguidos."
            )
        )
        self.status = StatusLabel()
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        card.body.addWidget(self.status)
        self.reading = _ElidedLabel()
        self.reading.setProperty("role", "muted")
        self.reading.hide()
        card.body.addWidget(self.reading)
        return card

    def on_show(self) -> None:
        """Atualiza as unidades: um pendrive pode ter entrado ou saído. Só pede as letras."""
        drives = [QDir.toNativeSeparators(item.absoluteFilePath()) for item in QDir.drives()]
        chosen = self.places.currentData()
        places = self._folders + [path for path in drives if path not in self._folders]
        if places == [self.places.itemData(i) for i in range(self.places.count())]:
            return
        self.places.clear()
        for path in places:
            self.places.addItem(logic.visible(path), path)
        self.places.setCurrentIndex(self.places.findData(chosen) if chosen else -1)
        self._update_buttons()

    def choose(self) -> None:
        chosen = dialogs.ask_directory(self, self.places.currentData() or "")
        if chosen:
            self.set_place(chosen)

    def set_place(self, path: str) -> None:
        """Só seleciona; a análise espera o clique."""
        path = QDir.toNativeSeparators(path)
        index = self.places.findData(path)
        if index < 0:
            self._folders.insert(0, path)
            self.places.insertItem(0, logic.visible(path), path)
            index = 0
        self.places.setCurrentIndex(index)

    def _update_buttons(self) -> None:
        running = self._cancel is not None
        cancelling = running and self._cancel.is_set()
        self.places.setEnabled(not running)
        self.places.setToolTip(plain_tip(self.places.currentText()))
        self.choose_button.setEnabled(not running)
        self.run_button.setText(
            "Cancelando…" if cancelling else "Cancelar" if running else "Analisar"
        )
        self.run_button.setEnabled(
            not cancelling and (running or self.places.currentData() is not None)
        )

    # -- análise ------------------------------------------------------------
    def _run_clicked(self) -> None:
        if self._cancel is None:
            self.analyze()
        else:
            self.cancel()

    def analyze(self) -> None:
        path = self.places.currentData()
        if path is None or self._cancel is not None:
            return
        self._show_report(None)
        self._progress = progress = logic.Progress()
        self._cancel = self._latest = cancel = threading.Event()
        self._update_buttons()
        self._timer.start()
        self._tick()

        async def work() -> tuple[logic.Report, list[logic.Folder]]:
            report = await asyncio.to_thread(logic.scan, Path(path), progress, cancel)
            return report, await asyncio.to_thread(logic.largest_folders, report, MAX_ROWS)

        def done(result: tuple[logic.Report, list[logic.Folder]]) -> None:
            if cancel is self._latest:
                self._finish()
                self._show_report(*result)

        def failed(error: Exception) -> None:
            if cancel is self._latest:
                self._finish()
                self.status.show_message(_message(error), "error")

        self.task = self.ctx.run_async(work(), done, failed)

    def cancel(self) -> None:
        if self._cancel is None:
            return
        self._cancel.set()
        self._cancelled_at = time.monotonic()
        self._update_buttons()
        self._tick()

    def _finish(self) -> None:
        self._timer.stop()
        self._cancel = None
        self.reading.hide()
        self._update_buttons()

    def _tick(self) -> None:
        if self._cancel is None:
            return
        if self._cancel.is_set():
            if time.monotonic() - self._cancelled_at < _CANCEL_PATIENCE:
                self.status.show_message("Cancelando…", "busy")
                return
            # O Windows ainda não respondeu (rede fora do ar, disco com defeito). A leitura para
            # assim que ele responder; até lá, a tela fica livre.
            self._finish()
            self.status.show_message(
                "Análise cancelada. A última pasta ainda não respondeu; se ela responder, o que já "
                "foi somado aparece aqui.",
                "warn",
            )
            return
        progress = self._progress
        self.status.show_message(
            f"Analisando: {count(progress.files, 'arquivo', 'arquivos')}, "
            f"{logic.format_size(progress.allocated)}",
            "busy",
        )
        self.reading.show_text(logic.visible(progress.current))
        self.reading.show()

    # -- resultado ----------------------------------------------------------
    def _build_results(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        card = Card("Resumo")
        self.summary = QLabel()
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        self.cloud = muted("")
        self.links = muted("")
        self.unread = StatusLabel()
        self.details_button = button("Ver o que não foi lido")
        self.details_button.setCheckable(True)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setFixedHeight(140)
        self.details_button.toggled.connect(self.details.setVisible)
        for widget in (self.summary, self.cloud, self.links, self.unread):
            card.body.addWidget(widget)
        card.body.addLayout(row(self.details_button))
        card.body.addWidget(self.details)
        layout.addWidget(card)
        layout.addWidget(self._build_items(), 1)
        return panel

    def _build_items(self) -> Card:
        card = Card("Onde está o espaço")
        self.up_button = button("Pasta acima")
        self.up_button.clicked.connect(self.go_up)
        self.trail = QHBoxLayout()
        self.trail.setSpacing(4)
        line = row(self.up_button, stretch=False)
        line.addLayout(self.trail)
        line.addStretch(1)
        card.body.addLayout(line)
        card.body.addWidget(
            muted(
                "O tamanho do bloco é o espaço no disco. Nome com \\ no fim é pasta: duplo clique "
                "ou Enter mostra o que há nela. As setas também andam pelo mapa."
            )
        )
        self.map = Treemap()
        self.map.selected.connect(self._map_selected)
        self.map.opened.connect(self.open_folder)
        self.map.up_requested.connect(self.go_up)
        card.body.addWidget(self.map, 1)

        self.tabs = QTabWidget()
        self.here = _ItemTable("Pasta", "% da pasta")
        self.here_note = muted("")
        self.folders = _ItemTable("Pasta")
        self.files = _ItemTable("Arquivo")
        self.files.setColumnHidden(4, True)
        whole = f"De tudo o que foi analisado, até {MAX_ROWS}."
        for table, title, note in (
            (self.here, "Pastas desta pasta", self.here_note),
            (self.folders, "Maiores pastas", muted(f"{whole} Cada pasta inclui as subpastas.")),
            (self.files, "Maiores arquivos", muted(whole)),
        ):
            tab = QWidget()
            layout = QVBoxLayout(tab)
            layout.setContentsMargins(0, 8, 0, 0)
            layout.addWidget(note)
            layout.addWidget(table)
            self.tabs.addTab(tab, title)
            table.itemSelectionChanged.connect(lambda t=table: self._row_selected(t))
            table.itemActivated.connect(lambda cell, t=table: self._row_opened(t, cell.row()))
        card.body.addWidget(self.tabs)

        self.chosen = _ElidedLabel()
        self.reveal_button = button("Mostrar no Explorer")
        self.reveal_button.clicked.connect(self.reveal)
        line = row(self.chosen, self.reveal_button, stretch=False)
        line.setStretch(0, 1)
        card.body.addLayout(line)
        self.reveal_status = StatusLabel()
        self.reveal_status.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        card.body.addWidget(self.reveal_status)
        return card

    def _show_report(
        self, report: logic.Report | None, largest: list[logic.Folder] | None = None
    ) -> None:
        self.report = report
        self.results.setVisible(report is not None)
        if report is None:
            self.folder = None
            self.map.set_folder(None)
            for table in (self.here, self.folders, self.files):
                table.fill([], "", 0)
            self._select(None, "")  # solta a árvore da análise anterior
            return
        self._show_summary(report)
        root = report.root
        self.folders.fill(
            [(folder, folder.path()) for folder in largest or ()], root.name, root.allocated
        )
        self.files.fill(
            [(item, path) for path, item in report.largest_files[:MAX_ROWS]],
            root.name,
            root.allocated,
        )
        self.open_folder(root)
        if report.cancelled:
            self.status.show_message(
                "Análise cancelada: o resultado é parcial, só com o que já tinha sido lido.", "warn"
            )
        elif report.error_count:
            self.status.show_message("Análise concluída, mas parte não pôde ser lida.", "warn")
        else:
            self.status.show_message("Análise concluída.", "ok")

    def _show_summary(self, report: logic.Report) -> None:
        root = report.root
        self.summary.setText(
            ("Resultado parcial\n" if report.cancelled else "")
            + f"Ocupado no disco: {logic.format_size(root.allocated)} em "
            f"{count(root.file_count, 'arquivo', 'arquivos')}\n"
            f"Tamanho aparente: {logic.format_size(root.logical)} (a soma do conteúdo dos arquivos)"
        )
        self.cloud.setText(
            f"Somente online: {logic.format_size(report.online_only_logical)} de arquivos que "
            "estão na nuvem, no todo ou em parte. O que falta aqui não ocupa o disco e não foi "
            "baixado."
        )
        self.cloud.setVisible(report.online_only_logical > 0)
        links = count(report.links_skipped, "link ou junção", "links e junções")
        self.links.setText(f"Não seguidos: {links}. O que há no destino não entrou na soma.")
        self.links.setVisible(report.links_skipped > 0)
        unread = count(report.error_count, "item não pôde ser lido", "itens não puderam ser lidos")
        self.unread.show_message(
            f"{unread}. O espaço real pode ser maior." if report.error_count else "", "warn"
        )
        lines = list(report.errors)
        if report.error_count > len(lines):
            lines.append(f"… e mais {report.error_count - len(lines)}.")
        self.details.setPlainText("\n".join(lines))
        self.details_button.setVisible(bool(lines))
        self.details_button.setChecked(False)
        self.details.hide()

    # -- navegação ----------------------------------------------------------
    def open_folder(self, folder: logic.Folder) -> None:
        """Mostra ``folder`` no mapa e na lista. Não abre nada fora da tela."""
        self.folder = folder
        self.map.set_folder(folder)
        base = folder.path()
        shown = heapq.nlargest(MAX_ROWS, folder.folders, key=lambda child: child.allocated)
        self.here.fill(
            [(child, os.path.join(base, child.name)) for child in shown], base, folder.allocated
        )
        total = count(len(folder.folders), "pasta", "pastas")
        self.here_note.setText(
            f"As {len(shown)} maiores de {total}." if len(shown) < len(folder.folders) else total
        )
        self._build_trail(folder)
        self._select(None, "")

    def go_up(self) -> None:
        folder = self.folder
        if folder is not None and folder.parent is not None:
            self.open_folder(folder.parent)
            self._select(folder, folder.path())

    def _build_trail(self, folder: logic.Folder) -> None:
        while self.trail.count():
            self.trail.takeAt(0).widget().deleteLater()
        chain = []
        step: logic.Folder | None = folder
        while step is not None:
            chain.insert(0, step)
            step = step.parent
        shown: list[logic.Folder | None] = list(chain)
        if len(chain) > _TRAIL_END + 1:
            shown = [chain[0], None, *chain[-_TRAIL_END:]]
        middle = Qt.TextElideMode.ElideMiddle
        for position, item in enumerate(shown):
            if position:
                self.trail.addWidget(QLabel("›"))
            if item is None:
                self.trail.addWidget(QLabel("…"))
                continue
            name = logic.visible(item.name)
            width = self.fontMetrics().averageCharWidth() * _TRAIL_CHARS
            crumb = button(self.fontMetrics().elidedText(name, middle, width).replace("&", "&&"))
            crumb.setToolTip(plain_tip(name))
            crumb.setEnabled(item is not folder)
            crumb.clicked.connect(lambda _=False, target=item: self.open_folder(target))
            self.trail.addWidget(crumb)
        self.up_button.setEnabled(folder.parent is not None)

    def _map_selected(self, item: logic.Folder | logic.FileItem | None) -> None:
        self._select(item, os.path.join(self.folder.path(), item.name) if item else "")

    def _row_selected(self, table: _ItemTable) -> None:
        index = table.currentRow()
        if index >= 0:
            self._select(*table.entries[index])

    def _row_opened(self, table: _ItemTable, index: int) -> None:
        item = table.entries[index][0]
        if isinstance(item, logic.Folder):
            self.open_folder(item)

    def _select(self, item: logic.Folder | logic.FileItem | None, path: str) -> None:
        """Deixa o mapa e as listas com o mesmo item marcado, onde ele aparecer."""
        self.selection = (item, path)
        if item is not None:  # sem item, o mapa já está sem destaque ou no bloco "Outros"
            self.map.select(item)
        for table in (self.here, self.folders, self.files):
            table.select(item)
        self.chosen.show_text(logic.visible(path) or "Selecione um item no mapa ou nas listas.")
        self.reveal_button.setEnabled(item is not None)
        self.reveal_status.clear()

    def reveal(self) -> None:
        """Seleciona o item no Explorer, sem abri-lo. Fora da interface: o Windows pode demorar."""
        item, path = self.selection
        if item is None:
            return
        self.reveal_status.clear()
        self.reveal_button.setEnabled(False)

        def done(_: None) -> None:
            self.reveal_button.setEnabled(self.selection[0] is not None)

        def failed(error: Exception) -> None:
            done(None)
            self.reveal_status.show_message(_message(error), "error")

        self.reveal_task = self.ctx.run_async(
            asyncio.to_thread(explorer.reveal, path), done, failed
        )

    def shutdown(self) -> None:
        self._latest = None
        if self._cancel is not None:
            self._cancel.set()
            self._finish()


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    raise SystemExit(run_page(DiskPage, StandaloneContext("espaco_disco"), title="Espaço em disco"))
