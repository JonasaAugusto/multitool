"""Tela do resumidor de PDF ou link."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QLineEdit, QPlainTextEdit

from featherbox_kit.ai import AIError, require_key
from featherbox_kit.files import FileError
from featherbox_kit.net import NetError, parse_url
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

NOTICE = (
    "Ao clicar em Resumir, o texto extraído do PDF ou da página sai deste computador e vai para "
    "a API da DeepSeek. Com um link, este computador também acessa o site informado. Não use "
    "documentos sigilosos."
)
REVIEW_HINT = (
    "A IA pode errar: confira prazos e valores no original. Se não salvar, o arquivo fica na "
    "Lixeira até expirar."
)
NO_KEY = "Informe sua chave da DeepSeek em Configurações (ou DEEPSEEK_API_KEY no .env)."


class PdfSummaryPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.path: Path | None = None
        self.task = None

        source = Card("Origem")
        self.drop = FileDropArea("Arraste um PDF aqui ou clique para escolher", extensions=["pdf"])
        self.drop.files_selected.connect(lambda paths: self.set_file(paths[0]))
        source.body.addWidget(self.drop)
        self.file_label = muted("Nenhum arquivo escolhido.")
        self.clear_button = button("Remover arquivo")
        self.clear_button.clicked.connect(lambda: self.set_file(None))
        self.clear_button.setEnabled(False)
        source.body.addWidget(self.file_label)
        source.body.addLayout(row(self.clear_button))
        self.url = QLineEdit()
        self.url.setPlaceholderText("ou cole um link público: https://exemplo.com/artigo")
        self.url.textEdited.connect(self._url_edited)
        source.body.addWidget(self.url)
        self.focus_text = QLineEdit()
        self.focus_text.setPlaceholderText("Foco do resumo (opcional): prazos, requisitos, riscos…")
        self.focus_text.setMaxLength(logic.MAX_FOCUS_CHARS)
        source.body.addWidget(self.focus_text)
        source.body.addWidget(muted(NOTICE))
        self.run_button = button("Resumir", "primary", "sparkles")
        self.run_button.clicked.connect(self.summarize)
        self.cancel_button = button("Cancelar", icon="stop")
        self.cancel_button.clicked.connect(self.cancel)
        self.cancel_button.setEnabled(False)
        source.body.addLayout(row(self.run_button, self.cancel_button))
        self.status = StatusLabel()
        source.body.addWidget(self.status)
        self.body.addWidget(source)

        result = Card("Resumo")
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setPlaceholderText("O resumo aparece aqui.")
        self.output.setMinimumHeight(320)
        result.body.addWidget(self.output)
        self.copy_button = button("Copiar")
        self.copy_button.setEnabled(False)
        self.copy_button.clicked.connect(
            lambda: QGuiApplication.clipboard().setText(self.output.toPlainText())
        )
        self.save_button = SaveButton(ctx)
        self.save_button.saved.connect(
            lambda path: self.status.show_message(f"Salvo em {path}", "ok")
        )
        result.body.addLayout(row(self.copy_button, self.save_button))
        result.body.addWidget(muted(REVIEW_HINT))
        self.body.addWidget(result)
        self.body.addStretch(1)

    def apply_params(self, params: dict[str, Any]) -> None:
        """Só preenche os campos: nada é baixado nem enviado sem clique."""
        if isinstance(params.get("url"), str):
            self.set_file(None)
            self.url.setText(params["url"])
        if isinstance(params.get("foco"), str):
            self.focus_text.setText(params["foco"])

    def set_file(self, path: Path | None) -> None:
        self.path = Path(path) if path else None
        if self.path:
            self.url.clear()
        self.file_label.setText(self.path.name if self.path else "Nenhum arquivo escolhido.")
        self.clear_button.setEnabled(self.path is not None)

    def _url_edited(self, text: str) -> None:
        if text.strip():
            self.set_file(None)

    def summarize(self) -> None:
        if self.task is not None and not self.task.done():
            return
        url = self.url.text().strip()
        try:
            if self.path is None:
                if not url:
                    raise logic.SummaryError("Escolha um PDF ou cole um link.")
                parse_url(url)
            client = self.ctx.ai
            require_key(client, NO_KEY)
        except (logic.SummaryError, NetError, AIError) as error:
            self.status.show_message(str(error), "error")
            return
        self._clear_result()
        self._set_busy(True)
        self.status.show_message("Lendo o conteúdo e resumindo com a DeepSeek…", "busy")
        self.task = self.ctx.run_async(
            logic.run(
                client,
                self.ctx.ai_model,
                path=self.path,
                url=url,
                focus=self.focus_text.text(),
            ),
            self._done,
            self._failed,
        )

    def _done(self, text: str) -> None:
        self._set_busy(False)
        self.output.setPlainText(text)
        self.copy_button.setEnabled(True)
        # O nome não inclui o título, que pode ser sensível.
        name = f"resumo-{time.strftime('%Y%m%d-%H%M%S')}.md"
        try:
            artifact = self.ctx.files.create(name, text.encode("utf-8", "replace"))
        except (FileError, OSError):
            self.status.show_message("Resumo pronto, mas o arquivo não pôde ser criado.", "warn")
            return
        self.save_button.set_artifact(artifact)
        self.status.show_message("Resumo pronto (ainda não salvo).", "ok")

    def _failed(self, error: Exception) -> None:
        self._set_busy(False)
        if isinstance(error, logic.SummaryError | NetError | AIError):
            message = str(error)
        else:
            message = f"Erro inesperado ({type(error).__name__})."
        self.status.show_message(message, "error")

    def _clear_result(self) -> None:
        self.output.clear()
        self.copy_button.setEnabled(False)
        self.save_button.set_artifact(None)

    def _set_busy(self, busy: bool) -> None:
        self.run_button.setEnabled(not busy)
        self.cancel_button.setEnabled(busy)

    def cancel(self) -> None:
        self.shutdown()
        self._set_busy(False)
        self.status.show_message("Cancelado.")

    def shutdown(self) -> None:
        if self.task is not None and not self.task.done():
            self.task.cancel()


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    from .cli import deepseek_client

    context = StandaloneContext("pdf_summary", ai=deepseek_client())
    raise SystemExit(run_page(PdfSummaryPage, context, title="Resumidor de PDF ou link"))
