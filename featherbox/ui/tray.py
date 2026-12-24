"""Ícone da bandeja: estado dos serviços, liga/desliga e saída real."""

from __future__ import annotations

from collections.abc import Callable

from loguru import logger
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from featherbox import APP_NAME
from featherbox.core.context import AppServices
from featherbox.ui import theme
from featherbox.ui.branding import app_icon

_PRIORITY = ("error", "warn", "busy", "ok")


class Tray:
    def __init__(
        self, services: AppServices, show_window: Callable[[], None], quit_app: Callable[[], None]
    ) -> None:
        self.app = services
        self.icon = QSystemTrayIcon(app_icon())
        self.menu = QMenu()
        open_action = self.menu.addAction(f"Abrir {APP_NAME}")
        open_action.triggered.connect(lambda: show_window())
        self.menu.addSeparator()
        self.toggles: dict[str, QAction] = {}
        for manifest in services.registry.manifests.values():
            if manifest.tray_toggle:
                action = self.menu.addAction(manifest.tray_toggle)
                action.setCheckable(True)
                action.triggered.connect(
                    lambda checked, tool=manifest.id: self.toggle(tool, checked)
                )
                self.toggles[manifest.id] = action
        self.menu.addSeparator()
        self.update_action = self.menu.addAction("Verificar atualizações")
        self.update_action.setVisible(False)  # só o app instalado se atualiza
        quit_action = self.menu.addAction("Sair")
        quit_action.triggered.connect(lambda: quit_app())
        self.menu.aboutToShow.connect(self.refresh)
        self.icon.setContextMenu(self.menu)
        self.icon.activated.connect(
            lambda reason: (
                reason
                in (
                    QSystemTrayIcon.ActivationReason.Trigger,
                    QSystemTrayIcon.ActivationReason.DoubleClick,
                )
                and show_window()
            )
        )
        self._unsubscribe = [
            services.hub.signals_changed.subscribe(self.refresh),
            services.hub.notification.subscribe(self.notify),
        ]
        self.dot: str | None = None
        self.refresh()
        self.icon.show()

    def toggle(self, tool_id: str, checked: bool) -> None:
        try:
            self.app.service(tool_id).set_active(checked)
        except Exception:
            logger.exception("Não foi possível alternar o serviço {}", tool_id)
            self.notify(APP_NAME, "Não foi possível alternar. Abra a ferramenta para detalhes.")
        self.refresh()

    def refresh(self) -> None:
        for tool_id, action in self.toggles.items():
            service = self.app.loaded_service(tool_id)
            active = bool(service and service.is_active())
            label = self.app.registry.get(tool_id).tray_toggle
            action.setText(f"{label}: {'ligado' if active else 'desligado'}")
            action.setChecked(active)
        signals = list(self.app.hub.signals.values())
        palette = theme.current()
        colors = {"error": palette.danger, "warn": palette.warn, "busy": palette.busy}
        colors["ok"] = palette.ok
        worst = next((p for p in _PRIORITY if any(s.level == p for s in signals)), None)
        dot = colors.get(worst) if worst else None
        if dot != self.dot:
            self.dot = dot
            self.icon.setIcon(app_icon(dot))
        self.icon.setToolTip("\n".join([APP_NAME, *(s.text for s in signals)]))

    def set_update(self, clicked: Callable[[], None]) -> None:
        self.update_action.triggered.connect(lambda: clicked())
        self.update_action.setVisible(True)

    def show_update(self, text: str, enabled: bool) -> None:
        self.update_action.setText(text)
        self.update_action.setEnabled(enabled)

    def notify(self, title: str, message: str) -> None:
        if self.icon.isVisible():
            self.icon.showMessage(title, message, app_icon(), 8000)

    def close(self) -> None:
        for unsubscribe in self._unsubscribe:
            unsubscribe()
        self.icon.hide()
