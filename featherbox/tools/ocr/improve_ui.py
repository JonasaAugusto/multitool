"""Cartão "Melhorar com IA" da tela do OCR: prévia do envio, mudanças e campos.

O cartão nunca mexe no texto sozinho: o que o usuário aplica sai pelo sinal ``applied``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QLineEdit,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from featherbox_kit.files import FileError
from featherbox_kit.qt.ai_panel import AIPanel
from featherbox_kit.qt.dialogs import confirm
from featherbox_kit.qt.edits_view import EditRow, EditsView
from featherbox_kit.qt.widgets import Card, SaveButton, StatusLabel, button, muted, row

from . import improve

PRIVACY = (
    "Só o texto desta tela vai à API da DeepSeek, e só depois que você ler a prévia e clicar em "
    "“Enviar agora”. A imagem não sai deste computador."
)


class SaveOnDemand(SaveButton):
    """Prepara o arquivo só na hora de salvar."""

    def __init__(self, ctx: Any, prepare: Callable[[], None], text: str = "Salvar") -> None:
        self._prepare = prepare
        super().__init__(ctx, text)

    def save(self):
        self._prepare()
        return super().save()

    def discard_pending(self) -> None:
        """Apaga o arquivo preparado que não foi salvo."""
        previous = self.artifact
        if previous is None:
            return
        try:
            if self.ctx.files.get(previous.id).is_pending:
                self.ctx.files.discard(previous.id)
        except FileError:
            pass  # já removido pela Lixeira
        self.set_artifact(None)


class ImproveCard(Card):
    applied = Signal(str)  # o texto que deve ocupar a caixa

    def __init__(self, ctx: Any, text: QPlainTextEdit) -> None:
        super().__init__("Melhorar com IA (opcional)")
        self.ctx = ctx
        self.text = text
        self.correction: improve.Correction | None = None
        self._expected = ""  # o que a caixa tinha quando a lista valia para ela
        self._undo: str | None = None

        self.toggle = button("")
        self.toggle.clicked.connect(lambda: self.expand(self.content.isHidden()))
        self.body.addLayout(row(self.toggle))
        self.content = QWidget()
        layout = QVBoxLayout(self.content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.mode = QComboBox()
        self.mode.addItem("Corrigir erros de leitura", "corrigir")
        self.mode.addItem("Separar em campos", "campos")
        self.wanted = QLineEdit()
        self.wanted.setPlaceholderText("Data, CNPJ, total… (vazio: a IA escolhe)")
        self.form = QFormLayout()
        self.form.addRow("O que fazer", self.mode)
        self.form.addRow("Campos", self.wanted)
        layout.addLayout(self.form)
        self.ai = AIPanel(ctx, PRIVACY, "Ver o que será enviado", maskable=True)
        self.ai.run_button.clicked.connect(self.propose)
        layout.addWidget(self.ai)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self.wanted.textChanged.connect(self.ai.withdraw)
        text.textChanged.connect(self.ai.withdraw)
        self.status = StatusLabel()
        self.warnings = StatusLabel()
        layout.addWidget(self.status)
        layout.addWidget(self.warnings)
        layout.addWidget(self._build_edits())
        self.body.addWidget(self.content)
        self.form.setRowVisible(self.wanted, False)
        self.expand(False)
        self.clear()

    def _build_edits(self) -> QWidget:
        self.edits_box = QWidget()
        layout = QVBoxLayout(self.edits_box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(
            muted(
                "O texto só muda quando você clicar em “Aplicar ao texto”, e só com as aceitas. "
                "Compare com a imagem as que pedem “Confira”."
            )
        )
        self.edits = EditsView(decide=True)
        # Aceitar de uma vez as de conferir pede uma confirmação.
        self.edits.risky_button.clicked.disconnect(self.edits.accept_risky)
        self.edits.risky_button.clicked.connect(self.accept_risky)
        self.edits.changed.connect(self._show_status)
        layout.addWidget(self.edits)
        self.apply_button = button("Aplicar ao texto", "primary")
        self.apply_button.clicked.connect(self.apply)
        self.undo_button = button("Desfazer")
        self.undo_button.clicked.connect(self.undo)
        layout.addLayout(row(self.apply_button, self.undo_button))
        return self.edits_box

    def expand(self, visible: bool) -> None:
        self.content.setVisible(visible)
        self.toggle.setText("Ocultar" if visible else "Mostrar opções")

    def _mode_changed(self) -> None:
        self.ai.withdraw()
        self.form.setRowVisible(self.wanted, self.mode.currentData() == "campos")

    def reset(self) -> None:
        """O texto vai ser trocado por outra leitura: nada do anterior vale mais."""
        self.ai.withdraw()
        self.ai.cancel()
        self.clear()

    def clear(self) -> None:
        self.correction = None
        self._undo = None
        self.undo_button.setEnabled(False)
        self.status.clear()
        self.warnings.clear()
        self.edits.set_rows(())
        self.edits_box.hide()

    def shutdown(self) -> None:
        self.ai.shutdown()

    # -- envio -----------------------------------------------------------------
    def propose(self) -> None:
        """Mostra o que sairia. Quem envia é o “Enviar agora” do painel."""
        if not self.ai.run_button.isEnabled():
            return
        text, personal = self.text.toPlainText(), self.ai.mask_personal
        try:
            request = improve.prepare_correction(text, personal=personal)
        except improve.InputError as error:
            self.ai.status.show_message(str(error), "error")
            return
        self.ai.propose(
            improve.preview(request),
            lambda: improve.correct(
                self.ctx.ai, self.ctx.ai_model, request, on_progress=self.ai.show_progress
            ),
            self._show_correction,
            model=self.ctx.ai_model,
        )

    # -- correção --------------------------------------------------------------
    def _show_correction(self, result: improve.Correction) -> None:
        self.clear()
        self.correction, self._expected = result, result.before
        self.edits.set_rows(
            [
                EditRow(e.before, e.after, result.reasons.get(i, ""), risky=i in result.risky)
                for i, e in enumerate(result.edits)
            ]
        )
        self.edits_box.setVisible(bool(result.edits))
        self.warnings.show_message("\n".join(result.warnings), "warn")
        self.ai.show_usage(result.usage, result.model or self.ctx.ai_model)
        self._show_status()

    def _show_status(self) -> None:
        result = self.correction
        if result is None:
            return
        if result.missing:
            count = len(result.missing)
            what = "1 bloco ficou" if count == 1 else f"{count} blocos ficaram"
            self.status.show_message(f"Correção incompleta: {what} sem corrigir.", "warn")
        elif not result.edits:
            self.status.show_message("A IA não mudou nada no texto.", "ok")
        elif waiting := len(self.edits.pending()):
            self.status.show_message(f"Confira com a imagem. Por decidir: {waiting}.", "warn")
        else:
            self.status.show_message("Mudanças prontas para aplicar.", "ok")

    def accept_risky(self) -> None:
        count = len(self.correction.risky) if self.correction else 0
        what = "1 mudança" if count == 1 else f"{count} mudanças"
        message = f"{what} em número, nome ou sentido. Você já comparou com a imagem?"
        if count and confirm(self, "Aceitar as de conferir?", message, "Aceitar"):
            self.edits.accept_risky()

    def apply(self) -> None:
        if self.correction is None:
            return
        current = self.text.toPlainText()
        if current != self._expected and not confirm(
            self,
            "Trocar o texto editado?",
            "Você editou o texto depois que a IA o recebeu. Aplicar as mudanças apaga essas "
            "edições; “Desfazer” as traz de volta.",
            "Aplicar",
        ):
            return
        accepted = self.edits.accepted()
        self.applied.emit(improve.accept(self.correction, accepted))
        self._undo, self._expected = current, self.text.toPlainText()
        self.undo_button.setEnabled(True)
        left = len(self.edits.pending())
        message = f"Mudanças no texto: {len(accepted)} de {len(self.correction.edits)}."
        if left:
            message += f" Por decidir, fora do texto: {left}."
        incomplete = bool(left or self.correction.missing)
        self.status.show_message(message, "warn" if incomplete else "ok")

    def undo(self) -> None:
        """Volta ao texto de antes de aplicar, inclusive com as edições à mão."""
        if self._undo is None:
            return
        if self.text.toPlainText() != self._expected and not confirm(
            self,
            "Desfazer?",
            "Você editou o texto depois de aplicar. Desfazer apaga essas edições.",
            "Desfazer",
        ):
            return
        self.applied.emit(self._undo)
        self._undo, self._expected = None, self.text.toPlainText()
        self.undo_button.setEnabled(False)
        self.status.show_message("O texto voltou a ser o de antes de aplicar.")
