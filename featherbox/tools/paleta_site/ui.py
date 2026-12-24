"""Tela do extrator de paleta e tokens de um site.

O texto vindo da página vai só para células de tabela e rótulos em texto puro; nunca para dicas
(tooltips) ou outros lugares que interpretem HTML.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QGridLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QWidget,
)

from featherbox_kit.net import NetError, parse_url
from featherbox_kit.qt.widgets import (
    Card,
    SaveButton,
    StatusLabel,
    ToolPage,
    button,
    muted,
    row,
)

from . import fetch, logic, roles

_SWATCH = 18
_log = logging.getLogger(__name__)


def swatch(color: str) -> QIcon:
    """Amostra da cor extraída (é conteúdo, não parte do tema)."""
    value = QColor(color[:7])
    if len(color) == 9:
        value.setAlpha(int(color[7:], 16))
    pixmap = QPixmap(_SWATCH, _SWATCH)
    pixmap.fill(value)
    painter = QPainter(pixmap)
    painter.setPen(QColor(128, 128, 128))  # sem contorno, o branco some no tema claro
    painter.drawRect(0, 0, _SWATCH - 1, _SWATCH - 1)
    painter.end()
    return QIcon(pixmap)


class RolesView(QWidget):
    """Uma linha por papel: amostra, código e motivo. Só texto puro: o motivo vem da página."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setColumnStretch(3, 1)
        self.rows: dict[str, tuple[QLabel, QLabel, QLabel]] = {}
        for line, name in enumerate(roles.ROLES):
            sample, code, reason = QLabel(), QLabel(), muted("")
            sample.setFixedWidth(_SWATCH)
            for label in (code, reason):
                label.setTextFormat(Qt.TextFormat.PlainText)
                label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            reason.setWordWrap(True)
            for column, widget in enumerate((sample, QLabel(name.capitalize()), code, reason)):
                grid.addWidget(widget, line, column)
            self.rows[name] = (sample, code, reason)

    def show_roles(self, found: tuple[roles.Role, ...]) -> None:
        self.setVisible(bool(found))
        for role in found:
            sample, code, reason = self.rows[role.name]
            sample.setPixmap(swatch(role.color).pixmap(_SWATCH) if role.color else QPixmap())
            code.setText(role.color or roles.NOT_FOUND)
            reason.setText(role.describe())


def _table(columns: tuple[str, ...]) -> QTableWidget:
    table = QTableWidget(0, len(columns))
    table.setHorizontalHeaderLabels(columns)
    table.verticalHeader().hide()
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    header = table.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    header.setSectionResizeMode(len(columns) - 1, QHeaderView.ResizeMode.Stretch)
    table.setMinimumHeight(300)
    return table


def _fill(table: QTableWidget, rows: list[tuple[str, ...]]) -> None:
    table.setRowCount(len(rows))
    for index, values in enumerate(rows):
        for column, value in enumerate(values):
            table.setItem(index, column, QTableWidgetItem(value))


