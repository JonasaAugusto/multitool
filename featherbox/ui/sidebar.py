"""Sidebar que expande (ícone e nome) e recolhe (só ícone), agrupada por categoria."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QFrame, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

from featherbox import APP_NAME
from featherbox.core.context import ToolSignal
from featherbox.core.registry import ToolRegistry
from featherbox.ui import icons, theme
from featherbox_kit.qt.widgets import plain_tip

EXPANDED_WIDTH = 236
COLLAPSED_WIDTH = 62


class NavButton(QPushButton):
    def __init__(self, key: str, icon_name: str, label: str, folder: Path | None = None) -> None:
        super().__init__()
        self.key = key
        self.icon_name = icon_name
        self.label = label
        self.folder = folder
        self.expanded = True
        self.badge = 0
        self.dot: str | None = None
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setIconSize(QSize(20, 20))
        self.setAccessibleName(label)
        self.set_expanded(True)

    def set_expanded(self, expanded: bool) -> None:
        self.expanded = expanded
        if expanded:
            space = EXPANDED_WIDTH - 90
            text = self.fontMetrics().elidedText(self.label, Qt.TextElideMode.ElideRight, space)
            self.setText(f"  {text}")
            self.setToolTip(self.label if text != self.label else "")
        else:
            self.setText("")
            self.setToolTip(self.label)
        self.update()

    def refresh_icon(self) -> None:
        self.setIcon(icons.icon(self.icon_name, theme.current().text, self.folder))

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if not (self.badge or self.dot):
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        if self.badge:
            text = "99+" if self.badge > 99 else str(self.badge)
            width = 12 + 6 * len(text)
            x = self.width() - width - (8 if self.expanded else 2)
            y = (self.height() - 18) / 2 if self.expanded else 1
            area = QRectF(x, y, width, 18)
            painter.setBrush(QColor("#d1242f"))
            painter.drawRoundedRect(area, 9, 9)
            font = QFont(self.font())
            font.setPixelSize(11)
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(area, Qt.AlignmentFlag.AlignCenter, text)
        elif self.dot:
            x = self.width() - (20 if self.expanded else 14)
            y = (self.height() - 10) / 2 if self.expanded else 4
            painter.setBrush(QColor(self.dot))
            painter.drawEllipse(QRectF(x, y, 10, 10))


class Sidebar(QFrame):
    navigate = Signal(str)  # "home" | "trash" | "settings" | "tool:<id>"
    logout = Signal()

    def __init__(self, registry: ToolRegistry, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("sidebar")
        self.expanded = True
        self.buttons: dict[str, NavButton] = {}
        self._headers: list[QLabel] = []
        self._signals: dict[str, ToolSignal] = {}
        self._pulse_on = True

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 10, 8, 10)
        layout.setSpacing(2)

        self.toggle = QPushButton()
        self.toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle.setIconSize(QSize(20, 20))
        self.toggle.setToolTip("Expandir ou recolher")
        self.toggle.setAccessibleName("Expandir ou recolher a barra lateral")
        self.toggle.clicked.connect(lambda: self.set_expanded(not self.expanded))
        layout.addWidget(self.toggle)
        layout.addWidget(self._button("home", "home", "Início"))

        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        tools = QWidget()
        tools.setObjectName("sidebarList")
        tool_layout = QVBoxLayout(tools)
        tool_layout.setContentsMargins(0, 0, 0, 0)
        tool_layout.setSpacing(2)
        for category, manifests in registry.by_category():
            header = QLabel(category.upper())
            header.setContentsMargins(10, 12, 0, 4)
            self._headers.append(header)
            tool_layout.addWidget(header)
            for manifest in manifests:
                tool_layout.addWidget(
                    self._button(f"tool:{manifest.id}", manifest.icon, manifest.name, manifest.path)
                )
        tool_layout.addStretch(1)
        area.setWidget(tools)
        area.viewport().setAutoFillBackground(False)
        tools.setAutoFillBackground(False)
        layout.addWidget(area, 1)
        divider = QFrame()
        divider.setObjectName("sidebarDivider")
        divider.setFixedHeight(1)
        layout.addWidget(divider)

        layout.addWidget(self._button("settings", "settings", "Configurações"))
        self.logout_button = NavButton("logout", "logout", "Sair da sessão")
        self.logout_button.setCheckable(False)
        self.logout_button.clicked.connect(self.logout.emit)
        layout.addWidget(self.logout_button)
        # A Lixeira fica fixa no canto inferior.
        layout.addWidget(self._button("trash", "trash", "Lixeira"))

        self._pulse = QTimer(self)
        self._pulse.setInterval(800)
        self._pulse.timeout.connect(self._tick)
        self.refresh_icons()
        self.set_expanded(True)

    def _button(self, key: str, icon: str, label: str, folder: Path | None = None) -> NavButton:
        result = NavButton(key, icon, label, folder)
        result.clicked.connect(lambda: self.navigate.emit(key))
        self.buttons[key] = result
        return result

    def set_expanded(self, expanded: bool) -> None:
        self.expanded = expanded
        self.setFixedWidth(EXPANDED_WIDTH if expanded else COLLAPSED_WIDTH)
        for button in (*self.buttons.values(), self.logout_button):
            button.set_expanded(expanded)
        for header in self._headers:
            header.setMaximumHeight(16777215 if expanded else 10)
            header.setStyleSheet("" if expanded else "color: transparent;")
        self.toggle.setText(f"  {APP_NAME}" if expanded else "")

    def set_current(self, key: str) -> None:
        for name, button in self.buttons.items():
            button.setChecked(name == key)

    def set_trash_count(self, count: int) -> None:
        button = self.buttons["trash"]
        button.badge = count
        button.setAccessibleName(f"Lixeira, {count} pendente(s)")
        button.update()

    def set_signals(self, signals: dict[str, ToolSignal]) -> None:
        self._signals = dict(signals)
        for key, button in self.buttons.items():
            if key.startswith("tool:"):
                signal = self._signals.get(key[5:])
                button.dot = None if signal is None else self._color(signal.level)
                if signal is not None and not self.expanded:
                    button.setToolTip(plain_tip(f"{button.label}\n{signal.text}"))
                elif signal is not None:
                    button.setToolTip(plain_tip(signal.text))
                else:
                    button.set_expanded(self.expanded)
                button.update()
        if self._signals:
            self._pulse.start()
        else:
            self._pulse.stop()

    def _color(self, level: str) -> str:
        palette = theme.current()
        return {
            "ok": palette.ok,
            "warn": palette.warn,
            "error": palette.danger,
            "busy": palette.busy,
        }[level]

    def _tick(self) -> None:
        """Ponto pulsante: lembra que há algo rodando."""
        self._pulse_on = not self._pulse_on
        for key, button in self.buttons.items():
            signal = self._signals.get(key[5:]) if key.startswith("tool:") else None
            if signal is not None:
                color = QColor(self._color(signal.level))
                color.setAlpha(255 if self._pulse_on else 90)
                button.dot = color.name(QColor.NameFormat.HexArgb)
                button.update()

    def set_login_visible(self, visible: bool) -> None:
        self.logout_button.setVisible(visible)

    def refresh_icons(self) -> None:
        self.toggle.setIcon(icons.icon("menu", theme.current().text))
        for button in (*self.buttons.values(), self.logout_button):
            button.refresh_icon()
        self.set_signals(self._signals)
