"""Área de transferência para segredos: fora do histórico do Windows e com prazo para sumir.

Qualquer programa da sessão ainda pode ler o segredo enquanto ele estiver lá.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

from PySide6.QtCore import QMimeData, QObject, QTimer, Signal
from PySide6.QtGui import QGuiApplication

# learn.microsoft.com/windows/win32/dataxchg/clipboard-formats
_NO = bytes(4)  # DWORD zero
_PRIVATE_FORMATS = {
    "ExcludeClipboardContentFromMonitorProcessing": _NO,  # basta existir, com qualquer valor
    "CanIncludeInClipboardHistory": _NO,
    "CanUploadToCloudClipboard": _NO,
}
_RETRY_MS = 1000
_RETRIES = 5


class SecretClipboard(QObject):
    """Copia um segredo e o apaga no fim do prazo, se ele ainda estiver lá.

    O prazo só corre enquanto este objeto existir: chame ``clear_now()`` no ``shutdown()`` da tela.
    ``clipboard`` troca a área de transferência do sistema nos testes.
    """

    cleared = Signal()

    def __init__(self, seconds: int = 20, parent: QObject | None = None, clipboard=None) -> None:
        super().__init__(parent)
        self._clipboard = clipboard if clipboard is not None else QGuiApplication.clipboard()
        self._milliseconds = seconds * 1000
        self._salt = b""
        self._digest = b""  # vazio: nada nosso para apagar
        self._retries = 0
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._expire)

    def copy(self, secret: str) -> None:
        """Copia e reinicia o prazo. Texto vazio não muda nada."""
        if not secret:
            return
        data = QMimeData()
        data.setText(secret)
        for name, value in _PRIVATE_FORMATS.items():
            data.setData(f'application/x-qt-windows-mime;value="{name}"', value)
        self._salt = secrets.token_bytes(16)
        self._digest = self._summary(secret)
        self._retries = _RETRIES
        self._clipboard.setMimeData(data)
        self._timer.start(self._milliseconds)

    def clear_now(self) -> bool:
        """Apaga já, só se ainda for o que foi copiado. Devolve se apagou."""
        if not self._is_ours():
            return False
        self._clipboard.clear()
        if self._is_ours():  # outro programa estava usando a área de transferência
            return False
        self._forget()
        self.cleared.emit()
        return True

    def _expire(self) -> None:
        if self.clear_now():
            return
        # Ocupada por outro programa, ela parece vazia ou não aceita a limpeza: tenta de novo.
        if self._retries and (self._is_ours() or self._looks_empty()):
            self._retries -= 1
            self._timer.start(_RETRY_MS)
        else:
            self._forget()

    def _forget(self) -> None:
        self._timer.stop()
        self._salt = self._digest = b""

    def _is_ours(self) -> bool:
        return bool(self._digest) and hmac.compare_digest(
            self._digest, self._summary(self._clipboard.text())
        )

    def _looks_empty(self) -> bool:
        data = self._clipboard.mimeData()
        return data is None or not data.formats()

    def _summary(self, text: str) -> bytes:
        # O Windows devolve as quebras de linha em outro formato.
        text = text.replace("\r\n", "\n")
        return hashlib.sha256(self._salt + text.encode("utf-8", "surrogatepass")).digest()
