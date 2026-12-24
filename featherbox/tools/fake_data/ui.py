"""Tela do gerador de dados fake."""

from __future__ import annotations

import time
from typing import Any

from PySide6.QtWidgets import QComboBox, QPlainTextEdit

from featherbox_kit.ai import AIError, require_key
from featherbox_kit.qt.widgets import Card, SaveButton, StatusLabel, ToolPage, button, muted, row

from . import logic

NOTICE = (
    "Ao clicar em Enviar, sua mensagem sai deste computador e vai para a API da DeepSeek. Nos "
    "ajustes vão também o primeiro pedido e os nomes e tipos dos campos; os registros são gerados "
    "aqui e não são enviados. Não cole dados reais, senhas ou chaves."
)
SHOWN = 20  # registros mostrados na conversa; a exportação leva todos


class FakeDataPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.conversation = logic.Conversation()
        self.task = None

        chat = Card("Conversa")
        self.transcript = QPlainTextEdit()
        self.transcript.setReadOnly(True)
        self.transcript.setPlaceholderText("As respostas em JSON aparecem aqui.")
        self.transcript.setMinimumHeight(280)
        chat.body.addWidget(self.transcript)
        self.prompt = QPlainTextEdit()
        self.prompt.setPlaceholderText(
            "Ex.: 20 clientes fictícios de uma loja, com nome, cidade e valor da última compra"
        )
        self.prompt.setTabChangesFocus(True)
        self.prompt.setFixedHeight(90)
        chat.body.addWidget(self.prompt)
        chat.body.addWidget(muted(NOTICE))
        self.send_button = button("Enviar", "primary", "sparkles")
        self.send_button.clicked.connect(self.send)
        self.reset_button = button("Nova conversa", icon="refresh")
        self.reset_button.clicked.connect(self.reset)
        chat.body.addLayout(row(self.send_button, self.reset_button))
        self.status = StatusLabel()
        chat.body.addWidget(self.status)
        self.body.addWidget(chat)

        export = Card("Exportar o último conjunto")
        self.format = QComboBox()
        for fmt in logic.FORMATS:
            self.format.addItem(fmt.upper(), fmt)
        self.format.currentIndexChanged.connect(lambda _: self.save_button.set_artifact(None))
        self.export_button = button("Gerar arquivo", icon="file")
        self.export_button.setEnabled(False)
        self.export_button.clicked.connect(self.export_file)
        self.save_button = SaveButton(ctx)
        self.save_button.saved.connect(
            lambda path: self.status.show_message(f"Salvo em {path}", "ok")
        )
        export.body.addLayout(row(self.format, self.export_button, self.save_button))
        export.body.addWidget(muted(ctx.unsaved_note))
        self.body.addWidget(export)
        self.body.addStretch(1)

    def apply_params(self, params: dict[str, Any]) -> None:
        """Só preenche os campos: o envio continua dependendo do clique."""
        if isinstance(params.get("cenario"), str):
            self.prompt.setPlainText(params["cenario"])
        index = self.format.findData(params.get("formato"))
        if index >= 0:
            self.format.setCurrentIndex(index)

    def send(self) -> None:
        if self.task is not None and not self.task.done():
            return
        text = self.prompt.toPlainText().strip()
        try:
            messages = logic.build_messages(text, self.conversation)
            client = self.ctx.ai
            require_key(client)
        except (logic.FakeDataError, AIError) as error:
            self.status.show_message(str(error), "error")
            return
        self._set_busy(True)
        self.status.show_message("Gerando com a DeepSeek…", "busy")
        self.task = self.ctx.run_async(
            logic.generate(client, self.ctx.ai_model, messages, self.conversation),
            lambda reply: self._done(text, reply),
            self._failed,
        )

    def _done(self, prompt: str, reply: logic.Reply) -> None:
        self._set_busy(False)
        self.conversation.remember(prompt, reply)
        block = f"Você: {prompt}\n\nDeepSeek: {reply.message}"
        if reply.records:
            total = logic.show_number(len(reply.records))
            block += f"\n{logic.to_json(reply.records[:SHOWN])}"
            if len(reply.records) > SHOWN:
                block += f"\n(os {SHOWN} primeiros de {total}; o arquivo exportado leva todos)"
            self.save_button.set_artifact(None)
        for warning in reply.warnings:
            block += f"\nAviso: {warning}"
        self.transcript.appendPlainText(block + "\n")
        self.export_button.setEnabled(bool(self.conversation.records))
        self.prompt.clear()
        if reply.records:
            text, level = f"{total} registro(s).", "ok"
        elif self.conversation.records:
            text, level = "Nenhum registro novo; o conjunto anterior foi mantido.", ""
        else:
            text, level = "Nenhum registro foi gerado.", ""
        if reply.warnings:
            text, level = f"{text} Atenção: {' '.join(reply.warnings)}", "warn"
        self.status.show_message(text, level)

    def _failed(self, error: Exception) -> None:
        self._set_busy(False)
        if isinstance(error, logic.FakeDataError | AIError):
            message = str(error)
        else:
            message = f"Erro inesperado ({type(error).__name__})."
        self.status.show_message(message, "error")

    def _set_busy(self, busy: bool) -> None:
        self.send_button.setEnabled(not busy)

    def reset(self) -> None:
        self.shutdown()
        self._set_busy(False)
        self.conversation = logic.Conversation()
        self.transcript.clear()
        self.prompt.clear()
        self.status.clear()
        self.export_button.setEnabled(False)
        self.save_button.set_artifact(None)

    def export_file(self) -> None:
        fmt = self.format.currentData()
        try:
            data = logic.export(self.conversation.records, fmt)
        except logic.FakeDataError as error:
            self.status.show_message(str(error), "error")
            return
        name = f"dados-fake-{time.strftime('%Y%m%d-%H%M%S')}.{fmt}"
        self.save_button.set_artifact(self.ctx.files.create(name, data))
        self.status.show_message("Arquivo gerado (ainda não salvo).")

    def shutdown(self) -> None:
        if self.task is not None and not self.task.done():
            self.task.cancel()


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    from .cli import deepseek_client

    context = StandaloneContext("fake_data", ai=deepseek_client())
    raise SystemExit(run_page(FakeDataPage, context, title="Dados fictícios"))
