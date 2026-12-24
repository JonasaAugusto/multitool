"""Tela dos dados fictícios: a IA desenha os campos, e as linhas são geradas aqui."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable, Coroutine
from dataclasses import replace
from pathlib import Path
from typing import Any

from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFormLayout,
    QLineEdit,
    QPlainTextEdit,
    QTableWidget,
    QTableWidgetItem,
)

from featherbox_kit.outgoing import sending
from featherbox_kit.qt import dialogs
from featherbox_kit.qt.ai_panel import AIPanel
from featherbox_kit.qt.widgets import (
    Card,
    SaveButton,
    StatusLabel,
    ToolPage,
    button,
    muted,
    row,
    save_artifact,
)

from . import logic

PRIVACY = (
    "“Revisar pedido” mostra o texto exato, e só “Enviar agora” o manda para a DeepSeek, fora "
    "deste computador. Nos ajustes vão também o primeiro pedido e o esquema: nomes, tipos e opções "
    "dos campos. Os registros são gerados aqui e nunca são enviados."
)
INVALID = (
    "CPF, CNPJ e telefone são inválidos de propósito: têm o formato certo, mas os dígitos dos "
    "documentos não conferem e o DDD 00 não existe. Um sistema que os valida vai recusá-los."
)
SHOWN = 50  # linhas na tabela; o arquivo exportado leva todas
_CELL = 200  # caracteres de cada célula


def _shown(value: Any) -> str:
    if value is None:
        return "(vazio)"
    if isinstance(value, bool):
        return "sim" if value else "não"
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= _CELL else text[:_CELL] + "…"


def _reader(name: str, height: int) -> QPlainTextEdit:
    box = QPlainTextEdit()
    box.setReadOnly(True)
    box.setTabChangesFocus(True)
    box.setAccessibleName(name)
    box.setFixedHeight(height)
    return box


class FakeDataPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.conversation = logic.Conversation()
        self.repeats = True  # se o esquema e a semente bastam para repetir as linhas
        self.task: asyncio.Task | None = None  # o que roda aqui, sem IA
        self.body.addWidget(self._build_request())
        self.body.addWidget(self._build_result())
        self.body.addWidget(self._build_schema())
        self.body.addStretch(1)
        self._refresh()

    # --- Montagem ---

    def _build_request(self) -> Card:
        card = Card("Pedido")
        self.prompt = QPlainTextEdit()
        self.prompt.setAccessibleName("Descrição dos dados")
        self.prompt.setPlaceholderText(
            "Ex.: clientes fictícios de uma loja, com nome, cidade e valor da última compra"
        )
        self.prompt.setTabChangesFocus(True)
        self.prompt.setFixedHeight(90)
        self.count = QLineEdit()
        self.count.setPlaceholderText("em branco: a que a IA entender do pedido")
        self.seed = QLineEdit()
        self.seed.setPlaceholderText("em branco: sorteada")
        fields = QFormLayout()
        fields.addRow("Quantidade", self.count)
        fields.addRow("Semente", self.seed)
        self.ai = AIPanel(self.ctx, PRIVACY, "Revisar pedido", maskable=True)
        self.ai.run_button.clicked.connect(self.review)
        self.prompt.textChanged.connect(self.ai.withdraw)
        self.count.textChanged.connect(self.ai.withdraw)
        self.seed.textChanged.connect(self.ai.withdraw)
        self.reset_button = button("Nova conversa", icon="refresh")
        self.reset_button.clicked.connect(self.reset)
        self.transcript = _reader("Conversa", 120)
        card.body.addWidget(self.prompt)
        card.body.addLayout(fields)
        card.body.addWidget(
            muted(
                "A quantidade digitada vale mais que a do texto. A mesma semente com o mesmo "
                "esquema dá as mesmas linhas."
            )
        )
        card.body.addWidget(self.ai)
        card.body.addWidget(self.transcript)
        card.body.addLayout(row(self.reset_button))
        return card

    def _build_result(self) -> Card:
        card = Card("Dados gerados")
        self.summary = muted("")
        self.warnings = StatusLabel()
        self.table = QTableWidget(0, 0)
        self.table.setAccessibleName("Primeiras linhas geradas")
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setTabKeyNavigation(False)
        self.table.setWordWrap(False)
        self.table.setFixedHeight(300)
        self.again_button = button("Gerar de novo", icon="refresh")
        self.again_button.clicked.connect(self.generate_again)
        self.keep_seed_button = button("Usar esta semente")
        self.keep_seed_button.clicked.connect(
            lambda: self.seed.setText(str(self.conversation.seed))
        )
        self.format = QComboBox()
        self.format.setAccessibleName("Formato do arquivo")
        for fmt in logic.FORMATS:
            self.format.addItem(fmt.upper(), fmt)
        self.export_button = button("Gerar arquivo", icon="file")
        self.export_button.clicked.connect(self.export_file)
        self.save_button = SaveButton(self.ctx)
        self.save_button.saved.connect(
            lambda path: self.status.show_message(f"Salvo em {path}", "ok")
        )
        self.format.currentIndexChanged.connect(lambda _: self.save_button.set_artifact(None))
        self.status = StatusLabel()
        for widget in (self.summary, self.warnings, self.table):
            card.body.addWidget(widget)
        card.body.addLayout(row(self.again_button, self.keep_seed_button))
        card.body.addWidget(
            muted(
                "“Gerar de novo” usa a quantidade e a semente acima, sem IA e sem custo. Com a "
                "semente em branco, outra é sorteada."
            )
        )
        card.body.addWidget(muted(INVALID))
        card.body.addLayout(row(self.format, self.export_button, self.save_button))
        card.body.addWidget(muted(self.ctx.unsaved_note))
        card.body.addWidget(self.status)
        return card

    def _build_schema(self) -> Card:
        card = Card("Esquema")
        self.schema_view = _reader("Esquema em JSON", 180)
        self.schema_view.setPlaceholderText("O esquema aparece aqui depois de gerar ou abrir.")
        self.schema_note = StatusLabel()
        self.save_schema_button = button("Salvar esquema…", icon="save")
        self.save_schema_button.clicked.connect(self.save_schema)
        self.open_button = button("Abrir esquema…", icon="folder")
        self.open_button.clicked.connect(self.choose_schema)
        self.schema_status = StatusLabel()
        card.body.addWidget(
            muted(
                "Campos, tipos, quantidade e semente. Com o arquivo salvo, os mesmos dados são "
                "gerados de novo sem IA, sem chave e sem internet."
            )
        )
        card.body.addWidget(self.schema_view)
        card.body.addWidget(self.schema_note)
        card.body.addLayout(row(self.save_schema_button, self.open_button))
        card.body.addWidget(self.schema_status)
        return card

    def apply_params(self, params: dict[str, Any]) -> None:
        """Só preenche os campos: o envio continua dependendo do clique."""
        if isinstance(params.get("cenario"), str):
            self.prompt.setPlainText(params["cenario"])
        count = params.get("quantidade")
        if type(count) is int and 1 <= count <= logic.MAX_RECORDS:
            self.count.setText(str(count))
        index = self.format.findData(params.get("formato"))
        if index >= 0:
            self.format.setCurrentIndex(index)

    # --- Pedido à IA ---

    def review(self) -> None:
        """Mostra o que sairia. As mensagens da prévia são as mesmas que vão, sem montar de novo."""
        if self._working():
            return
        prompt = self.prompt.toPlainText().strip()
        conversation = replace(self.conversation)
        try:
            count, seed = self._numbers()
            request = logic.build_request(prompt, conversation, personal=self.ai.mask_personal)
        except logic.FakeDataError as error:
            self.ai.status.show_message(str(error), "error")
            return

        async def ask() -> tuple[logic.Reply, bool]:
            reply = await logic.generate(
                self.ctx.ai, self.ctx.ai_model, request, conversation, count=count, seed=seed
            )
            if not reply.records or not conversation.records:
                return reply, True
            return reply, await asyncio.to_thread(logic.repeats, reply)

        self.ai.propose(
            sending([request.messages], request.protected),
            ask,
            lambda result: self._answered(prompt, *result),
            model=self.ctx.ai_model,
        )

    def _answered(self, prompt: str, reply: logic.Reply, repeats: bool) -> None:
        self.ai.show_usage(reply.usage, reply.model or self.ctx.ai_model)
        self.transcript.appendPlainText(f"Você: {prompt}\nIA: {reply.message}\n")
        self.prompt.clear()
        if reply.records:
            self._show(prompt, reply, repeats)
            return
        text = "Nenhum registro foi gerado."
        if self.conversation.records:
            text = "Nenhum registro novo; o conjunto anterior foi mantido."
        self.ai.status.show_message("\n".join((text, reply.message, *reply.warnings)), "warn")
        self._refresh()

    def _numbers(self) -> tuple[int | None, int | None]:
        return logic.read_count(self.count.text()), logic.read_seed(self.seed.text())

    # --- Geração neste computador ---

    def generate_again(self) -> None:
        schema = self.conversation.current_schema()
        if schema is None or self._waiting_ai() or self._working():
            return
        try:
            count, seed = self._numbers()
        except logic.FakeDataError as error:
            self.status.show_message(str(error), "error")
            return
        self._work(
            asyncio.to_thread(logic.regenerate, schema, count, seed),
            lambda reply: self._show("", reply),
            "Gerando neste computador…",
        )

    def _waiting_ai(self) -> bool:
        if self.ai.cancel_button.isHidden():
            return False
        self.status.show_message("Espere a resposta da IA ou cancele o pedido.", "warn")
        return True

    def _working(self) -> bool:
        return self.task is not None and not self.task.done()

    def _work(
        self, coroutine: Coroutine[Any, Any, Any], on_done: Callable[[Any], None], waiting: str
    ) -> None:
        """Roda fora da interface. Depois de ``reset``, o resultado que chegar é descartado."""
        self.ai.withdraw()

        def done(result: Any) -> None:
            if self.task is task:
                self.task = None
                self.status.clear()
                on_done(result)
                self._refresh()

        def failed(error: Exception) -> None:
            if self.task is task:
                self.task = None
                known = isinstance(error, logic.FakeDataError)
                text = str(error) if known else f"Erro inesperado ({type(error).__name__})."
                self.status.show_message(text, "error")
                self._refresh()

        self.status.show_message(waiting, "busy")
        self.task = task = self.ctx.run_async(coroutine, done, failed)
        self._refresh()

    # --- Resultado ---

    def _show(self, prompt: str, reply: logic.Reply, repeats: bool = True) -> None:
        self.conversation.remember(prompt, reply)
        self.repeats = repeats
        self.save_button.set_artifact(None)
        self.status.clear()
        self.warnings.show_message(
            "\n".join(("Atenção:", *reply.warnings)) if reply.warnings else "", "warn"
        )
        self._fill(reply.records)
        self._refresh()

    def _fill(self, records: list[dict[str, Any]]) -> None:
        shown = records[:SHOWN]
        columns = list(dict.fromkeys(name for record in shown for name in record))
        self.table.clear()
        self.table.setRowCount(len(shown))
        self.table.setColumnCount(len(columns))
        self.table.setHorizontalHeaderLabels(columns)
        for index, record in enumerate(shown):
            for column, name in enumerate(columns):
                item = QTableWidgetItem(_shown(record.get(name)))
                self.table.setItem(index, column, item)
        self.table.resizeColumnsToContents()
        for column in range(len(columns)):
            self.table.setColumnWidth(column, min(self.table.columnWidth(column), 280))

    def _refresh(self) -> None:
        """Textos e botões conforme o conjunto atual e o que está rodando."""
        records, free = self.conversation.records, not self._working()
        if records:
            total = len(records)
            text = f"{logic.show_number(total)} {'registro' if total == 1 else 'registros'}"
            text += f", semente {self.conversation.seed}."
            if total > SHOWN:
                text += f" A tabela mostra os {SHOWN} primeiros; o arquivo leva todos."
        else:
            text = "Nada gerado ainda."
        self.summary.setText(text)
        self.table.setVisible(bool(records))
        self.transcript.setVisible(bool(self.transcript.toPlainText()))
        self.ai.run_button.setEnabled(free and self.ai.cancel_button.isHidden())
        for item in (self.again_button, self.keep_seed_button, self.export_button):
            item.setEnabled(free and bool(records))
        self.save_schema_button.setEnabled(free and bool(records))
        self.open_button.setEnabled(free)
        schema = self.conversation.current_schema()
        self.schema_view.setPlainText(
            logic.dump_schema(schema, self.conversation.seed) if schema else ""
        )
        note = (
            "Atenção: neste ajuste, há valores mantidos do conjunto anterior. O esquema sozinho "
            "não os repete; para guardá-los, exporte os dados."
        )
        self.schema_note.show_message("" if self.repeats else note, "warn")

    def export_file(self) -> None:
        if self._working():
            return
        fmt, records = self.format.currentData(), self.conversation.records
        name = f"dados-fake-{time.strftime('%Y%m%d-%H%M%S')}.{fmt}"

        def done(data: bytes) -> None:
            self.save_button.set_artifact(self.ctx.files.create(name, data))
            self.status.show_message("Arquivo gerado (ainda não salvo).")

        self._work(asyncio.to_thread(logic.export, records, fmt), done, "Gerando o arquivo…")

    # --- Esquema ---

    def save_schema(self) -> None:
        schema = self.conversation.current_schema()
        if schema is None or self._working():
            return
        data = logic.dump_schema(schema, self.conversation.seed).encode("utf-8")
        artifact = self.ctx.files.create("esquema.json", data)
        if path := save_artifact(self, self.ctx.files, artifact):
            self.schema_status.show_message(f"Esquema salvo em {path}", "ok")
        else:
            self.ctx.files.discard(artifact.id)

    def choose_schema(self) -> None:
        chosen = dialogs.ask_open_paths(self, filters="Esquema em JSON (*.json)")
        if chosen:
            self.open_schema(chosen[0])

    def open_schema(self, path: Path) -> None:
        """Gera a partir do arquivo, com a quantidade e a semente dele."""
        if self._waiting_ai() or self._working():
            return

        def done(reply: logic.Reply) -> None:
            self.conversation = logic.Conversation()
            self.transcript.clear()
            self.count.clear()
            self.seed.clear()
            self._show("", reply)
            self.schema_status.show_message(f"Esquema aberto: {path.name}", "ok")

        self.schema_status.clear()
        self._work(asyncio.to_thread(logic.open_schema, path), done, "Abrindo o esquema…")

    def reset(self) -> None:
        self.ai.withdraw()
        self.ai.status.clear()
        self.ai.show_usage(None)
        self.ai.cancel()  # se havia um pedido, avisa que ele pode já ter saído
        self._stop()
        self.conversation = logic.Conversation()
        self.repeats = True
        for field in (self.prompt, self.count, self.seed, self.transcript):
            field.clear()
        for label in (self.status, self.warnings):
            label.clear()
        self.schema_status.clear()
        self.save_button.set_artifact(None)
        self._fill([])
        self._refresh()

    def _stop(self) -> None:
        task, self.task = self.task, None
        if task is not None and not task.done():
            task.cancel()

    def shutdown(self) -> None:
        self.ai.shutdown()
        self._stop()


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    from .cli import deepseek_client

    context = StandaloneContext("fake_data", ai=deepseek_client())
    raise SystemExit(run_page(FakeDataPage, context, title="Dados fictícios"))
