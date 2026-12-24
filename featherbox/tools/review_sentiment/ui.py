"""Tela do analisador de sentimento."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QLabel,
    QPlainTextEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from featherbox_kit.qt import dialogs
from featherbox_kit.qt.ai_panel import AIPanel
from featherbox_kit.qt.widgets import (
    Card,
    FileDropArea,
    SaveButton,
    StatusLabel,
    ToolPage,
    button,
    muted,
    row,
)

from . import logic, table

PRIVACY = (
    "“Revisar envio” mostra o texto exato, e só “Enviar agora” o manda para a DeepSeek, fora deste "
    "computador. Do CSV, só sai a coluna escolhida."
)
_EXTENSIONS = ("csv", "tsv")
_SAMPLE = 5  # linhas da amostra


def _box(name: str, height: int, placeholder: str = "") -> QPlainTextEdit:
    box = QPlainTextEdit()
    box.setAccessibleName(name)
    box.setPlaceholderText(placeholder)
    box.setTabChangesFocus(True)
    box.setMinimumHeight(height)
    return box


@dataclass
class _Run:
    """Uma análise: de onde veio e o que já chegou dela, que não precisa ser pago de novo."""

    source: table.Selection | None
    name: str  # do arquivo; vazio se o texto foi colado
    report: logic.Report | None = None


class ReviewSentimentPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.path: Path | None = None
        self.table: table.Table | None = None  # o CSV aberto; sem ele, vale o texto colado
        self.current: _Run | None = None  # o que está em "Análise"
        self.running: _Run | None = None
        self._work = 0  # muda a cada alteração da entrada: um resultado antigo é descartado
        self.body.addWidget(self._build_source())
        self.body.addWidget(self._build_result())
        self.body.addStretch(1)
        self._count()

    # --- Montagem ---

    def _build_source(self) -> Card:
        card = Card("Comentários")
        self.input = _box(
            "Comentários",
            200,
            "Um comentário por linha, ou separados por uma linha vazia se tiverem várias linhas",
        )
        self.input.textChanged.connect(self._changed)
        self.drop = FileDropArea("Ou arraste um CSV aqui, ou clique para escolher", _EXTENSIONS)
        self.drop.files_selected.connect(lambda paths: self.open_file(paths[0]))
        self.open_button = button("Abrir CSV…", icon="folder")
        self.open_button.clicked.connect(self.choose_file)
        self.close_button = button("Fechar CSV")
        self.close_button.clicked.connect(self.close_file)
        self.header = QCheckBox("A primeira linha do CSV é o cabeçalho")
        self.header.setChecked(True)
        self.header.toggled.connect(self._header_toggled)
        self.counter = muted("")
        self.file_status = StatusLabel()
        self.ai = AIPanel(self.ctx, PRIVACY, "Revisar envio", maskable=True)
        self.ai.run_button.clicked.connect(self.review)
        self.ai.cancel_button.clicked.connect(self._cancelled)
        self.ai.mask_changed.connect(self._discard_work)
        card.body.addWidget(self.input)
        card.body.addWidget(self._build_file())
        card.body.addWidget(self.drop)
        card.body.addWidget(self.header)
        card.body.addLayout(row(self.open_button, self.close_button))
        card.body.addWidget(self.file_status)
        card.body.addWidget(self.counter)
        card.body.addWidget(self.ai)
        return card

    def _build_file(self) -> QWidget:
        self.file_name = muted("")
        self.column = QComboBox()
        self.column.setAccessibleName("Coluna dos comentários")
        self.column.setMinimumContentsLength(12)
        self.column.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.column.currentIndexChanged.connect(self._changed)
        self.sample = QTableWidget(0, 0)
        self.sample.setAccessibleName("Amostra do CSV")
        self.sample.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.sample.setTabKeyNavigation(False)
        self.sample.setWordWrap(False)
        self.sample.setFixedHeight(200)
        self.file_box = QWidget()
        layout = QVBoxLayout(self.file_box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(self.file_name)
        layout.addLayout(row(QLabel("Coluna dos comentários"), self.column))
        layout.addWidget(self.sample)
        self.file_box.hide()
        return self.file_box

    def _build_result(self) -> Card:
        self.result_card = card = Card("Análise")
        self.origin = muted("")
        self.status = StatusLabel()
        self.warnings = StatusLabel()
        self.output = _box("Relatório", 340)
        self.output.setReadOnly(True)
        self.complete_button = button("", icon="refresh")
        self.complete_button.clicked.connect(self.complete)
        self.complete_note = muted("É um novo pedido pago, com prévia. O que já chegou não muda.")
        self.summary_button = button("Gerar resumo geral com IA", icon="sparkles")
        self.summary_button.clicked.connect(self.summarize)
        self.summary_note = muted(
            "Os temas dos lotes já foram somados neste computador. O resumo é opcional: um novo "
            "pedido pago, com prévia, só com a contagem e os nomes dos temas."
        )
        copy = button("Copiar")
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.output.toPlainText()))
        self.export_button = button("Gerar CSV", icon="file")
        self.export_button.clicked.connect(self.export_file)
        self.save_button = SaveButton(self.ctx)
        self.save_button.saved.connect(
            lambda path: self.export_status.show_message(f"Salvo em {path}", "ok")
        )
        self.export_status = StatusLabel()
        for widget in (self.origin, self.status, self.warnings):
            card.body.addWidget(widget)
        card.body.addLayout(row(self.complete_button))
        card.body.addWidget(self.complete_note)
        card.body.addLayout(row(self.summary_button))
        card.body.addWidget(self.summary_note)
        card.body.addWidget(self.output)
        card.body.addWidget(muted("Classificação feita por IA: pode conter erros."))
        card.body.addLayout(row(copy, self.export_button, self.save_button))
        card.body.addWidget(
            muted(
                "O CSV traz todas as linhas e colunas, na ordem, mais “sentimento” e “temas”. "
                "Célula que a planilha leria como fórmula recebe um apóstrofo na frente."
            )
        )
        card.body.addWidget(muted(self.ctx.unsaved_note))
        card.body.addWidget(self.export_status)
        card.hide()
        return card

    def apply_params(self, params: dict[str, Any]) -> None:
        """Só preenche o campo: o envio continua dependendo do clique."""
        if isinstance(params.get("reviews"), str):
            self.close_file()
            self.input.setPlainText(params["reviews"])

    # --- Entrada ---

    def _discard_work(self) -> None:
        self._work += 1
        if self.running is None:
            self.ai.status.clear()
            self.ai.run_button.setEnabled(True)

    def _changed(self) -> None:
        self._discard_work()
        self.ai.withdraw()
        self._count()

    def _selection(self) -> table.Selection | None:
        return self.table.select(self.column.currentIndex()) if self.table else None

    def _count(self) -> None:
        selection = self._selection()
        if selection is None:
            total = len(logic.split_reviews(self.input.toPlainText()))
            self.counter.setText(f"{total} comentário(s) detectado(s)")
            return
        text = f"{logic.show_number(len(selection.reviews))} comentário(s) nesta coluna."
        if selection.empty:
            text += (
                f" {logic.show_number(selection.empty)} linha(s) sem comentário não são enviadas; "
                f"no CSV gerado, continuam no lugar como “{logic.UNCLASSIFIED}”. A numeração do "
                "relatório conta só os comentários."
            )
        self.counter.setText(text)

    def choose_file(self) -> None:
        patterns = " ".join(f"*.{extension}" for extension in _EXTENSIONS)
        chosen = dialogs.ask_open_paths(self, filters=f"CSV ({patterns})")
        if chosen:
            self.open_file(chosen[0])

    def _header_toggled(self) -> None:
        if self.path is not None:
            self.open_file(self.path)

    def open_file(self, path: Path) -> asyncio.Task:
        """Lê e mostra uma amostra. Nada é enviado."""
        self.close_file()
        self.path = path = Path(path)
        header = self.header.isChecked()
        self.file_status.show_message("Lendo o arquivo…", "busy")
        return self._in_thread(
            lambda: table.load(path, header=header),
            self._opened,
            lambda text: self.file_status.show_message(text, "error"),
        )

    def _opened(self, found: table.Table) -> None:
        self.table = found
        columns = found.columns
        self.column.blockSignals(True)
        self.column.clear()
        self.column.addItems([logic.start(name, 60) for name in columns])
        self.column.setCurrentIndex(found.suggested())
        self.column.blockSignals(False)
        self.file_name.setText(f"{self.path.name}, {logic.show_number(len(found.rows))} linha(s)")
        self.sample.clear()
        self.sample.setColumnCount(len(columns))
        self.sample.setHorizontalHeaderLabels([logic.start(name, 40) for name in columns])
        rows = found.rows[:_SAMPLE]
        self.sample.setRowCount(len(rows))
        for index, cells in enumerate(rows):
            for column, cell in enumerate(cells):
                self.sample.setItem(index, column, QTableWidgetItem(logic.start(cell, 120)))
        self.sample.resizeColumnsToContents()
        for column in range(len(columns)):
            self.sample.setColumnWidth(column, min(self.sample.columnWidth(column), 360))
        self.file_status.show_message("\n".join(found.notes), "warn" if _doubts(found) else "")
        self._show_file(True)
        self._changed()

    def close_file(self) -> None:
        """Volta ao texto colado, que continua como estava."""
        self.path = self.table = None
        self.file_status.clear()
        self._show_file(False)
        self._changed()

    def _show_file(self, visible: bool) -> None:
        self.file_box.setVisible(visible)
        self.close_button.setVisible(visible)
        self.input.setVisible(not visible)

    def _in_thread(
        self,
        work: Callable[[], Any],
        on_done: Callable[[Any], None],
        on_error: Callable[[str], None],
    ) -> asyncio.Task:
        """Roda fora da interface. Se a entrada mudar antes do fim, o resultado é descartado."""
        self._work += 1
        ticket = self._work

        def done(result: Any) -> None:
            if ticket == self._work:
                on_done(result)

        def failed(error: Exception) -> None:
            if ticket != self._work:
                return
            if isinstance(error, logic.InputError):
                on_error(str(error))
            elif isinstance(error, OSError):
                on_error("Não foi possível ler o arquivo.")
            else:
                on_error(f"Erro inesperado ({type(error).__name__}).")

        return self.ctx.run_async(asyncio.to_thread(work), done, failed)

    # --- Pedido à IA ---

    def review(self) -> asyncio.Task | None:
        """Mostra o que sairia, sem enviar."""
        source = self._selection()
        content = self.input.toPlainText() if source is None else source.reviews
        run = _Run(source, self.path.name if source and self.path else "")
        return self._prepare(run, lambda personal: logic.prepare(content, personal=personal))

    def complete(self) -> asyncio.Task | None:
        """Prévia só com o que falta na análise da tela, mesmo que a entrada já seja outra."""
        return self._continue(logic.complete)

    def summarize(self) -> asyncio.Task | None:
        """Prévia do resumo geral da análise da tela."""
        return self._continue(logic.summarize)

    def _continue(self, build: Callable[..., logic.Request]) -> asyncio.Task | None:
        run = self.current
        if run is None or run.report is None:
            return None
        report = run.report
        return self._prepare(run, lambda personal: build(report, personal=personal))

    def _prepare(self, run: _Run, build: Callable[[bool], logic.Request]) -> asyncio.Task | None:
        if self.running is not None:
            return None
        self.ai.withdraw()
        personal = self.ai.mask_personal

        def work() -> tuple[logic.Request, Any]:
            request = build(personal)
            return request, logic.preview(request)

        def failed(text: str) -> None:
            self.ai.run_button.setEnabled(True)
            self.ai.status.show_message(text, "error")

        self.ai.run_button.setEnabled(False)
        self.ai.status.show_message("Preparando a prévia…", "busy")
        return self._in_thread(work, lambda result: self._propose(run, *result), failed)

    def _propose(self, run: _Run, request: logic.Request, shown: Any) -> None:
        arriving = _Run(run.source, run.name)

        def send() -> Coroutine[Any, Any, logic.Report]:
            self.running = arriving
            self._enable_more(False)
            # As mensagens são as da prévia: nada é lido da tela nem montado de novo.
            return logic.analyze(
                self.ctx.ai,
                self.ctx.ai_model,
                request,
                on_progress=self.ai.show_progress,
                on_partial=lambda report: setattr(arriving, "report", report),
            )

        def done(report: logic.Report) -> None:
            arriving.report = report
            self._finish(arriving)

        self.ai.propose(
            shown, send, done, lambda _: self._finish(arriving), model=self.ctx.ai_model
        )

    def _cancelled(self) -> None:
        if self.running is not None:
            self._finish(self.running)

    def _enable_more(self, enabled: bool) -> None:
        self.complete_button.setEnabled(enabled)
        self.summary_button.setEnabled(enabled)

    def _finish(self, run: _Run) -> None:
        """Mostra o que chegou. Sem nada novo, a análise anterior continua na tela."""
        self.running = None
        self._enable_more(True)
        report = run.report
        if report is None:
            return
        self.current = run
        self.save_button.set_artifact(None)
        self.export_status.clear()
        self.origin.setText(f"Arquivo: {run.name}" if run.name else "Texto colado")
        self.output.setPlainText(logic.render(report))
        self.warnings.show_message("\n".join(report.warnings), "warn")
        missing = report.unclassified
        if missing:
            total = logic.show_number(len(report.reviews))
            self.status.show_message(
                f"Análise parcial: {logic.show_number(missing)} de {total} comentários estão "
                f"{logic.UNCLASSIFIED}.",
                "warn",
            )
            self.complete_button.setText(f"Completar os que faltam ({logic.show_number(missing)})")
        elif report.warnings:
            self.status.show_message("Concluído. Leia os avisos.", "warn")
        else:
            self.status.show_message("Concluído.", "ok")
        self.complete_button.setVisible(missing > 0)
        self.complete_note.setVisible(missing > 0)
        self.summary_button.setVisible(report.open_summary)
        self.summary_note.setVisible(report.open_summary)
        self.ai.show_usage(report.usage, self.ctx.ai_model)
        self.result_card.show()

    # --- Exportação ---

    def export_file(self) -> asyncio.Task | None:
        run = self.current
        if run is None or run.report is None:
            return None
        report = run.report
        name = f"{Path(run.name).stem or 'comentarios'}-sentimento.csv"
        self.export_button.setEnabled(False)

        def done(data: bytes) -> None:
            self.export_button.setEnabled(True)
            if self.current is run:
                self.save_button.set_artifact(self.ctx.files.create(name, data))
                self.export_status.show_message("CSV gerado (ainda não salvo).")

        def failed(error: Exception) -> None:
            self.export_button.setEnabled(True)
            self.export_status.show_message(
                f"Não foi possível gerar o CSV ({type(error).__name__}).", "error"
            )

        return self.ctx.run_async(asyncio.to_thread(table.write, report, run.source), done, failed)

    def shutdown(self) -> None:
        self._work += 1
        self.running = None
        self.ai.shutdown()


def _doubts(found: table.Table) -> bool:
    """Se há o que conferir além do separador."""
    return len(found.notes) > 1 or len(found.columns) == 1


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    from .cli import deepseek_client

    context = StandaloneContext("review_sentiment", ai=deepseek_client())
    raise SystemExit(run_page(ReviewSentimentPage, context, title="Sentimento de reviews"))
