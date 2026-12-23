"""Tela da análise de espaço. Só mostra: nada aqui apaga, move ou altera arquivos."""

from __future__ import annotations

import asyncio
import threading
import time
from pathlib import Path

from PySide6.QtCore import QDir, Qt, QTimer
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import (
    QComboBox,
    QLabel,
    QPlainTextEdit,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from featherbox_kit.qt import dialogs
from featherbox_kit.qt.widgets import Card, StatusLabel, ToolPage, button, muted, row

from . import logic
from .treemap import count, plain_tip

MAX_ROWS = 200
_REFRESH_MS = 200
_CANCEL_PATIENCE = 2.0  # segundos até a tela deixar de esperar uma pasta que não responde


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


class DiskPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.task: asyncio.Task | None = None
        self.report: logic.Report | None = None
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
        return panel

    def _show_report(
        self, report: logic.Report | None, largest: list[logic.Folder] | None = None
    ) -> None:
        self.report = report
        self.results.setVisible(report is not None)
        if report is None:
            return
        self._show_summary(report)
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

    def shutdown(self) -> None:
        self._latest = None
        if self._cancel is not None:
            self._cancel.set()
            self._finish()


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    raise SystemExit(run_page(DiskPage, StandaloneContext("espaco_disco"), title="Espaço em disco"))
