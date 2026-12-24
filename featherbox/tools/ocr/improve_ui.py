"""Cartão "Melhorar com IA" da tela do OCR: prévia do envio, mudanças e campos.

O cartão nunca mexe no texto sozinho: o que o usuário aplica sai pelo sinal ``applied``.
"""

from __future__ import annotations

import html
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFormLayout,
    QHeaderView,
    QLineEdit,
    QPlainTextEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from featherbox_kit.files import FileError
from featherbox_kit.qt import dialogs, theme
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

    def __init__(self, ctx: Any, text: QPlainTextEdit, stem: Callable[[], str]) -> None:
        super().__init__("Melhorar com IA (opcional)")
        self.ctx = ctx
        self.text = text
        self._stem = stem
        self.structured: improve.Structured | None = None
        self.correction: improve.Correction | None = None
        self._expected = ""  # o que a caixa tinha quando a lista valia para ela
        self._undo: str | None = None
        self.note = ""  # diz que o texto da caixa recebeu uma correção incompleta
        self._undo_note = ""
        self._before_note = ""  # a do texto que a IA recebeu
        self._request: improve.Request | None = None  # guarda os blocos já respondidos
        self._personal = True
        self._correcting = False  # o envio em andamento é de correção, não de campos
        # (pedido, blocos respondidos) do que está no texto da página e do que está em arquivo
        self._applied: tuple[improve.Request | None, int] = (None, 0)
        self._kept: tuple[improve.Request | None, int] = (None, 0)
        self._fields_kept = False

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
        self.ai.cancel_button.clicked.connect(self._cancelled)  # depois do cancelamento
        layout.addWidget(self.ai)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self.wanted.textChanged.connect(self.ai.withdraw)
        text.textChanged.connect(self.ai.withdraw)
        self.status = StatusLabel()
        self.warnings = StatusLabel()
        layout.addWidget(self.status)
        layout.addWidget(self.warnings)
        self.retry_button = button("Pedir o que falta")
        self.retry_button.clicked.connect(self.retry)
        layout.addLayout(row(self.retry_button))
        layout.addWidget(self._build_edits())
        layout.addWidget(self._build_fields())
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

    def _build_fields(self) -> QWidget:
        self.fields_box = QWidget()
        layout = QVBoxLayout(self.fields_box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(
            muted(
                "“Está no texto” quer dizer que o valor foi lido na imagem, não que a IA o pôs no "
                "campo certo: compare com o trecho."
            )
        )
        self.table = QTableWidget(0, 4)
        self.table.setAccessibleName("Campos")
        self.table.setHorizontalHeaderLabels(["Campo", "Valor", "Situação", "Trecho"])
        self.table.verticalHeader().hide()
        self.table.setTabKeyNavigation(False)
        self.table.setMinimumHeight(200)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        # Linhas altas o bastante: em tela estreita, a situação não pode ficar cortada.
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.table)
        self.fields_format = QComboBox()
        self.fields_format.setAccessibleName("Formato dos campos")
        self.fields_format.addItem("Planilha (.csv)", "csv")
        self.fields_format.addItem("JSON (.json)", "json")
        self.save_fields = SaveOnDemand(self.ctx, self._prepare_fields, "Salvar campos")
        self.save_fields.saved.connect(self._fields_saved)
        layout.addLayout(row(self.fields_format, self.save_fields))
        return self.fields_box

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
        self._request = None
        self._applied = (None, 0)
        self.note = ""
        self.clear()

    def clear(self) -> None:
        self.correction = None
        self.structured = None
        self._undo = None
        self.undo_button.setEnabled(False)
        self.retry_button.hide()
        self.status.clear()
        self.warnings.clear()
        self.edits.set_rows(())
        self.edits_box.hide()
        self.table.setRowCount(0)
        self.fields_box.hide()
        # O arquivo de campos que não foi salvo continua na Lixeira.
        self.save_fields.set_artifact(None)

    def shutdown(self) -> None:
        self.may_forget(can_cancel=False)
        self._request = self.structured = None
        self.ai.shutdown()

    # -- o que se perderia -------------------------------------------------------
    def text_saved(self) -> None:
        """A página salvou o texto dela, com a correção que estiver aplicada nele."""
        if self._applied[0] is not None:
            self._kept = self._applied

    def _fields_saved(self, path: Any) -> None:
        self._fields_kept = True
        self.status.show_message(f"Salvo em {path}", "ok")

    def _stage(self) -> tuple[improve.Request | None, int]:
        request = self._request
        return request, len(request.received.replies) if request else 0

    def _unsaved_correction(self) -> str:
        """O texto com as mudanças aceitas e a lista das não decididas; "" se nada se perderia."""
        request, ready = self._stage()
        if not ready or self._kept == (request, ready):
            return ""
        result = self.correction
        if self._correcting or result is None or result.before != request.original:
            result = improve.assemble(request)
            accepted = [i for i in range(len(result.edits)) if i not in result.risky]
            pending = sorted(result.risky)
        else:
            accepted, pending = self.edits.accepted(), self.edits.pending()
        if self._applied == (request, ready):
            text = self.text.toPlainText()
        elif accepted or pending:
            text = improve.accept(result, accepted)
        else:
            return ""  # a IA não mudou nada, ou tudo foi recusado
        blocks = [text]
        if result.partial_note:
            blocks.insert(0, result.partial_note)
        if pending:
            lines = [
                f"- “{edit.before}” → “{edit.after}”: {result.reasons.get(index, '')}"
                for index, edit in enumerate(result.edits)
                if index in pending
            ]
            blocks.append("[Mudanças da IA por decidir, fora do texto]\n" + "\n".join(lines))
        return "\n\n".join(blocks)

    def may_forget(self, can_cancel: bool = True) -> bool:
        """Antes de perder respostas já pagas, oferece salvar. False: a pessoa desistiu."""
        lost = "Sem salvar, pedir de novo será cobrado outra vez."
        while content := self._unsaved_correction():  # ainda pode chegar outro bloco
            stage = self._stage()
            choice = dialogs.offer_to_save(
                self,
                "Salvar a correção?",
                f"A correção da IA não foi salva. {lost}",
                f"{self._stem()}-correcao.txt",
                content,
                can_cancel=can_cancel,
            )
            if choice == dialogs.CANCELLED:
                return False
            if choice == dialogs.DROPPED:
                break
            self._kept = stage
        if self.structured is None or self._fields_kept:
            return True
        choice = dialogs.offer_to_save(
            self,
            "Salvar os campos?",
            f"Os campos separados pela IA não foram salvos. {lost}",
            *self._fields_file(),
            can_cancel=can_cancel,
        )
        self._fields_kept = choice == dialogs.SAVED
        return choice != dialogs.CANCELLED

    # -- envio -----------------------------------------------------------------
    def propose(self) -> None:
        """Mostra o que sairia. Quem envia é o “Enviar agora” do painel."""
        if not self.ai.run_button.isEnabled():
            return
        text, personal = self.text.toPlainText(), self.ai.mask_personal
        old = self._request
        fields = self.mode.currentData() == "campos"
        try:
            if fields:
                request = improve.prepare_structure(text, self.wanted.text(), personal=personal)
            elif self._resumable() and old.original == text and self._personal == personal:
                request = old  # só os blocos que faltam
            else:
                request = improve.prepare_correction(text, personal=personal)
        except improve.InputError as error:
            self.ai.status.show_message(str(error), "error")
            return
        if fields:
            self.ai.propose(
                improve.preview(request),
                lambda: improve.structure(self.ctx.ai, self.ctx.ai_model, request),
                self._show_fields,
                model=self.ctx.ai_model,
            )
            return
        self._propose_correction(request, personal)

    def _resumable(self) -> bool:
        request = self._request
        return bool(request and request.received.replies and request.pending)

    def retry(self) -> None:
        """Só os blocos que faltam na correção mostrada, com a própria prévia."""
        if self._resumable() and self.ai.run_button.isEnabled():
            self._propose_correction(self._request, self._personal)

    def _propose_correction(self, request: improve.Request, personal: bool) -> None:
        def send() -> Any:
            self._request, self._personal = request, personal
            self._correcting = True
            self.retry_button.setEnabled(False)
            return improve.correct(
                self.ctx.ai, self.ctx.ai_model, request, on_progress=self.ai.show_progress
            )

        self.ai.propose(
            improve.preview(request),
            send,
            self._show_correction,
            lambda _error: self._collect(),
            model=self.ctx.ai_model,
        )
        lines = []
        if ready := len(request.received.replies):
            total = len(request.blocks)
            lines.append(f"{ready} de {total} blocos já chegaram e não serão pedidos de novo.")
        if personal != self.ai.mask_personal:
            state = "mascarados" if personal else "sem máscara"
            lines.append(f"Os dados pessoais vão {state}, como nos blocos que já chegaram.")
        self.ai.summary.setText("\n".join([self.ai.summary.text(), *lines]))

    def _cancelled(self) -> None:
        if self._collect():
            self.ai.status.show_message(
                "Cancelado. Os blocos que já tinham chegado estão abaixo.", "warn"
            )

    def _collect(self) -> bool:
        """Mostra os blocos que chegaram antes do cancelamento ou da falha."""
        self.retry_button.setEnabled(True)
        correcting, self._correcting = self._correcting, False
        if not correcting or self._request is None or not self._request.received.replies:
            return False
        self._show_correction(improve.assemble(self._request))
        return True

    # -- correção --------------------------------------------------------------
    def _show_correction(self, result: improve.Correction) -> None:
        self._correcting = False
        decided = self._decisions(result)
        if decided is None:  # correção de outro texto: o de agora pode já ser um parcial aplicado
            self._expected = result.before
            self._before_note = self.note if self.text.toPlainText() == result.before else ""
        self.clear()
        self.correction = result
        self.edits.set_rows(
            [
                EditRow(e.before, e.after, result.reasons.get(i, ""), risky=i in result.risky)
                for i, e in enumerate(result.edits)
            ]
        )
        if decided is not None:
            self.edits.restore(*decided)
        self.retry_button.setVisible(bool(result.missing))
        self.retry_button.setEnabled(True)
        self.edits_box.setVisible(bool(result.edits))
        self.warnings.show_message("\n".join(result.warnings), "warn")
        self.ai.show_usage(result.usage, result.model or self.ctx.ai_model)
        self._show_status()

    def _decisions(self, result: improve.Correction) -> tuple[list[int], list[int]] | None:
        """As escolhas já feitas na mesma correção, agora com mais blocos: aceitas e por decidir."""
        old = self.correction
        if old is None or old.before != result.before:
            return None
        state = dict.fromkeys(range(len(old.edits)), "recusada")
        state |= dict.fromkeys(self.edits.accepted(), "aceita")
        state |= dict.fromkeys(self.edits.pending(), "por decidir")
        known = {
            (edit.start, edit.end, edit.after): (state[index], index in old.risky)
            for index, edit in enumerate(old.edits)
        }
        accepted, pending = [], []
        for index, edit in enumerate(result.edits):
            risky = index in result.risky
            choice, was_risky = known.get((edit.start, edit.end, edit.after), ("", False))
            if choice == "recusada":
                continue
            if choice == "aceita" and (was_risky or not risky):
                accepted.append(index)
            elif risky or choice == "por decidir":
                pending.append(index)
            else:
                accepted.append(index)
        return accepted, pending

    def _show_status(self) -> None:
        result = self.correction
        if result is None:
            return
        if result.missing:
            count = len(result.missing)
            what = "1 bloco ficou" if count == 1 else f"{count} blocos ficaram"
            where = ", ".join(result.left_out)
            self.status.show_message(f"Correção incompleta: {what} sem corrigir ({where}).", "warn")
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
        self._undo_note = self.note
        self._applied = self._stage()
        self.note = self.correction.partial_note if accepted else self._before_note
        self.undo_button.setEnabled(True)
        left = len(self.edits.pending())
        message = f"Mudanças no texto: {len(accepted)} de {len(self.correction.edits)}."
        if left:
            message += f" Por decidir, fora do texto: {left}."
        if self.correction.missing:
            message += f" Correção incompleta, sem corrigir: {', '.join(self.correction.left_out)}."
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
        self._applied = (None, 0)
        self._undo, self._expected = None, self.text.toPlainText()
        self.note = self._undo_note
        self.undo_button.setEnabled(False)
        self.status.show_message("O texto voltou a ser o de antes de aplicar.")

    # -- campos ----------------------------------------------------------------
    def _show_fields(self, result: improve.Structured) -> None:
        self.clear()
        self.structured = result
        self._fields_kept = False
        warn = QColor(theme.current().warn)
        self.table.setRowCount(len(result.fields))
        for index, field in enumerate(result.fields):
            state = ": ".join(filter(None, (field.state, field.note)))
            state = state[:1].upper() + state[1:]
            for column, text in enumerate((field.name, field.value, state, field.quote)):
                item = QTableWidgetItem(text)
                # O Qt adivinha se a dica é HTML: escapar garante que o texto apareça como é.
                item.setToolTip(f"<p>{html.escape(text)}</p>" if text else "")
                if column == 2 and not field.ok:
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                    item.setForeground(warn)
                self.table.setItem(index, column, item)
        self.fields_box.show()
        self.save_fields.setEnabled(True)
        self.warnings.show_message("\n".join(result.warnings), "warn")
        self.ai.show_usage(result.usage, result.model or self.ctx.ai_model)
        found = sum(field.ok for field in result.fields)
        complete = found == len(result.fields)
        self.status.show_message(
            f"Campos com valor que está no texto: {found} de {len(result.fields)}.",
            "ok" if complete else "warn",
        )

    def _prepare_fields(self) -> None:
        if self.structured is None:
            return
        self.save_fields.discard_pending()
        self.save_fields.set_artifact(self.ctx.files.create(*self._fields_file()))

    def _fields_file(self) -> tuple[str, bytes]:
        fmt = self.fields_format.currentData()
        if fmt == "csv":
            content = improve.structured_to_csv(self.structured).encode("utf-8-sig")
        else:
            content = improve.structured_to_json(self.structured).encode("utf-8")
        return f"{self._stem()}-campos.{fmt}", content
