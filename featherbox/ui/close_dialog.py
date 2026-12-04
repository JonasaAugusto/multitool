"""Modal exibido ao clicar no X."""

from __future__ import annotations

from PySide6.QtWidgets import QDialog, QVBoxLayout, QWidget

from featherbox.ui.api import StatusLabel, button, muted, row, subtitle

HIDE = "hide"
QUIT = "quit"


class CloseDialog(QDialog):
    def __init__(
        self, active: list[str], tray_available: bool = True, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.choice: str | None = None
        self.setWindowTitle("Fechar o Featherbox")
        self.setModal(True)
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(10)
        layout.addWidget(subtitle("O que você quer fazer?"))
        layout.addWidget(
            muted(
                "Ocultar mantém o app na bandeja do sistema, com os serviços ligados. "
                "Sair encerra o processo."
            )
        )
        if active:
            warning = StatusLabel()
            warning.show_message("Em execução: " + "; ".join(active), "warn")
            layout.addWidget(warning)
        self.hide_button = button("Fechar app e ocultar", "primary")
        self.hide_button.clicked.connect(lambda: self._choose(HIDE))
        self.hide_button.setVisible(tray_available)
        self.quit_button = button("Sair do Featherbox", "danger")
        self.quit_button.clicked.connect(lambda: self._choose(QUIT))
        cancel = button("Cancelar")
        cancel.clicked.connect(self.reject)
        for item in (self.hide_button, self.quit_button, cancel):
            item.setAutoDefault(False)
        default = self.hide_button if tray_available else cancel
        default.setAutoDefault(True)
        default.setDefault(True)
        layout.addLayout(row(self.hide_button, self.quit_button, cancel))

    def _choose(self, choice: str) -> None:
        self.choice = choice
        self.accept()

    def ask(self) -> str | None:
        self.exec()
        return self.choice
