"""Tela dos QR Codes de Wi-Fi, vCard e PIX."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QSpinBox,
    QTabWidget,
    QWidget,
)

from featherbox_kit.qt.widgets import (
    Card,
    FileDropArea,
    SaveButton,
    StatusLabel,
    ToolPage,
    button,
    muted,
    row,
)

from . import logic

PREVIEW_SIZE = 280
_TITLES = {"wifi": "Wi-Fi", "vcard": "Contato (vCard)", "pix": "PIX"}
_SECURITY = (("WPA", "WPA / WPA2 / WPA3"), ("WEP", "WEP"), ("nopass", "Aberta (sem senha)"))
_KEY_TYPES = (
    ("auto", "Detectar"),
    ("cpf", "CPF"),
    ("cnpj", "CNPJ"),
    ("telefone", "Telefone"),
    ("email", "E-mail"),
    ("aleatoria", "Chave aleatória"),
)
_LEVELS = (("l", "Baixa (7%)"), ("m", "Média (15%)"), ("q", "Alta (25%)"), ("h", "Máx. (30%)"))


def _combo(items) -> QComboBox:
    combo = QComboBox()
    for value, label in items:
        combo.addItem(label, value)
    return combo


class QrBatchPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.task: asyncio.Task | None = None
        self.fields: dict[str, dict[str, Any]] = {}

        content = Card("Um QR Code")
        self.tabs = QTabWidget()
        for kind in logic.KINDS:
            self.tabs.addTab(getattr(self, f"_build_{kind}")(), _TITLES[kind])
        content.body.addWidget(self.tabs)
        form = QFormLayout()
        self.format = _combo((f, f.upper()) for f in logic.FORMATS)
        self.level = _combo(_LEVELS)
        self.level.setCurrentIndex(1)
        self.scale = QSpinBox()
        self.scale.setRange(1, 50)
        self.scale.setValue(10)
        self.scale.setSuffix(" px por módulo")
        form.addRow("Formato", self.format)
        form.addRow("Correção de erro", self.level)
        form.addRow("Tamanho", self.scale)
        content.body.addLayout(form)
        self.generate_button = button("Gerar", "primary", "qrcode")
        self.generate_button.clicked.connect(self.generate)
        self.save = SaveButton(ctx)
        content.body.addLayout(row(self.generate_button, self.save))
        self.status = StatusLabel()
        self.save.saved.connect(lambda path: self.status.show_message(f"Salvo em {path}", "ok"))
        content.body.addWidget(self.status)
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.hide()
        content.body.addWidget(self.preview)
        self.code = QPlainTextEdit()
        self.code.setReadOnly(True)
        self.code.setFixedHeight(80)
        content.body.addWidget(self.code)
        self.copy = button("Copiar PIX copia e cola")
        self.copy.clicked.connect(self.copy_code)
        self.pix_note = muted(
            "PIX: antes de divulgar, leia o código no app do banco e confira recebedor e valor."
        )
        content.body.addLayout(row(self.copy))
        content.body.addWidget(self.pix_note)
        self.body.addWidget(content)

        lot = Card("Em lote (CSV)")
        self.columns = muted("")
        lot.body.addWidget(self.columns)
        self.model_button = button("Gerar CSV modelo", icon="file")
        self.model_button.clicked.connect(self.make_template)
        lot.body.addLayout(row(self.model_button))
        self.drop = FileDropArea("Arraste o CSV aqui ou clique para escolher", extensions=["csv"])
        self.drop.files_selected.connect(lambda paths: self.run_batch(Path(paths[0])))
        lot.body.addWidget(self.drop)
        self.batch_save = SaveButton(ctx)
        lot.body.addLayout(row(self.batch_save))
        self.batch_status = StatusLabel()
        self.batch_save.saved.connect(
            lambda path: self.batch_status.show_message(f"Salvo em {path}", "ok")
        )
        lot.body.addWidget(self.batch_status)
        lot.body.addWidget(
            muted(
                "O resultado é um ZIP com um código por linha e um relatorio.csv. O formato, a "
                "correção de erro e o tamanho são os escolhidos acima."
            )
        )
        self.body.addWidget(lot)
        self.body.addStretch(1)
        self.tabs.currentChanged.connect(self._kind_changed)
        self._kind_changed()

    # -- formulários ----------------------------------------------------------
    def _form(self, kind: str, entries: list[tuple[str, str, QWidget]]) -> QWidget:
        tab = QWidget()
        form = QFormLayout(tab)
        self.fields[kind] = {}
        for column, label, widget in entries:
            form.addRow(label, widget)
            self.fields[kind][column] = widget
        return tab

    @staticmethod
    def _line(placeholder: str = "", limit: int = 200) -> QLineEdit:
        field = QLineEdit()
        field.setPlaceholderText(placeholder)
        field.setMaxLength(limit)
        return field

    def _build_wifi(self) -> QWidget:
        password = self._line("8 a 63 caracteres", 64)
        password.setEchoMode(QLineEdit.EchoMode.Password)
        show = QCheckBox("Mostrar senha")
        show.toggled.connect(
            lambda on: password.setEchoMode(
                QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password
            )
        )
        return self._form(
            "wifi",
            [
                ("ssid", "Nome da rede (SSID)", self._line(limit=32)),
                ("senha", "Senha", password),
                ("mostrar", "", show),
                ("seguranca", "Segurança", _combo(_SECURITY)),
                ("oculta", "", QCheckBox("Rede oculta")),
            ],
        )

    def _build_vcard(self) -> QWidget:
        return self._form(
            "vcard",
            [
                ("nome", "Nome", self._line("Nome completo")),
                ("telefone", "Telefone", self._line("+55 11 90000-0000", 30)),
                ("email", "E-mail", self._line("nome@exemplo.com")),
                ("empresa", "Empresa", self._line()),
                ("cargo", "Cargo", self._line()),
                ("site", "Site", self._line("https://exemplo.com")),
                ("endereco", "Endereço", self._line()),
                ("nota", "Observação", self._line()),
            ],
        )

    def _build_pix(self) -> QWidget:
        return self._form(
            "pix",
            [
                ("tipo_chave", "Tipo da chave", _combo(_KEY_TYPES)),
                ("chave", "Chave PIX", self._line(limit=100)),
                ("nome", "Nome do recebedor", self._line("até 25 letras")),
                ("cidade", "Cidade", self._line("até 15 letras")),
                ("valor", "Valor (opcional)", self._line("25,90", 20)),
                ("txid", "Identificador (opcional)", self._line("letras e números", 25)),
                ("descricao", "Descrição (opcional)", self._line(limit=72)),
            ],
        )

    # -- estado ---------------------------------------------------------------
    def kind(self) -> str:
        return logic.KINDS[self.tabs.currentIndex()]

    def _kind_changed(self, *_: Any) -> None:
        kind = self.kind()
        columns, required = logic.COLUMNS[kind]
        self.columns.setText(
            f"Tipo: {_TITLES[kind]}. Colunas: {', '.join(columns)}. "
            f"Obrigatórias: {', '.join(required)}."
        )
        self._clear_result()
        self.batch_save.set_artifact(None)
        self.batch_status.clear()

    def _clear_result(self) -> None:
        self.save.set_artifact(None)
        self.status.clear()
        self.preview.hide()
        self.code.clear()
        self.code.hide()
        self.copy.hide()
        self.pix_note.setVisible(self.kind() == "pix")

    def apply_params(self, params: dict[str, Any]) -> None:
        if params.get("tipo") in logic.KINDS:
            self.tabs.setCurrentIndex(logic.KINDS.index(params["tipo"]))
        if isinstance(params.get("valor"), str):
            self.tabs.setCurrentIndex(logic.KINDS.index("pix"))
            self.fields["pix"]["valor"].setText(params["valor"])

    def values(self) -> dict[str, str]:
        result = {}
        for column, widget in self.fields[self.kind()].items():
            if isinstance(widget, QLineEdit):
                result[column] = widget.text()
            elif isinstance(widget, QComboBox):
                result[column] = widget.currentData()
            else:
                result[column] = "sim" if widget.isChecked() else "nao"
        return result

    # -- um código ------------------------------------------------------------
    def generate(self) -> None:
        kind, fmt = self.kind(), self.format.currentData()
        self._clear_result()
        try:
            payload = logic.build(kind, self.values())
            data = logic.render(
                payload, fmt, error=self.level.currentData(), scale=self.scale.value()
            )
        except logic.PayloadError as error:
            self.status.show_message(str(error), "error")
            return
        # O nome não inclui o conteúdo, que pode ser sensível.
        name = f"qr-{kind}-{time.strftime('%Y%m%d-%H%M%S')}.{fmt}"
        self.save.set_artifact(self.ctx.files.create(name, data))
        self._show_preview(data, fmt)
        if kind == "pix":
            self.code.setPlainText(payload)
            self.code.show()
            self.copy.show()
        self.status.show_message("QR Code gerado (ainda não salvo).", "ok")

    def _show_preview(self, data: bytes, fmt: str) -> None:
        if fmt == "png":
            pixmap = QPixmap()
            pixmap.loadFromData(data, "PNG")
            pixmap = pixmap.scaled(
                PREVIEW_SIZE,
                PREVIEW_SIZE,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.FastTransformation,
            )
        else:
            renderer = QSvgRenderer(QByteArray(data))
            size = renderer.defaultSize()
            if b"viewBox" not in data:  # o SVG do segno traz só largura e altura
                renderer.setViewBox(QRectF(0, 0, size.width(), size.height()))
            pixmap = QPixmap(PREVIEW_SIZE, PREVIEW_SIZE)
            pixmap.fill(QColor("white"))
            painter = QPainter(pixmap)
            renderer.render(painter, QRectF(0, 0, PREVIEW_SIZE, PREVIEW_SIZE))
            painter.end()
        self.preview.setPixmap(pixmap)
        self.preview.show()

    def copy_code(self) -> None:
        QApplication.clipboard().setText(self.code.toPlainText())
        self.status.show_message("PIX copia e cola copiado.", "ok")

    # -- lote -----------------------------------------------------------------
    def make_template(self) -> None:
        kind = self.kind()
        artifact = self.ctx.files.create(f"modelo-{kind}.csv", logic.template(kind))
        self.batch_save.set_artifact(artifact)
        self.batch_status.show_message("CSV modelo gerado (use Salvar).")

    def run_batch(self, path: Path) -> None:
        kind, fmt = self.kind(), self.format.currentData()
        level, scale = self.level.currentData(), self.scale.value()

        def work() -> logic.BatchResult:
            return logic.batch(kind, logic.read_csv(path, kind), fmt, error=level, scale=scale)

        def done(result: logic.BatchResult) -> None:
            self._batch_busy(False)
            details = "\n".join(result.errors[:10])
            if not result.count:
                self.batch_status.show_message(f"Nenhum código gerado.\n{details}", "error")
                return
            name = f"qr-{kind}-lote-{time.strftime('%Y%m%d-%H%M%S')}.zip"
            self.batch_save.set_artifact(self.ctx.files.create(name, result.data))
            summary = f"{result.count} código(s) gerado(s) (ainda não salvo)."
            if result.errors:
                self.batch_status.show_message(
                    f"{summary} {len(result.errors)} linha(s) com erro:\n{details}", "warn"
                )
            else:
                self.batch_status.show_message(summary, "ok")

        def failed(error: Exception) -> None:
            self._batch_busy(False)
            known = isinstance(error, logic.PayloadError)
            self.batch_status.show_message(str(error) if known else "Falha no lote.", "error")

        self.batch_save.set_artifact(None)
        self._batch_busy(True)
        self.batch_status.show_message("Gerando…", "busy")
        self.task = self.ctx.run_async(asyncio.to_thread(work), done, failed)

    def _batch_busy(self, busy: bool) -> None:
        self.drop.setEnabled(not busy)
        self.tabs.setEnabled(not busy)
        self.model_button.setEnabled(not busy)


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    raise SystemExit(
        run_page(QrBatchPage, StandaloneContext("qr_batch"), title="QR de Wi-Fi, vCard e PIX")
    )
