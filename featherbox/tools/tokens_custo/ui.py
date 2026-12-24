"""Tela da contagem de tokens e do custo por modelo.

O texto só existe na memória: não vai para ``ctx.data``, ``ctx.files``, log nem internet.
"""

from __future__ import annotations

import asyncio
import logging
import unicodedata
from datetime import date
from pathlib import Path
from typing import Any

from PySide6.QtCore import QLocale, QMimeData, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFormLayout,
    QHeaderView,
    QLineEdit,
    QPlainTextEdit,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
)

from featherbox_kit.files import FileError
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

from . import logic, report
from .prices import PEAK_NOTE, PriceTable
from .ui_prices import PriceDialog, PricesCard
from .ui_vocab import VocabularyCard
from .vocab import VOCABULARIES

PRICES_KEY = "precos"  # publicado: não muda mais
WAIT_MS = 500
LARGE_TEXT = 100_000  # acima disto a caixa de texto do Qt trava: o texto fica só na memória
_MAX_FIELD = 1_000_000_000
_MAX_SEARCH = 150
_HEADERS = (
    "Modelo",
    "Tokens",
    "Contagem",
    "Custo fora do pico",
    "Custo no pico",
    "Fonte do preço",
    "Data do preço",
)
_log = logging.getLogger(__name__)


def message(error: Exception) -> str:
    """Mensagem pronta ou, em erro inesperado, só o tipo: o texto do erro pode trazer o usuário."""
    if isinstance(error, logic.TokenError | FileError):
        return str(error)
    if isinstance(error, OSError):
        return "Não foi possível ler o arquivo."
    _log.error("Falha inesperada em tokens_custo: %s", type(error).__name__)
    return f"Falha inesperada ({type(error).__name__})."


def read_text(path: Path) -> str:
    """Lê um arquivo de texto; as quebras de linha viram "\\n", como na caixa de texto."""
    too_long = logic.TokenError(
        f"O arquivo passa do limite de {report.number(logic.MAX_CHARS)} caracteres."
    )
    with path.open("rb") as file:
        data = file.read(4 * logic.MAX_CHARS + 1)  # um caractere ocupa até 4 bytes
    if len(data) > 4 * logic.MAX_CHARS:
        raise too_long
    try:
        text = data.decode("utf-8-sig").replace("\r\n", "\n")
    except UnicodeDecodeError:  # sem "from": a exceção original carrega o conteúdo
        raise logic.TokenError("O arquivo não é um texto em UTF-8.") from None
    if "\0" in text:
        raise logic.TokenError("O arquivo não parece ser de texto.")
    if len(text) > logic.MAX_CHARS:
        raise too_long
    return text


