"""Campo de senha com botão de mostrar e ocultar."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QHideEvent
from PySide6.QtWidgets import QLineEdit, QWidget

from . import icons, theme

_HINTS = (
    Qt.InputMethodHint.ImhHiddenText
    | Qt.InputMethodHint.ImhSensitiveData
    | Qt.InputMethodHint.ImhNoPredictiveText
    | Qt.InputMethodHint.ImhNoAutoUppercase
)


class PasswordField(QLineEdit):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._reveal = self.addAction(
            icons.icon("eye", theme.current().text), QLineEdit.ActionPosition.TrailingPosition
        )
        self._reveal.setCheckable(True)
        self._reveal.toggled.connect(self._show_text)
        self._show_text(False)

    def take(self) -> str:
        """Devolve o texto e limpa o campo."""
        text = self.text()
        self.wipe()
        return text

    def wipe(self) -> None:
        """Limpa sem deixar a senha no desfazer, ao contrário de ``clear()``."""
        self.setText("")

    def hideEvent(self, event: QHideEvent) -> None:
        # Se o programa termina com a tela aberta, o Qt destrói o botão antes de esconder o campo.
        if self._reveal in self.actions():
            self._reveal.setChecked(False)
        super().hideEvent(event)

    def _show_text(self, visible: bool) -> None:
        mode = QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password
        self.setEchoMode(mode)
        # Trocar o modo refaz as dicas; mesmo visível, o teclado não deve aprender a senha.
        self.setInputMethodHints(_HINTS)
        label = "Ocultar senha" if visible else "Mostrar senha"
        self._reveal.setText(label)
        self._reveal.setToolTip(label)
