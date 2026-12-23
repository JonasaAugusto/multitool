"""Tela do leitor de JWT. O token e a chave só existem nos campos: nada é gravado nem registrado."""

from __future__ import annotations

import logging
import time

from PySide6.QtCore import QTimer
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QPlainTextEdit,
    QTableWidget,
    QTableWidgetItem,
)

from featherbox_kit.qt.widgets import Card, StatusLabel, ToolPage, muted

from . import logic

log = logging.getLogger(__name__)

READ_DELAY = 300  # ms sem mudança no token
_NOTHING_READ = "Nenhum token lido. Assinatura não conferida."
_DECODED = f"Decodificado. A assinatura não foi verificada.\n{logic.UNVERIFIED}"
# "Dentro do prazo" fica sem cor de propósito: o verde é só da assinatura conferida.
_TIME_LEVELS = {logic.EXPIRED: "error", logic.NOT_YET: "warn", logic.UNREADABLE: "warn"}
_TIME_NOTES = {
    logic.UNREADABLE: "uma das datas não pôde ser lida; não conte com o prazo",
    logic.NO_LIMIT: "o token não diz quando expira",
}


def _editor(name: str, height: int) -> QPlainTextEdit:
    """Campo de texto puro, sem histórico de desfazer, que guardaria o que foi apagado."""
    field = QPlainTextEdit()
    field.setUndoRedoEnabled(False)
    field.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
    field.setAccessibleName(name)
    field.setMinimumHeight(height)
    return field


def _viewer(name: str, height: int) -> QPlainTextEdit:
    field = _editor(name, height)
    field.setReadOnly(True)
    return field


class JwtPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.decoded: logic.Decoded | None = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(READ_DELAY)
        self._timer.timeout.connect(self.read)
        self.body.addWidget(self._build_token())
        self.body.addWidget(self._build_content())
        self.body.addStretch(1)
        self._show_decoded(None)

    def _build_token(self) -> Card:
        card = Card("Token")
        self.token = _editor("Token", 110)
        self.token.setPlaceholderText("Cole aqui o JWT, com ou sem Bearer")
        self.token.textChanged.connect(self._token_changed)
        self.read_status = StatusLabel()
        card.body.addWidget(self.token)
        card.body.addWidget(self.read_status)
        card.body.addWidget(muted("Tudo é lido neste computador. Nada é enviado nem guardado."))
        return card

    def _build_content(self) -> Card:
        card = Card("Conteúdo")
        self.state = StatusLabel()
        self.time_state = StatusLabel()
        self.dates = QTableWidget(0, 4)
        self.dates.setHorizontalHeaderLabels(("Data", "UTC", "Neste computador", "Situação"))
        self.dates.verticalHeader().hide()
        self.dates.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self.dates.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setStretchLastSection(True)
        self.dates.setFixedHeight(170)
        self.warnings = StatusLabel()
        self.header = _viewer("Cabeçalho do token", 110)
        self.payload = _viewer("Conteúdo do token", 200)
        self.payload_title = muted("")
        for widget in (
            *(self.state, self.time_state, self.warnings, self.dates),
            *(muted("Cabeçalho, como está escrito no token"), self.header),
            *(self.payload_title, self.payload),
        ):
            card.body.addWidget(widget)
        return card

    # -- leitura ------------------------------------------------------------
    def _token_changed(self) -> None:
        self._timer.start()

    def read(self) -> None:
        """Mostra o que está escrito no token. Não confere nada."""
        self._timer.stop()
        token = self.token.toPlainText()
        decoded, problem = None, ""
        try:
            decoded = logic.decode(token) if token.strip() else None
        except logic.JwtError as error:
            problem = str(error)
        except Exception as error:  # a exceção pode citar o token: só o tipo vai para o log
            log.error("Falha inesperada ao ler o token: %s", type(error).__name__)
            problem = "Não foi possível ler este token."
        self.read_status.show_message(problem, "error")
        self._show_decoded(decoded)

    def _show_decoded(self, decoded: logic.Decoded | None) -> None:
        self.decoded = decoded
        self.header.setPlainText(decoded.header_text if decoded else "")
        self.payload.setPlainText(decoded.payload_text if decoded else "")
        is_json = decoded is None or decoded.payload_is_json
        self.payload_title.setText(
            "Conteúdo, como está escrito no token"
            if is_json
            else "Conteúdo, que não é JSON e aparece como texto"
        )
        # O aviso da assinatura já está no estado, sempre à vista.
        notes = [w for w in decoded.warnings if w != logic.UNVERIFIED] if decoded else []
        self.warnings.show_message("\n".join(f"• {note}" for note in notes), "warn")
        self._show_time(decoded)
        self._show_unverified()

    def _show_time(self, decoded: logic.Decoded | None) -> None:
        dates = decoded.dates if decoded else ()
        self.dates.setRowCount(len(dates))
        self.dates.setVisible(bool(dates))
        for index, date in enumerate(dates):
            values = (f"{date.label} ({date.name})", date.utc, date.local, date.relation)
            for column, value in enumerate(values):
                self.dates.setItem(index, column, QTableWidgetItem(value))
        if decoded is None:
            self.time_state.clear()
            return
        note = _TIME_NOTES.get(decoded.time_state, "segundo o próprio token")
        self.time_state.show_message(
            f"Prazo às {time.strftime('%H:%M:%S')}: {decoded.time_state} ({note}).",
            _TIME_LEVELS.get(decoded.time_state, ""),
        )

    def _show_unverified(self) -> None:
        self._show_state(_DECODED if self.decoded else _NOTHING_READ, "warn")

    def _show_state(self, text: str, level: str) -> None:
        self.state.show_message(text, level)


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    raise SystemExit(run_page(JwtPage, StandaloneContext("leitor_jwt"), title="Leitor de JWT"))