def _plain(text: str) -> str:
    """Para a busca: sem acento nem diferença entre maiúsculas e minúsculas."""
    decomposed = unicodedata.normalize("NFD", text.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


class TextBox(QPlainTextEdit):
    """Caixa de texto que entrega à parte o que é grande demais para desenhar."""

    large_text = Signal(str)
    file_dropped = Signal(object)  # pathlib.Path

    def insertFromMimeData(self, source: QMimeData) -> None:
        paths = [Path(url.toLocalFile()) for url in source.urls() if url.isLocalFile()]
        if paths and paths[0].is_file():
            self.file_dropped.emit(paths[0])
            return
        pasted = source.text()
        if len(pasted) + self.document().characterCount() <= LARGE_TEXT:
            super().insertFromMimeData(source)
            return
        cursor = self.textCursor()
        before = self._between(0, cursor.selectionStart())
        after = self._between(cursor.selectionEnd(), self.document().characterCount() - 1)
        self.large_text.emit(before + pasted.replace("\r\n", "\n") + after)

    def _between(self, start: int, end: int) -> str:
        cursor = QTextCursor(self.document())
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        return cursor.selectedText().replace("\u2029", "\n")


def _token_field(name: str) -> QSpinBox:
    field = QSpinBox()
    field.setRange(0, _MAX_FIELD)
    field.setSingleStep(100)
    field.setLocale(QLocale(QLocale.Language.Portuguese, QLocale.Country.Brazil))
    field.setGroupSeparatorShown(True)
    field.setAccessibleName(name)
    return field


def details_text(line: report.Line, today: date) -> str:
    """Tudo o que explica os números de um modelo, para ler e copiar."""
    title = line.model if line.label == line.model else f"{line.label} ({line.model})"
    rows = [title]
    if line.count is not None:
        rows.append(f"{report.tokens_text(line.count)} tokens. {report.explanation(line.count)}")
    if line.problem:
        rows += ["", line.problem]
    for cost in line.costs:
        total = report.cost_text(line, peak=cost.price.band == "pico")
        rows += ["", f"Custo estimado ({report.band_text(cost.price)}): {total}"]
        rows += [f"  {part}" for part in report.part_lines(line, cost)]
        rows.append(f"  {report.origin_text(cost.price, today)}")
    if not line.costs:
        for price in line.prices:
            rates = "; ".join(
                f"{name} {report.rate(getattr(price, field))}"
                for field, name in report.RATES.items()
            )
            rows += ["", f"Preço por 1 milhão de tokens ({report.band_text(price)}): {rates}"]
            rows.append(f"  {report.origin_text(price, today)}")
    if line.prices and report.cost_text(line, peak=True) == report.UNKNOWN:
        rows += ["", f"Custo no pico: {report.UNKNOWN}."]
    notes = dict.fromkeys(price.note for price in line.shown_prices)
    if any(price.band == "pico" for price in line.prices):  # informado depois pelo usuário
        notes = dict.fromkeys(note.replace(PEAK_NOTE, "").strip() for note in notes)
    # A mesma observação pode vir repetida dentro da de outra faixa.
    if shown := [n for n in notes if n and not any(n != m and n in m for m in notes)]:
        rows += ["", *shown]
    return "\n".join(rows)


class TokensPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.task: asyncio.Task | None = None  # contagem em curso; nunca há duas
        self.read_task: asyncio.Task | None = None
        self.loaded: str | None = None  # arquivo ou texto grande, fora da caixa
        self.counts: dict[str, logic.Count] = {}
        self.lines: list[report.Line] = []
        self._again = False  # o texto mudou durante a contagem
        self._closed = False
        self._timer = QTimer(self, interval=WAIT_MS, singleShot=True)
        self._timer.timeout.connect(self.count_now)
        self.body.addWidget(self._build_input())
        self.body.addWidget(self._build_results())
        self.prices_card = PricesCard(ctx, lambda: self.prices)
        self.prices_card.accepted.connect(self._accept_update)
        self.prices_card.busy_changed.connect(self._update_buttons)
        self.prices_card.add_button.clicked.connect(self.add_model)
        self.body.addWidget(self.prices_card)
        self.vocabularies = {name: VocabularyCard(ctx, name) for name in VOCABULARIES}
        for card in self.vocabularies.values():
            card.downloaded.connect(self.count_now)
            self.body.addWidget(card)
        self.body.addStretch(1)
        self._load_prices()
        self._unsubscribe = ctx.data_restored.subscribe(self._load_prices)

    # -- texto --------------------------------------------------------------
    def _build_input(self) -> Card:
        card = Card("Texto")
        self.text = TextBox()
        self.text.setPlaceholderText("Cole ou digite o texto que seria enviado ao modelo")
        self.text.setAccessibleName("Texto a contar")
        self.text.setTabChangesFocus(True)
        self.text.setMinimumHeight(150)
        self.text.textChanged.connect(self._schedule)
        self.text.large_text.connect(self._load_pasted)
        self.text.file_dropped.connect(self.open_file)
        card.body.addWidget(self.text)
        self.drop = FileDropArea("Ou arraste um arquivo de texto, ou clique para escolher")
        self.drop.setMinimumHeight(64)
        self.drop.files_selected.connect(lambda paths: self.open_file(paths[0]))
        card.body.addWidget(self.drop)
        self.loaded_note = StatusLabel()
        card.body.addWidget(self.loaded_note)
        self.clear_button = button("Usar outro texto")
        self.clear_button.clicked.connect(self.clear_loaded)
        self.clear_button.hide()
        card.body.addLayout(row(self.clear_button))
        self.cached = _token_field("Tokens do cache")
        self.cached.setToolTip("Parte do texto que o provedor já tem no cache, cobrada mais barato")
        self.output = _token_field("Tokens de saída esperados")
        for field in (self.cached, self.output):
            field.valueChanged.connect(self.refresh)
        form = QFormLayout()
        form.addRow("Tokens do cache", self.cached)
        form.addRow("Tokens de saída esperados", self.output)
        card.body.addLayout(form)
        card.body.addWidget(
            muted("A contagem é feita neste computador. O texto não é salvo nem enviado.")
        )
        self.status = StatusLabel()
        card.body.addWidget(self.status)
        return card

    def open_file(self, path: Path) -> asyncio.Task:
        self.status.show_message("Lendo o arquivo…", "busy")

        def finish(show: Any) -> Any:
            def callback(outcome: Any) -> None:
                if self.read_task is task and not self._closed:  # outro arquivo pode ter vindo
                    self.read_task = None
                    show(outcome)

            return callback

        self.read_task = task = self.ctx.run_async(
            asyncio.to_thread(read_text, path),
            finish(lambda text: self._load_text(text, f"Arquivo {path.name}")),
            finish(lambda error: self.status.show_message(message(error), "error")),
        )
        return task

    def _load_pasted(self, text: str) -> None:
        self._load_text(text, "Texto colado")

    def _load_text(self, text: str, name: str) -> None:
        self.read_task = None
        self.loaded = text
        with QSignalBlocker(self.text):
            self.text.clear()
        self.text.hide()
        self.drop.hide()
        self.clear_button.show()
        self.loaded_note.show_message(
            f"{name}: {report.number(len(text))} caracteres. O conteúdo não é mostrado aqui."
        )
        self._forget_counts()

    def clear_loaded(self) -> None:
        self.loaded = None
        self.loaded_note.clear()
        self.clear_button.hide()
        self.text.show()
        self.drop.show()
        self._forget_counts()

    def _forget_counts(self) -> None:
        """Números de um texto ao lado de outro enganariam."""
        self.counts = {}
        self.refresh()
        self._schedule()

    # -- contagem -----------------------------------------------------------
    def _schedule(self) -> None:
        """Os números antigos seguem à vista por um instante: a mensagem diz que vão mudar."""
        self._again = self.task is not None
        self.status.show_message("Contando…", "busy")
        self._timer.start()

    def count_now(self) -> None:
        """Conta em outra thread, uma vez de cada vez: textos grandes não se acumulam."""
        self._timer.stop()
        if self._closed:
            return
        if self.task is not None:
            self._again = True
            return
        text = self.text.toPlainText() if self.loaded is None else self.loaded
        if not text:
            self.counts = {}
            self.status.clear()
            self.refresh()
            return
        self.status.show_message("Contando…", "busy")
        self._again = False
        self.task = self.ctx.run_async(
            asyncio.to_thread(logic.count_many, text, self._models(), self.ctx.models_dir),
            self._counted,
            self._count_failed,
        )

    def _finish_count(self) -> bool:
        """Encerra a contagem; False se o resultado já nasceu velho."""
        self.task = None
        if self._closed:
            return False
        if self._again:
            if not self._timer.isActive():
                self.count_now()
            return False
        return True

    def _counted(self, counts: dict[str, logic.Count]) -> None:
        if self._finish_count():
            self.counts = counts
            self.status.clear()
            self.refresh()

    def _count_failed(self, error: Exception) -> None:
        if self._finish_count():
            self.counts = {}
            self.refresh()
            self.status.show_message(message(error), "error")

    # -- resultado ----------------------------------------------------------
    def _build_results(self) -> Card:
        card = Card("Tokens e custo estimado por modelo")
        self.search = QLineEdit()
        self.search.setPlaceholderText("Buscar modelo ou provedor")
        self.search.setAccessibleName("Buscar modelo")
        self.search.setClearButtonEnabled(True)
        self.search.setMaxLength(_MAX_SEARCH)
        self.search.textChanged.connect(self._search_changed)
        card.body.addWidget(self.search)
        self.grid = QTableWidget(0, len(_HEADERS))
        self.grid.setAccessibleName("Tokens e custo por modelo")
        self.grid.setHorizontalHeaderLabels(_HEADERS)
        self.grid.verticalHeader().hide()
        self.grid.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.grid.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.grid.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.grid.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.grid.setTabKeyNavigation(False)
        self.grid.setWordWrap(False)
        self.grid.setMinimumHeight(340)
        header = self.grid.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.grid.itemSelectionChanged.connect(self._show_details)
        card.body.addWidget(self.grid)
        self.price_note = StatusLabel()
        card.body.addWidget(self.price_note)
        self.price_problem = StatusLabel()
        card.body.addWidget(self.price_problem)
        self.details = StatusLabel()
        card.body.addWidget(self.details)
        self.edit_button = button("Editar preço…")
        self.edit_button.clicked.connect(self.edit_price)
        self.restore_button = button("Restaurar preço original")
        self.restore_button.clicked.connect(self.restore_price)
        card.body.addLayout(row(self.edit_button, self.restore_button))
        return card

    def _load_prices(self) -> None:
        """No início e quando um backup troca os dados."""
        self.prices_card.reset()  # a proposta partia dos preços antigos
        problem = ""
        try:
            self.prices = PriceTable.load(self.ctx.data.get(PRICES_KEY))
        except FileError as error:
            self.prices, problem = PriceTable.load(), str(error)
        if self.prices.notices:
            problem = " ".join(self.prices.notices)
            problem += " Eles somem de vez na próxima mudança de preço."
        self.price_problem.show_message(problem, "warn")
        self._prices_changed()

    def _save_prices(self, table: PriceTable, done: str) -> None:
        """Grava só o que difere da tabela embutida. Se falhar, a tela fica como estava."""
        try:
            self.ctx.data.set(PRICES_KEY, table.to_dict())
        except FileError as error:
            self.price_problem.show_message(str(error), "error")
            return
        self.prices = table
        self.price_problem.show_message(done, "ok")
        self._prices_changed()
        self.ctx.confirm_change()

    def _accept_update(self, table: PriceTable) -> None:
        self._save_prices(table, "Preços do models.dev, não oficiais, aplicados.")

    def edit_price(self) -> None:
        if (model := self.selected_model()) and not self.prices_card.busy:
            self._open_dialog(model)

    def add_model(self) -> None:
        if not self.prices_card.busy:
            self._open_dialog(self._extra)

    def _open_dialog(self, model: str) -> None:
        before = self.prices
        dialog = PriceDialog(before, model, self)
        accepted = dialog.exec() == PriceDialog.DialogCode.Accepted
        table = dialog.table
        dialog.deleteLater()
        if not accepted:
            return
        if self.prices is not before:  # um backup restaurado com a caixa aberta
            self.price_problem.show_message("Os preços mudaram. Edite de novo.", "warn")
            return
        self._save_prices(table, "Preço salvo, como informado por você.")

    def restore_price(self) -> None:
        model = self.selected_model()
        if not model or self.prices_card.busy:
            return
        if dialogs.confirm(
            self,
            self.restore_button.text(),
            f"O preço atual de {model} será perdido.",
            self.restore_button.text(),
        ):
            table = self.prices.restored(model)
            done = "Preço original restaurado." if table.prices(model) else "Modelo retirado."
            self._save_prices(table, done)

    def _update_buttons(self) -> None:
        line = self.selected_line()
        free = line is not None and not self.prices_card.busy
        changed = free and any(price.origin != "embutido" for price in line.prices)
        builtin = line is not None and bool(PriceTable.load().prices(line.model))
        self.edit_button.setEnabled(free)
        self.edit_button.setText(
            "Editar preço…" if line is None or line.prices else "Informar preço…"
        )
        self.restore_button.setEnabled(changed)
        self.restore_button.setText(
            "Restaurar preço original" if builtin or not changed else "Retirar da tabela"
        )

    def _prices_changed(self) -> None:
        self._extra = self._typed_model()
        self.refresh()
        if set(self._models()) - set(self.counts):
            self._schedule()

    def _models(self) -> list[str]:
        return self.prices.models() + ([self._extra] if self._extra else [])

    def _typed_model(self) -> str:
        """Modelo fora da tabela: a contagem aparece, com o preço dito desconhecido."""
        name = self.search.text().strip()
        known = "/" in name.strip("/") or logic.vocabulary_for(name) is not None
        if not known or any(self._matches(model) for model in self.prices.models()):
            return ""
        return name

    def _matches(self, model: str) -> bool:
        found = self.prices.prices(model)
        return _plain(self.search.text().strip()) in _plain(
            f"{model} {found[0].label if found else ''}"
        )

    def _search_changed(self) -> None:
        extra = self._typed_model()
        if extra != self._extra:
            self._extra = extra
            self.refresh()
            if extra:
                self._schedule()
        self._filter()

    def _filter(self) -> None:
        shown = 0
        for index, line in enumerate(self.lines):
            visible = line.model == self._extra or self._matches(line.model)
            self.grid.setRowHidden(index, not visible)
            shown += visible
        self.grid.setAccessibleDescription(f"{shown} modelos na lista")
        if self.lines and not shown:
            self.price_note.show_message("Nenhum modelo encontrado com esse nome.", "warn")
        else:
            self._show_price_note()

    def refresh(self) -> None:
        """Refaz os custos e a tabela com as contagens que já existem."""
        selected = self.selected_model()
        today = date.today()
        cached, output = self.cached.value(), self.output.value()
        self.lines = [
            report.evaluate(
                self.prices, model, self.counts.get(model), cached=cached, output=output
            )
            for model in self._models()
        ]
        with QSignalBlocker(self.grid):
            self.grid.clearSelection()
            self.grid.setCurrentCell(-1, -1)
            self.grid.setRowCount(len(self.lines))
            for index, line in enumerate(self.lines):
                prices = line.shown_prices
                values = (
                    line.label,
                    report.tokens_text(line.count),
                    report.kind_text(line.count),
                    report.cost_text(line, peak=False),
                    report.cost_text(line, peak=True),
                    report.joined(report.source_text(p) for p in prices) or report.UNKNOWN,
                    report.joined(report.date_text(p, today) for p in prices) or report.EMPTY,
                )
                for column, value in enumerate(values):
                    self.grid.setItem(index, column, QTableWidgetItem(value))
                if line.model == selected:
                    self.grid.selectRow(index)
        self._filter()
        self._show_details()

    def _show_price_note(self) -> None:
        today = date.today()
        prices = [p for line in self.lines for p in line.shown_prices]
        dates = sorted({p.checked for p in prices})
        if not dates:
            return
        period = " a ".join(f"{day:%d/%m/%Y}" for day in dict.fromkeys((dates[0], dates[-1])))
        text = f"Custos em dólar (US$), sem conversão, com preços de {period}."
        if any(p.origin == "atualizado" for p in prices):
            text += " Os que vêm do models.dev não são da página oficial do provedor."
        old = any(report.is_old(p, today) for p in prices)
        if old:
            text += f" Há preço com mais de {report.OLD_DAYS} dias: {report.CHECK_SOURCE}."
        self.price_note.show_message(text, "warn" if old else "")

    def selected_line(self) -> report.Line | None:
        rows = self.grid.selectionModel().selectedRows()
        return self.lines[rows[0].row()] if rows and rows[0].row() < len(self.lines) else None

    def selected_model(self) -> str:
        line = self.selected_line()
        return line.model if line else ""

    def _show_details(self) -> None:
        line = self.selected_line()
        self.details.show_message(
            details_text(line, date.today())
            if line
            else "Selecione um modelo para ver as parcelas do custo, a fonte e as observações."
        )
        self._update_buttons()

    # -- ferramenta ---------------------------------------------------------
    def apply_params(self, params: dict[str, Any]) -> None:
        if isinstance(model := params.get("modelo"), str):
            self.search.setText(model[:_MAX_SEARCH])

    def on_show(self) -> None:
        for card in self.vocabularies.values():
            card.show_state()

    def shutdown(self) -> None:
        self._closed = True
        self.prices_card.reset()
        for card in self.vocabularies.values():
            card.shutdown()
        self._timer.stop()
        self._unsubscribe()
        for task in (self.task, self.read_task):
            if task is not None and not task.get_loop().is_closed():
                task.cancel()


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    context = StandaloneContext("tokens_custo", models_dir=logic.default_models_dir())
    raise SystemExit(run_page(TokensPage, context, title="Tokens e custo de IA"))
