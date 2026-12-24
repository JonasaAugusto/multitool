"""Preços na tela: a caixa de edição e a atualização pelo models.dev, sempre com prévia."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from datetime import date
from decimal import Decimal

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QLineEdit,
    QPlainTextEdit,
    QVBoxLayout,
)

from featherbox_kit.qt.widgets import Card, StatusLabel, button, muted, row

from . import prices, report
from .logic import TokenError
from .prices import Price, PriceTable

_NUMBER = re.compile(r"\d{1,5}(?:[.,]\d{1,20})?", re.ASCII)
_log = logging.getLogger(__name__)


def read_rate(text: str, name: str, *, optional: bool = False) -> Decimal | None:
    """Dólares digitados com vírgula ou ponto decimal. Campo vazio é desconhecido, nunca zero."""
    text = text.strip()
    if not text and optional:
        return None
    if not _NUMBER.fullmatch(text):
        raise TokenError(f"Informe o preço de {name} em dólar, como 0,15.")
    return Decimal(text.replace(",", "."))


class PriceDialog(QDialog):
    """Edita uma faixa de um modelo. Aceita, deixa em ``table`` a tabela nova; nada é gravado."""

    def __init__(self, table: PriceTable, model: str = "", parent=None) -> None:
        super().__init__(parent)
        self.table = table
        self.setWindowTitle("Editar preço" if model else "Acrescentar modelo")
        self.setMinimumWidth(420)
        layout = QVBoxLayout(self)
        layout.addWidget(
            muted(
                "Em dólar, por 1 milhão de tokens. Deixe o cache vazio se não souber o preço. "
                "O preço passa a aparecer como informado por você, com a data de hoje."
            )
        )
        form = QFormLayout()
        self.model = QLineEdit(model)
        self.model.setPlaceholderText("provedor/modelo")
        self.model.setReadOnly(bool(table.prices(model)))
        form.addRow("Modelo", self.model)
        self.band = QComboBox()
        found = table.prices(model)
        self._bands = [(price.band, price.above, price) for price in found]
        if not found:
            self._bands.append(("padrao", 0, None))
        elif {price.band for price in found} == {"fora_do_pico"}:
            self._bands.append(("pico", 0, None))
        for band, _, price in self._bands:
            self.band.addItem(report.band_text(price) if price else prices.BANDS[band])
        form.addRow("Faixa", self.band)
        self.fields = {}
        for field, name in report.RATES.items():
            self.fields[field] = QLineEdit()
            self.fields[field].setAccessibleName(f"Preço de {name}")
            form.addRow(name.capitalize(), self.fields[field])
        layout.addLayout(form)
        self.status = StatusLabel()
        layout.addWidget(self.status)
        self.save_button = button("Salvar esta faixa", "primary")
        self.save_button.setDefault(True)
        self.save_button.clicked.connect(self.accept)
        cancel = button("Cancelar")
        cancel.clicked.connect(self.reject)
        layout.addLayout(row(self.save_button, cancel))
        self.band.currentIndexChanged.connect(self._fill)
        self._fill()

    def _fill(self) -> None:
        price = self._bands[self.band.currentIndex()][2]
        for field, box in self.fields.items():
            value = getattr(price, field) if price else None
            box.setText("" if value is None else f"{value.normalize():f}".replace(".", ","))
        self.status.clear()

    def accept(self) -> None:
        try:
            self.table = self._edited()
        except TokenError as error:
            self.status.show_message(str(error), "error")
            return
        super().accept()

    def _edited(self) -> PriceTable:
        model = self.model.text().strip()
        if not self.model.isReadOnly() and self.table.resolve(model):
            raise TokenError("Esse modelo já está na tabela. Selecione-o nela para editar.")
        band, above, old = self._bands[self.band.currentIndex()]
        values = {
            field: read_rate(box.text(), report.RATES[field], optional=field.startswith("cache"))
            for field, box in self.fields.items()
        }
        siblings = self.table.prices(model)
        note = (old or siblings[0]).note if siblings else ""
        for sentence in (prices.UPDATE_NOTE, prices.PEAK_NOTE):  # deixariam de ser verdade
            note = note.replace(sentence, "").strip()
        price = Price(
            model=model,
            label=siblings[0].label if siblings else model.partition("/")[2] or model,
            band=band,
            above=above,
            source="informado por você",
            checked=date.today(),
            origin="editado",
            note=note,
            **values,
        )
        return self.table.edited(price)


class PricesCard(Card):
    """Atualização por clique: baixa, mostra o que mudaria e só aplica com outro clique."""

    accepted = Signal(object)  # PriceTable confirmada pelo usuário
    busy_changed = Signal()

    def __init__(self, ctx, current: Callable[[], PriceTable], parent=None) -> None:
        super().__init__("Preços", parent)
        self.ctx = ctx
        self.task: asyncio.Task | None = None
        self.proposal: prices.Update | None = None
        self._current = current
        self.body.addWidget(
            muted(
                "Os preços que acompanham a ferramenta foram lidos nas páginas oficiais, com a "
                "data ao lado de cada um."
            )
        )
        self.warning = StatusLabel()
        self.warning.show_message(
            f"“Atualizar preços” baixa cerca de 7 MB de {prices.UPDATE_URL}, que não é a página "
            "oficial dos provedores. Nada do seu texto é enviado, e nada muda antes de você ver a "
            "lista e aplicar.",
            "warn",
        )
        self.body.addWidget(self.warning)
        self.update_button = button("Atualizar preços", icon="refresh")
        self.update_button.clicked.connect(self._clicked)
        self.add_button = button("Acrescentar modelo…")
        self.body.addLayout(row(self.update_button, self.add_button))
        self.status = StatusLabel()
        self.body.addWidget(self.status)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setAccessibleName("Mudanças de preço propostas")
        self.preview.setTabChangesFocus(True)
        self.preview.setFixedHeight(240)
        self.body.addWidget(self.preview)
        self.apply_button = button("Aplicar mudanças", "primary")
        self.apply_button.clicked.connect(self.apply)
        self.discard_button = button("Descartar")
        self.discard_button.clicked.connect(self.discard)
        self.body.addLayout(row(self.apply_button, self.discard_button))
        self._show_state()

    @property
    def busy(self) -> bool:
        """Editar durante a atualização se perderia ao aplicar a proposta."""
        return self.task is not None or self.proposal is not None

    def _show_state(self) -> None:
        waiting = self.proposal is not None
        for widget in (self.preview, self.apply_button, self.discard_button):
            widget.setVisible(waiting)
        self.update_button.setText("Cancelar" if self.task else "Atualizar preços")
        self.update_button.setEnabled(not waiting)
        self.add_button.setEnabled(not self.busy)
        self.busy_changed.emit()

    def _clicked(self) -> None:
        if self.task is None:
            self.fetch()
        else:
            self.reset("Atualização cancelada. Nada foi alterado.")

    def fetch(self) -> None:
        self.status.show_message("Baixando a lista do models.dev…", "busy")

        def finish(show: Callable) -> Callable:
            def callback(outcome: object) -> None:
                if self.task is task:
                    self.task = None
                    show(outcome)
                    self._show_state()

            return callback

        self.task = task = self.ctx.run_async(
            prices.fetch_updates(self._current()), finish(self._propose), finish(self._failed)
        )
        self._show_state()

    def _propose(self, update: prices.Update) -> None:
        if not update.changes:
            self.status.show_message("Nenhum preço mudou. A tabela continua como estava.", "ok")
            return
        self.proposal = update
        self.preview.setPlainText("\n".join(update.changes))
        count = len(update.changes)
        self.status.show_message(
            f"{count} {'mudança' if count == 1 else 'mudanças'}, em dólar por 1 milhão de tokens. "
            "Ao aplicar, todo modelo que está no models.dev passa a ter essa fonte, não oficial, e "
            "a data de hoje, mesmo se o valor for igual. O que você editou fica.",
            "warn",
        )

    def _failed(self, error: Exception) -> None:
        if isinstance(error, TokenError):
            text = str(error)
        else:
            _log.error("Falha inesperada na atualização: %s", type(error).__name__)
            text = f"Falha inesperada ({type(error).__name__})."
        self.status.show_message(f"{text} A tabela continua como estava.", "error")

    def apply(self) -> None:
        if self.proposal is not None:
            table = self.proposal.table
            self.reset("")
            self.accepted.emit(table)

    def discard(self) -> None:
        self.reset("Nada foi alterado.")

    def reset(self, text: str = "") -> None:
        """Abandona o download e a proposta."""
        task, self.task = self.task, None
        self.proposal = None
        self.preview.clear()
        self.status.show_message(text)
        if task is not None and not task.get_loop().is_closed():
            task.cancel()
        self._show_state()
