"""Tela do gerador de estrutura de pitch."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QTimer
from PySide6.QtGui import QGuiApplication, QTextCursor
from PySide6.QtWidgets import QComboBox, QFormLayout, QPlainTextEdit, QSpinBox

from featherbox_kit.ai import AIError, require_key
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
)

from . import checking, logic, notes, slides

PRIVACY = (
    "As notas e o público saem deste computador e vão para a API da DeepSeek só depois de você "
    "ver o texto exato e clicar em Enviar agora. Exportar não envia nada."
)
SHOWN = 12  # itens de cada tipo na lista de conferência
_REVIEW_DELAY = 400  # ms sem digitar


def _box(name: str, placeholder: str, height: int) -> QPlainTextEdit:
    box = QPlainTextEdit()
    box.setAccessibleName(name)
    box.setPlaceholderText(placeholder)
    box.setTabChangesFocus(True)
    box.setMinimumHeight(height)
    return box


def _replace(box: QPlainTextEdit, text: str) -> None:
    """Troca o texto sem perder o anterior: Ctrl+Z desfaz."""
    cursor = QTextCursor(box.document())
    cursor.select(QTextCursor.SelectionType.Document)
    cursor.insertText(text)
    box.moveCursor(QTextCursor.MoveOperation.Start)


class PitchOutlinePage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self._original = ""  # o arquivo aberto, antes da limpeza
        self._request: logic.Request | None = None  # o que gerou a estrutura na tela
        self._outline: logic.Outline | None = None
        self._received = ""  # o Markdown como veio, para saber se foi editado
        self._export: asyncio.Task | None = None
        self.body.addWidget(self._build_source())
        self.body.addWidget(self._build_result())
        self.body.addStretch(1)

    def _build_source(self) -> Card:
        card = Card("Notas do projeto")
        self.open_button = button("Abrir notas ou README…", icon="file")
        self.open_button.clicked.connect(self.choose_file)
        self.original_button = button("Usar o texto original")
        self.original_button.clicked.connect(self.use_original)
        self.original_button.hide()
        card.body.addLayout(row(self.open_button, self.original_button))
        self.file_status = StatusLabel()
        card.body.addWidget(self.file_status)
        self.description = _box(
            "Notas do projeto",
            "O que é o projeto, que problema resolve, o que já funciona, como foi feito…",
            160,
        )
        self.audience = QComboBox()
        self.audience.setEditable(True)
        self.audience.addItems(logic.AUDIENCES)
        self.minutes = QSpinBox()
        self.minutes.setRange(logic.MIN_MINUTES, logic.MAX_MINUTES)
        self.minutes.setValue(10)
        self.minutes.setSuffix(" min")
        form = QFormLayout()
        form.addRow("Público", self.audience)
        form.addRow("Duração", self.minutes)
        card.body.addWidget(self.description)
        card.body.addLayout(form)
        self.ai = AIPanel(self.ctx, PRIVACY, "Gerar estrutura", maskable=True)
        self.ai.run_button.clicked.connect(self.generate)
        card.body.addWidget(self.ai)
        self.description.textChanged.connect(self.ai.withdraw)
        self.audience.currentTextChanged.connect(self.ai.withdraw)
        self.minutes.valueChanged.connect(self.ai.withdraw)
        return card

    def _build_result(self) -> Card:
        self.result_card = card = Card("Estrutura sugerida (Markdown, editável)")
        self.notice = StatusLabel()
        card.body.addWidget(self.notice)
        self.output = _box("Estrutura em Markdown", "", 360)
        self.output.textChanged.connect(self._edited)
        card.body.addWidget(self.output)
        self.review = StatusLabel()
        card.body.addWidget(self.review)
        self.copy_button = button("Copiar")
        self.copy_button.clicked.connect(self.copy)
        self.export_button = button("Gerar PPTX", icon="file")
        self.export_button.clicked.connect(self.export)
        self.save_button = SaveButton(self.ctx)
        self.save_button.saved.connect(
            lambda path: self.status.show_message(f"Salvo em {path}", "ok")
        )
        card.body.addLayout(row(self.copy_button, self.export_button, self.save_button))
        self.status = StatusLabel()
        card.body.addWidget(self.status)
        card.body.addWidget(muted(self.ctx.unsaved_note))
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(_REVIEW_DELAY)
        self._timer.timeout.connect(self._review)
        card.hide()
        return card

    def apply_params(self, params: dict[str, Any]) -> None:
        """Só preenche os campos: o envio continua dependendo do clique."""
        if isinstance(params.get("descricao"), str):
            self.description.setPlainText(params["descricao"])
        if isinstance(params.get("publico"), str):
            self.audience.setCurrentText(params["publico"])
        if type(params.get("minutos")) is int:
            self.minutes.setValue(params["minutos"])

    # -- arquivo de entrada ----------------------------------------------------
    def choose_file(self) -> None:
        for path in dialogs.ask_open_paths(self, filters="Notas (*.md *.markdown *.txt)"):
            self.open_file(path)

    def open_file(self, path: Path) -> None:
        """Preenche a caixa com o texto já limpo. Não envia nada."""
        try:
            with path.open("rb") as file:
                data = file.read(notes.MAX_BYTES + 1)
            opened = notes.open_notes(path.name, data)
            original = notes.read(path.name, data)
        except logic.InputError as error:
            self.file_status.show_message(str(error), "error")
            return
        except OSError:
            self.file_status.show_message("Não foi possível ler o arquivo.", "error")
            return
        self._original = original
        _replace(self.description, opened.text)
        self.original_button.setVisible(bool(opened.removed))
        message = f"{path.name} aberto."
        if opened.removed:
            message += f" Retirado do texto: {', '.join(opened.removed)}."
        self.file_status.show_message(message)

    def use_original(self) -> None:
        _replace(self.description, self._original)
        self.original_button.hide()
        self.file_status.show_message("Texto original do arquivo, sem limpeza.")

    # -- pedido ----------------------------------------------------------------
    def generate(self) -> None:
        """Mostra o que sairia; quem envia é o Enviar agora."""
        try:
            request = logic.prepare(
                self.description.toPlainText(),
                audience=self.audience.currentText(),
                minutes=self.minutes.value(),
                personal=self.ai.mask_personal,
            )
            require_key(self.ctx.ai)
        except (logic.InputError, AIError) as error:
            self.ai.status.show_message(str(error), "error")
            return
        model = self.ctx.ai_model
        self.ai.propose(
            request.sending(),
            lambda: logic.generate(self.ctx.ai, model, request),
            lambda outline: self._show(request, outline),
            model=model,
        )

    def _show(self, request: logic.Request, outline: logic.Outline) -> None:
        self.ai.show_usage(outline.usage, outline.model)
        edited = self._received != self.output.toPlainText()
        self._request, self._outline = request, outline
        self._received = logic.to_markdown(outline)
        _replace(self.output, self._received)
        self.notice.show_message("\n".join(outline.warnings), "warn")
        self.result_card.show()
        self._review()
        message = f"{len(outline.slides)} slide(s) sugerido(s)."
        if edited:
            message += " A estrutura anterior tinha edições suas: Ctrl+Z na caixa a traz de volta."
        self.ai.status.show_message(message, "warn" if outline.warnings else "ok")

    # -- conferência -----------------------------------------------------------
    def _edited(self) -> None:
        self.save_button.set_artifact(None)  # o arquivo gerado antes não reflete mais a tela
        self.status.clear()
        self._timer.start()

    def _review(self) -> checking.Review:
        self._timer.stop()
        result = checking.Review()
        if self._request is not None and self._outline is not None:
            result = checking.review(
                logic.from_markdown(self.output.toPlainText()),
                self._request.source,
                minutes=self._request.minutes,
                unsourced=self._outline.unsourced,
            )
        lines = result.lines(SHOWN)
        if lines:
            lines.insert(0, "Confira antes de apresentar:")
            self.review.show_message("\n".join(lines), "warn")
        else:
            self.review.show_message(
                "Nenhum número ou nome fora das notas foi encontrado. Leia mesmo assim: uma frase "
                "errada só com dados das notas não é percebida."
            )
        return result

    # -- saída -----------------------------------------------------------------
    def copy(self) -> None:
        QGuiApplication.clipboard().setText(self.output.toPlainText())
        self.status.show_message("Estrutura copiada.", "ok")

    def export(self) -> asyncio.Task | None:
        """Gera o PPTX do texto da caixa, em outra thread e sem IA."""
        if self._export is not None:
            return None
        text = self.output.toPlainText()
        pending = self._review().count
        now = datetime.now(UTC)

        def work() -> bytes:
            return slides.to_pptx(logic.from_markdown(text), now=now)

        def done(data: bytes) -> None:
            self._exported()
            if self.output.toPlainText() != text:
                self.status.show_message("O texto mudou durante a geração. Gere de novo.", "warn")
                return
            name = f"apresentacao-{time.strftime('%Y%m%d-%H%M%S')}.pptx"
            self.save_button.set_artifact(self.ctx.files.create(name, data))
            message = "Apresentação gerada (ainda não salva)."
            if pending:
                message += f" Ela ainda tem {pending} ponto(s) para conferir, listados acima."
            self.status.show_message(message, "warn" if pending else "")

        def failed(error: Exception) -> None:
            self._exported()
            known = isinstance(error, logic.InputError)
            message = str(error) if known else "Não foi possível gerar a apresentação."
            self.status.show_message(message, "error")

        self.export_button.setEnabled(False)
        self.save_button.set_artifact(None)
        self.status.show_message("Gerando a apresentação…", "busy")
        self._export = self.ctx.run_async(asyncio.to_thread(work), done, failed)
        return self._export

    def _exported(self) -> None:
        self._export = None
        self.export_button.setEnabled(True)

    def shutdown(self) -> None:
        self._timer.stop()
        self.ai.shutdown()
        task, self._export = self._export, None
        if task is not None and not task.get_loop().is_closed():
            task.cancel()


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    from .cli import deepseek_client

    context = StandaloneContext("pitch_outline", ai=deepseek_client())
    raise SystemExit(run_page(PitchOutlinePage, context, title="Estrutura de pitch"))