class PaletaSitePage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.result: logic.Palette | None = None
        self._task: Any = None

        source = Card("Página")
        self.url = QLineEdit()
        self.url.setPlaceholderText("https://exemplo.com")
        self.url.returnPressed.connect(self.extract)
        self.extract_button = button("Extrair", "primary")
        self.extract_button.clicked.connect(self.extract)
        source.body.addLayout(row(self.url, self.extract_button, stretch=False))
        source.body.addWidget(
            muted(
                "Baixa o HTML da página e as folhas de estilo que ela referencia (podem estar em "
                "outros servidores). Nenhum JavaScript é executado, então estilos criados por "
                "script não aparecem. Endereços locais ou privados são recusados."
            )
        )
        self.status = StatusLabel()
        source.body.addWidget(self.status)
        self.body.addWidget(source)

        results = Card("Resultado")
        self.summary = muted("Nada analisado ainda.")
        results.body.addWidget(self.summary)
        self.roles = RolesView()
        results.body.addWidget(self.roles)
        self.tabs = QTabWidget()
        self.colors = _table(("Cor", "Usos", "Onde"))
        self.colors.cellDoubleClicked.connect(lambda *_: self.copy_color())
        self.fonts = _table(("Família", "Usos", "Origem"))
        self.variables = _table(("Variável", "Cor"))
        self.tabs.addTab(self.colors, "Cores")
        self.tabs.addTab(self.fonts, "Fontes")
        self.tabs.addTab(self.variables, "Variáveis de cor")
        results.body.addWidget(self.tabs)
        self.copy_button = button("Copiar cor selecionada")
        self.copy_button.clicked.connect(self.copy_color)
        self.format = QComboBox()
        self.format.addItem("JSON", "json")
        self.format.addItem("CSS (variáveis)", "css")
        self.export_button = button("Gerar arquivo")
        self.export_button.clicked.connect(self.export)
        self.save_button = SaveButton(ctx)
        self.save_button.saved.connect(
            lambda path: self.export_status.show_message(f"Salvo em {path}", "ok")
        )
        results.body.addLayout(row(self.copy_button))
        results.body.addLayout(row(self.format, self.export_button, self.save_button))
        self.export_status = StatusLabel()
        results.body.addWidget(self.export_status)
        self.body.addWidget(results, 1)
        self._show(None)

    def apply_params(self, params: dict[str, Any]) -> None:
        # Só preenche: a requisição depende do clique.
        if isinstance(params.get("url"), str):
            self.url.setText(params["url"])

    def shutdown(self) -> None:
        if self._task is not None:
            self._task.cancel()

    def extract(self) -> None:
        if not self.extract_button.isEnabled():
            return
        text = self.url.text()
        try:
            parse_url(text)
        except NetError as error:
            self.status.show_message(str(error), "error")
            return
        self._show(None)
        self.extract_button.setEnabled(False)
        self.status.show_message("Baixando e analisando…", "busy")
        self._task = self.ctx.run_async(self._extract(text), self._done, self._failed)

    async def _extract(self, text: str) -> logic.Palette:
        return await fetch.extract(text)

    def _done(self, result: logic.Palette) -> None:
        self._task = None
        self.extract_button.setEnabled(True)
        self._show(result)
        if not result.colors and not result.fonts:
            self.status.show_message(
                "Nenhuma cor ou fonte no HTML/CSS. A página pode montar o estilo por JavaScript.",
                "warn",
            )
        elif result.warnings:
            self.status.show_message("\n".join(result.warnings), "warn")
        else:
            self.status.show_message("Análise concluída.", "ok")

    def _failed(self, error: Exception) -> None:
        self._task = None
        self.extract_button.setEnabled(True)
        if isinstance(error, NetError):
            message = str(error)
        elif isinstance(error, asyncio.TimeoutError):
            message = "Tempo esgotado."
        else:
            # Sem a mensagem original: pode conter o endereço informado.
            _log.error("Falha na análise de uma página: %s", type(error).__name__)
            message = "Falha inesperada ao analisar a página."
        self.status.show_message(message, "error")

    def _show(self, result: logic.Palette | None) -> None:
        self.result = result
        self.save_button.set_artifact(None)
        self.export_status.clear()
        self.export_button.setEnabled(result is not None)
        self.copy_button.setEnabled(bool(result and result.colors))
        self.roles.show_roles(result.roles if result else ())
        colors = result.colors if result else []
        _fill(
            self.colors,
            [
                (c.value, str(c.count), ", ".join(f"{k} {v}" for k, v in c.contexts.items()))
                for c in colors
            ],
        )
        for index, color in enumerate(colors):
            self.colors.item(index, 0).setIcon(swatch(color.value))
        _fill(
            self.fonts,
            [
                (
                    f.name,
                    str(f.count),
                    ", ".join(
                        label
                        for label, present in (
                            ("@font-face", f.declared),
                            ("Google Fonts", f.google),
                            ("usada no CSS", f.count > 0),
                        )
                        if present
                    ),
                )
                for f in (result.fonts if result else [])
            ],
        )
        _fill(self.variables, list(result.variables) if result else [])
        for index, (_, color) in enumerate(result.variables if result else []):
            self.variables.item(index, 1).setIcon(swatch(color))
        if result is None:
            self.summary.setText("Nada analisado ainda.")
            return
        parts = [
            result.title or result.url,
            f"{len(result.colors)} cores, {len(result.fonts)} fontes, "
            f"{len(result.variables)} variáveis de cor, {result.stylesheets} folha(s) externa(s)",
        ]
        if result.theme_color:
            parts.append(f"theme-color {result.theme_color}")
        self.summary.setText(" · ".join(parts))

    def copy_color(self) -> None:
        table = self.variables if self.tabs.currentWidget() is self.variables else self.colors
        column = 1 if table is self.variables else 0
        item = table.item(table.currentRow(), column) if table.currentRow() >= 0 else None
        if item is None:
            self.export_status.show_message("Selecione uma cor na tabela.", "warn")
            return
        value = item.data(Qt.ItemDataRole.DisplayRole)
        QGuiApplication.clipboard().setText(value)
        self.export_status.show_message(f"{value} copiado.", "ok")

    def export(self) -> None:
        if self.result is None:
            return
        kind = self.format.currentData()
        data = logic.to_json(self.result) if kind == "json" else logic.to_css(self.result)
        name = f"paleta-{time.strftime('%Y%m%d-%H%M%S')}.{kind}"
        artifact = self.ctx.files.create(name, data)
        self.save_button.set_artifact(artifact)
        self.export_status.show_message("Arquivo gerado (ainda não salvo).")


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    context = StandaloneContext("paleta_site")
    raise SystemExit(run_page(PaletaSitePage, context, title="Paleta de um site"))
