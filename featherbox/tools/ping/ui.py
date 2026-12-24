"""Tela do Ping / Uptime."""

from __future__ import annotations

import time
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QLineEdit,
    QTableWidget,
    QTableWidgetItem,
)

from featherbox_kit.files import FileError
from featherbox_kit.qt.widgets import (
    Card,
    StatusLabel,
    ToolPage,
    button,
    icons,
    muted,
    plain_tip,
    restyle,
    row,
    theme,
)

from . import logic
from .service import PingService

_COLUMNS = ("Endereço", "Situação", "Latência", "Disponibilidade", "Última verificação", "")


class PingPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.service = ctx.service()
        # No Featherbox o serviço é do app e segue ligado sem a tela. Fora dele, é desta tela.
        self._own_service = self.service is None
        if self._own_service:
            self.service = PingService(ctx)

        control = Card()
        self.state = StatusLabel()
        self.toggle = button("Ligar Ping", "primary", "play")
        self.toggle.clicked.connect(self._toggle)
        self.check_now = button("Verificar agora", icon="refresh")
        self.check_now.clicked.connect(self._check_now)
        control.body.addWidget(self.state)
        control.body.addLayout(row(self.toggle, self.check_now))
        self.info = muted("")
        control.body.addWidget(self.info)
        self.body.addWidget(control)

        targets = Card("Endereços")
        self.url = QLineEdit()
        self.url.setPlaceholderText("https://meu-servico.exemplo.com/saude")
        self.url.returnPressed.connect(self._add)
        add = button("Adicionar")
        add.clicked.connect(self._add)
        line = row(self.url, add, stretch=False)
        targets.body.addLayout(line)
        self.error = StatusLabel()
        targets.body.addWidget(self.error)
        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.setMinimumHeight(220)
        targets.body.addWidget(self.table)
        self.body.addWidget(targets, 1)

        self._unsubscribe = unsubscribe = self.service.changed.subscribe(self.refresh)
        self.destroyed.connect(lambda *_: unsubscribe())
        self.refresh()

    def shutdown(self) -> None:
        self._unsubscribe()
        if self._own_service:
            self.service.shutdown()

    def apply_params(self, params: dict[str, Any]) -> None:
        if isinstance(params.get("url"), str):
            self.url.setText(params["url"])

    def on_show(self) -> None:
        self.refresh()

    def _toggle(self) -> None:
        try:
            self.service.set_active(not self.service.is_active())
        except FileError as error:
            self.error.show_message(str(error), "error")

    def _check_now(self) -> None:
        try:
            targets = self.service.targets()
        except FileError as error:
            self.error.show_message(str(error), "error")
            return
        if not targets:
            self.error.show_message("Adicione um endereço primeiro.", "warn")
            return
        self.check_now.setEnabled(False)

        def done(_: Any = None) -> None:
            self.check_now.setEnabled(True)
            self.refresh()

        self.ctx.run_async(self.service.run_checks(), done, done)

    def _add(self) -> None:
        try:
            self.service.add_target(self.url.text())
        except (logic.UrlError, FileError) as error:
            self.error.show_message(str(error), "error")
            return
        self.url.clear()
        self.error.clear()

    def _remove(self, item_id: str) -> None:
        try:
            self.service.remove_target(item_id)
        except FileError as error:
            self.error.show_message(str(error), "error")

    def refresh(self) -> None:
        active = self.service.is_active()
        self.toggle.setText("Desligar Ping" if active else "Ligar Ping")
        self.toggle.setIcon(
            icons.icon(
                "stop" if active else "play",
                theme.current().text if active else theme.current().accent_text,
            )
        )
        self.toggle.setProperty("role", "" if active else "primary")
        restyle(self.toggle)
        if active:
            self.state.show_message("● Ping ligado", "ok")
            upcoming = self.service.next_run()
            when = f" Próxima: {upcoming:%H:%M:%S}." if upcoming else ""
            self.info.setText(f"A cada {self.service.interval_minutes} min.{when}")
        else:
            self.state.show_message("○ Ping desligado")
            where = "" if self._own_service else " (ajuste em Configurações)"
            self.info.setText(
                f"Intervalo: {self.service.interval_minutes} min{where}. "
                "Nenhuma requisição é feita enquanto estiver desligado."
            )
        try:
            targets = self.service.targets()
        except FileError as error:  # só com o arquivo de --dados; mantém a lista já mostrada
            self.error.show_message(str(error), "error")
            return
        self.table.setRowCount(len(targets))
        for index, (item_id, url) in enumerate(targets):
            history = self.service.history.get(url, logic.History())
            last = history.last
            values = (
                url,
                "—" if last is None else ("No ar · " if last.ok else "Falha · ") + last.detail,
                "—" if last is None or last.latency_ms is None else f"{last.latency_ms} ms",
                "—" if history.uptime is None else f"{history.uptime:.0f}% de {history.total}",
                "—" if last is None else time.strftime("%H:%M:%S", time.localtime(last.at)),
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(plain_tip(value))
                item.setFlags(Qt.ItemFlag.ItemIsEnabled)
                self.table.setItem(index, column, item)
            remove = button("Remover", "danger")
            remove.clicked.connect(lambda _=False, i=item_id: self._remove(i))
            self.table.setCellWidget(index, len(values), remove)


if __name__ == "__main__":
    import argparse

    from featherbox_kit.data import JsonData
    from featherbox_kit.qt.host import StandaloneContext, run_page

    parser = argparse.ArgumentParser(description="Abre a tela do ping em uma janela própria.")
    parser.add_argument(
        "--dados",
        metavar="ARQUIVO.json",
        help="guarda os endereços neste arquivo, que NÃO é cifrado; sem ele, somem ao fechar",
    )
    path = parser.parse_args().dados
    context = StandaloneContext("ping", data=JsonData(path) if path else None)
    raise SystemExit(run_page(PingPage, context, title="Ping / Uptime"))
