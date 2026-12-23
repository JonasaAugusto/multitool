"""Tela do leitor de JWT. O token e a chave só existem nos campos: nada é gravado nem registrado."""

from __future__ import annotations

import logging
import time

from PySide6.QtCore import QTimer
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QHeaderView,
    QLineEdit,
    QPlainTextEdit,
    QTableWidget,
    QTableWidgetItem,
)

from featherbox_kit.qt.widgets import Card, StatusLabel, ToolPage, button, muted, row

from . import logic
from .keys import MAX_KEY

log = logging.getLogger(__name__)

READ_DELAY = 300  # ms sem mudança no token
_NOTHING_READ = "Nenhum token lido. Assinatura não conferida."
_FAILED = "Não foi possível verificar"
_DECODED = f"Decodificado. A assinatura não foi verificada.\n{logic.UNVERIFIED}"
_LEVELS = {logic.Status.VALID: "ok", logic.Status.INVALID: "error"}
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
    field.setFixedHeight(height)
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
        self.body.addWidget(self._build_verification())
        self.body.addStretch(1)
        self._algorithm_changed()
        self._show_decoded(None)

    def _build_token(self) -> Card:
        card = Card("Token")
        self.token = _editor("Token", 110)
        self.token.setPlaceholderText("Cole aqui o JWT, com ou sem Bearer")
        self.token.textChanged.connect(self._token_changed)
        self.read_status = StatusLabel()
        self.clear_button = button("Limpar tudo")
        self.clear_button.clicked.connect(self.clear)
        card.body.addWidget(self.token)
        card.body.addLayout(row(self.clear_button))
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

    def _build_verification(self) -> Card:
        card = Card("Verificar assinatura")
        self.algorithm = QComboBox()
        self.algorithm.setAccessibleName("Algoritmo")
        self.algorithm.addItem("Escolha o algoritmo", "")
        for name in logic.ALGORITHMS:
            self.algorithm.addItem(name, name)
        self.algorithm.currentIndexChanged.connect(self._algorithm_changed)
        self.declared = muted("")
        self.secret = QLineEdit()
        self.secret.setEchoMode(QLineEdit.EchoMode.Password)
        self.secret.setMaxLength(MAX_KEY + 1)  # o padrão do Qt cortaria a chave sem avisar
        self.secret.setAccessibleName("Segredo HMAC")
        self.secret.setPlaceholderText("Segredo HMAC")
        self.secret.textChanged.connect(self._show_unverified)
        self.secret.returnPressed.connect(self.verify)
        self.is_base64 = QCheckBox("O segredo está em base64")
        self.is_base64.toggled.connect(self._show_unverified)
        self.public_key = _editor("Chave pública", 130)
        self.public_key.setPlaceholderText("Chave pública ou certificado em PEM, JWK ou JWKS")
        self.public_key.textChanged.connect(self._show_unverified)
        self.check = button("Verificar assinatura", "primary")
        self.check.clicked.connect(self.verify)
        self.result = StatusLabel()
        for widget in (self.declared, self.secret, self.is_base64, self.public_key):
            card.body.addWidget(widget)
        card.body.insertLayout(1, row(self.algorithm))
        card.body.addLayout(row(self.check))
        card.body.addWidget(self.result)
        return card

    # -- leitura ------------------------------------------------------------
    def _token_changed(self) -> None:
        self._show_unverified()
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
        self._show_declared(decoded)
        self._show_unverified()

    def _show_time(self, decoded: logic.Decoded | None) -> None:
        dates = decoded.dates if decoded else ()
        self.dates.setRowCount(len(dates))
        self.dates.setVisible(bool(dates))
        for index, date in enumerate(dates):
            values = (f"{date.label} ({date.name})", date.utc, date.local, date.relation)
            for column, value in enumerate(values):
                self.dates.setItem(index, column, QTableWidgetItem(value))
        rows = (
            self.dates.verticalHeader().length() + self.dates.horizontalHeader().sizeHint().height()
        )
        self.dates.setFixedHeight(rows + 2 * self.dates.frameWidth() + 4)
        if decoded is None:
            self.time_state.clear()
            return
        note = _TIME_NOTES.get(decoded.time_state, "segundo o próprio token")
        self.time_state.show_message(
            f"Prazo às {time.strftime('%H:%M:%S')}: {decoded.time_state} ({note}).",
            _TIME_LEVELS.get(decoded.time_state, ""),
        )

    def _show_declared(self, decoded: logic.Decoded | None) -> None:
        if decoded is None:
            self.declared.setText("Use o algoritmo que o emissor informou.")
            return
        name = decoded.declared_algorithm
        if not name:
            text = "O token não declara um algoritmo."
        elif name in logic.ALGORITHMS:
            text = f"O token declara {name}."
        else:  # o nome é livre e poderia trazer uma frase que se passasse por aviso da tela
            text = "O token declara um algoritmo que este leitor não confere."
        self.declared.setText(f"{text} Use o que o emissor informou, não o do token.")

    # -- assinatura ---------------------------------------------------------
    def _algorithm_changed(self) -> None:
        algorithm = self.algorithm.currentData()
        hmac = algorithm.startswith("HS")
        public = bool(algorithm) and not hmac
        if not hmac:
            self.secret.setText("")  # clear() deixaria o segredo no histórico de desfazer
            self.is_base64.setChecked(False)
        if not public:
            self.public_key.clear()
        self.secret.setVisible(hmac)
        self.is_base64.setVisible(hmac)
        self.public_key.setVisible(public)
        self._show_unverified()

    def verify(self) -> None:
        """Confere a assinatura com o algoritmo e a chave escolhidos na tela."""
        self.read()  # o que está na tela passa a ser o token conferido, com o prazo de agora
        if self.decoded is None:
            self._show_failure(self.read_status.text() or "Cole um token.")
            return
        algorithm = self.algorithm.currentData()
        if not algorithm:
            self._show_failure("Escolha o algoritmo que o emissor informou.")
            return
        if algorithm.startswith("HS"):
            # A quebra de linha final vem da cópia, como na linha de comando.
            key = self.secret.text().removesuffix("\n").removesuffix("\r")
        else:
            key = self.public_key.toPlainText()
        try:
            result = logic.verify(
                self.token.toPlainText(),
                algorithm,
                key,
                secret_is_base64=self.is_base64.isChecked(),
            )
        except logic.JwtError as error:
            self._show_failure(str(error))
            return
        except Exception as error:  # a exceção pode citar o token ou a chave
            log.error("Falha inesperada ao verificar o token: %s", type(error).__name__)
            self._show_failure("Ocorreu um erro inesperado.")
            return
        lines = [result.message, *(f"• {warning}" for warning in result.warnings)]
        if result.status is logic.Status.NOT_VERIFIED:
            lines.insert(0, f"{_FAILED}.")
        self._show_state("\n".join(lines), _LEVELS.get(result.status, "warn"))

    # -- limpeza ------------------------------------------------------------
    def clear(self) -> None:
        """Tira da tela o token, a chave e tudo o que foi lido deles."""
        self.token.clear()
        self.algorithm.setCurrentIndex(0)
        self._algorithm_changed()  # esvazia os campos de chave
        self.read()

    def shutdown(self) -> None:
        self.clear()

    # -- estado -------------------------------------------------------------
    def _show_failure(self, reason: str) -> None:
        self._show_state(f"{_FAILED}.\nAssinatura não conferida. {reason}", "warn")

    def _show_unverified(self) -> None:
        self._show_state(_DECODED if self.decoded else _NOTHING_READ, "warn")

    def _show_state(self, text: str, level: str) -> None:
        # Nos dois cartões: junto do conteúdo e junto do botão, para um não desmentir o outro.
        self.state.show_message(text, level)
        self.result.show_message(text, level)


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    raise SystemExit(run_page(JwtPage, StandaloneContext("leitor_jwt"), title="Leitor de JWT"))
