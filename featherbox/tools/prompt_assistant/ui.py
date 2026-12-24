"""Tela do assistente de prompt."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from featherbox_kit.ai import AIError, AIResponseError, Usage, require_key
from featherbox_kit.qt import theme
from featherbox_kit.qt.ai_panel import AIPanel
from featherbox_kit.qt.dialogs import confirm
from featherbox_kit.qt.widgets import Card, StatusLabel, ToolPage, button, muted, row
from featherbox_kit.textdiff import TextTooLargeError

from . import logic, versions
from .versions import AI, EDITED, MAX_VERSIONS, History, Version

PRIVACY = (
    "Nada é enviado antes de você conferir o texto e clicar em Enviar agora. O que aparece na "
    "prévia sai deste computador e vai para a API da DeepSeek. Cada envio é um pedido cobrado."
)
MAX_QUESTIONS = 10  # quantas perguntas da IA ganham campo de resposta


def _title(version: Version) -> str:
    if version.origin == EDITED:
        return f"Versão {version.number} — edição à mão"
    text = " ".join(version.request.split())
    return f"Versão {version.number} — IA: {text[:70]}{'…' if len(text) > 70 else ''}"


class Questions(QWidget):
    """As perguntas da IA, cada uma com um campo. O que foi digitado volta com a pergunta."""

    def __init__(self, changed: Callable[[], None]) -> None:
        super().__init__()
        self._changed = changed
        self._typed: dict[str, str] = {}
        self.fields: dict[str, QLineEdit] = {}
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self.hide()

    def answers(self) -> list[tuple[str, str]]:
        return [(question, field.text()) for question, field in self.fields.items()]

    def forget(self) -> None:
        """As respostas já foram usadas."""
        self._typed.clear()
        for field in self.fields.values():
            field.clear()

    def show_questions(self, questions: list[str]) -> None:
        self._typed.update(self.answers())
        while item := self._layout.takeAt(0):
            item.widget().hide()
            item.widget().deleteLater()
        self.fields = {}
        for question in list(dict.fromkeys(questions))[:MAX_QUESTIONS]:
            label = muted(question)
            label.setTextFormat(Qt.TextFormat.PlainText)
            field = QLineEdit(self._typed.get(question, ""))
            field.setPlaceholderText("Resposta (opcional)")
            field.setAccessibleName(question)
            field.textChanged.connect(self._changed)
            self._layout.addWidget(label)
            self._layout.addWidget(field)
            self.fields[question] = field
        self.setVisible(bool(self.fields))


def _box(name: str, height: int) -> QPlainTextEdit:
    box = QPlainTextEdit()
    box.setReadOnly(True)
    box.setTabChangesFocus(True)
    box.setAccessibleName(name)
    box.setMinimumHeight(height)
    return box


class Comparison(Card):
    """Duas versões lado a lado, só para ler. A conta é feita neste computador, sem IA."""

    def __init__(self, ctx: Any) -> None:
        super().__init__("Comparar versões")
        self.ctx = ctx
        self.task: asyncio.Task | None = None
        self._items: dict[int, Version] = {}
        self.old, self.new = QComboBox(), QComboBox()
        for combo, name in ((self.old, "Versão antiga"), (self.new, "Versão nova")):
            combo.setAccessibleName(name)
            combo.setMinimumContentsLength(14)
            policy = QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
            combo.setSizeAdjustPolicy(policy)
            combo.currentIndexChanged.connect(self.reset)
        self.button = button("Comparar")
        self.button.clicked.connect(self.compare)
        choices = row(muted("De"), self.old, muted("para"), self.new, self.button)
        self.body.addLayout(choices)
        self.status = StatusLabel()
        self.body.addWidget(self.status)
        self.result = QWidget()
        layout = QVBoxLayout(self.result)
        layout.setContentsMargins(0, 0, 0, 0)
        sides = QHBoxLayout()
        self.before = _box("Texto antigo, com o retirado riscado", 200)
        self.after = _box("Texto novo, com o incluído sublinhado", 200)
        for title, box in (
            ("Retirado: riscado", self.before),
            ("Incluído: sublinhado", self.after),
        ):
            side = QVBoxLayout()
            side.addWidget(muted(title))
            side.addWidget(box)
            sides.addLayout(side)
        layout.addLayout(sides)
        self.words = _box("Mudanças em palavras", 120)
        layout.addWidget(self.words)
        self.body.addWidget(self.result)
        self.set_versions((), None)

    def set_versions(self, items: tuple[Version, ...], current: Version | None) -> None:
        """Atualiza as opções; por padrão, a anterior à atual e a atual."""
        self._items = {version.number: version for version in items}
        for combo in (self.old, self.new):
            combo.blockSignals(True)
            combo.clear()
            for version in items:
                combo.addItem(_title(version), version.number)
            combo.blockSignals(False)
        numbers = list(self._items)
        if current is not None and current.number in self._items and len(numbers) > 1:
            index = max(1, numbers.index(current.number))
            self.old.setCurrentIndex(index - 1)
            self.new.setCurrentIndex(index)
        self.setVisible(len(numbers) > 1)
        self.reset()

    def reset(self) -> None:
        """Tira da tela uma comparação que não é mais a escolhida."""
        self.stop()
        self.status.clear()
        self.result.hide()
        self.button.setEnabled(True)

    def compare(self) -> None:
        old = self._items[self.old.currentData()]
        new = self._items[self.new.currentData()]
        self.reset()

        def work() -> tuple[tuple[list, list], str]:
            edits = versions.compare(old, new)
            return versions.marked(old.prompt, edits), versions.describe(old.prompt, edits)

        def done(result: tuple[tuple[list, list], str]) -> None:
            if self.task is task:
                self.task = None
                self._show(*result)

        def failed(error: Exception) -> None:
            if self.task is task:
                self.reset()
                known = isinstance(error, TextTooLargeError)
                message = str(error) if known else "Não foi possível comparar."
                self.status.show_message(message, "error")

        self.button.setEnabled(False)
        self.status.show_message("Comparando…", "busy")
        self.task = task = self.ctx.run_async(asyncio.to_thread(work), done, failed)

    def _show(self, sides: tuple[list, list], words: str) -> None:
        self.button.setEnabled(True)
        self.status.clear()
        palette = theme.current()
        for box, parts, color in (
            (self.before, sides[0], palette.danger),
            (self.after, sides[1], palette.accent),
        ):
            changed = QTextCharFormat()
            changed.setBackground(QColor(color))
            changed.setForeground(QColor(palette.accent_text))
            changed.setFontStrikeOut(box is self.before)
            changed.setFontUnderline(box is self.after)
            box.clear()
            cursor = QTextCursor(box.document())
            cursor.beginEditBlock()
            for text, is_changed in parts:
                cursor.insertText(text, changed if is_changed else QTextCharFormat())
            cursor.endEditBlock()
        self.words.setPlainText(words)
        self.result.show()

    def stop(self) -> None:
        task, self.task = self.task, None
        if task is not None and not task.get_loop().is_closed():
            task.cancel()


class PromptAssistantPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)

        source = Card("O que você quer")
        self.request = QPlainTextEdit()
        self.request.setPlaceholderText(
            "Ex.: quero que a IA revise meu README e sugira o que falta para quem vai instalar"
        )
        self.request.setTabChangesFocus(True)
        self.request.setMinimumHeight(140)
        source.body.addWidget(self.request)
        self.target = QComboBox()
        for value, (label, _) in logic.TARGETS.items():
            self.target.addItem(label, value)
        self.language = QComboBox()
        for value, (label, _) in logic.LANGUAGES.items():
            self.language.addItem(label, value)
        source.body.addLayout(row(muted("Destino"), self.target, muted("Idioma"), self.language))
        self.ai = AIPanel(ctx, PRIVACY, "Criar prompt", maskable=True)
        self.ai.run_button.clicked.connect(self.improve)
        source.body.addWidget(self.ai)
        self.request.textChanged.connect(self.ai.withdraw)
        for combo in (self.target, self.language):
            combo.currentIndexChanged.connect(self.ai.withdraw)
        self.body.addWidget(source)

        result = Card("Prompt")
        self.output = QPlainTextEdit()
        self.output.setPlaceholderText("O prompt aparece aqui (você pode ajustar antes de copiar).")
        self.output.setMinimumHeight(240)
        result.body.addWidget(self.output)
        self.output.setAccessibleName("Prompt")
        self.output.textChanged.connect(self.ai.withdraw)
        self.copy_button = button("Copiar prompt")
        self.copy_button.clicked.connect(self.copy)
        self.restart_button = button("Começar de novo")
        self.restart_button.clicked.connect(self.start_over)
        result.body.addLayout(row(self.copy_button, self.restart_button))
        self.alerts = StatusLabel()
        self.notes = muted("")
        self.notes.hide()
        for label in (self.alerts, self.notes):
            label.setTextFormat(Qt.TextFormat.PlainText)
            result.body.addWidget(label)
        self.body.addWidget(result)
        self.body.addWidget(self._build_adjust())
        self.body.addWidget(self._build_versions())
        self.comparison = Comparison(ctx)
        self.body.addWidget(self.comparison)
        self.body.addStretch(1)
        self._current: Version | None = None
        self._total, self._replies = Usage(), 0
        self._clear()

    def _build_adjust(self) -> Card:
        card = Card("Ajustar")
        card.body.addWidget(
            muted("Vale para o prompt que está na caixa acima, com o que você mudou à mão.")
        )
        self.questions = Questions(self.ai.withdraw)
        card.body.addWidget(self.questions)
        self.adjustment = QPlainTextEdit()
        self.adjustment.setPlaceholderText("Ex.: mais curto; troque o tom para formal")
        self.adjustment.setAccessibleName("O que ajustar")
        self.adjustment.setTabChangesFocus(True)
        self.adjustment.setMinimumHeight(70)
        self.adjustment.setMaximumHeight(110)
        self.adjustment.textChanged.connect(self.ai.withdraw)
        card.body.addWidget(self.adjustment)
        self.adjust_button = button("Ajustar prompt", icon="sparkles")
        self.adjust_button.clicked.connect(self.adjust)
        card.body.addLayout(row(self.adjust_button))
        self.ai.cancel_button.clicked.connect(lambda: self.adjust_button.setEnabled(True))
        self.total = muted("")
        self.total.hide()
        card.body.addWidget(self.total)
        return card

    def _build_versions(self) -> Card:
        self.versions_card = Card("Versões")
        self.versions_card.body.addWidget(
            muted(
                "Escolha uma para voltar a ela: nada é enviado e as outras continuam aqui. "
                "Elas somem quando o programa é fechado."
            )
        )
        self.versions = QListWidget()
        self.versions.setAccessibleName("Versões do prompt")
        self.versions.setMinimumHeight(110)
        self.versions.setMaximumHeight(190)
        self.versions.currentItemChanged.connect(self._picked)
        self.versions_card.body.addWidget(self.versions)
        self.dropped = muted("")
        self.versions_card.body.addWidget(self.dropped)
        return self.versions_card

    def apply_params(self, params: dict[str, Any]) -> None:
        """Só preenche os campos: o envio continua dependendo do clique."""
        if isinstance(params.get("pedido"), str):
            self.request.setPlainText(params["pedido"])
        for combo, key in ((self.target, "destino"), (self.language, "idioma")):
            index = combo.findData(params.get(key))
            if index >= 0:
                combo.setCurrentIndex(index)

    # -- pedidos ---------------------------------------------------------------
    def improve(self) -> None:
        """Mostra o que sairia; quem envia é o Enviar agora."""
        text = self.request.toPlainText()
        self._propose(
            lambda: logic.build_request(text, *self._options(), personal=self.ai.mask_personal),
            text,
        )

    def adjust(self) -> None:
        """Mostra o pedido de ajuste do prompt da caixa. O editado à mão vira versão antes."""
        if self._running():
            return
        self._keep_edit()
        current = self._current.prompt if self._current else ""
        text, answers = self.adjustment.toPlainText(), self.questions.answers()
        given = [f"{question} {answer}" for question, answer in answers if answer.strip()]
        self._propose(
            lambda: logic.build_refinement(
                current, text, answers, *self._options(), personal=self.ai.mask_personal
            ),
            "\n".join(filter(None, (text.strip(), *given))),
        )
        self._reveal(self.ai)

    def _options(self) -> tuple[str, str]:
        return self.target.currentData(), self.language.currentData()

    def _running(self) -> bool:
        return not self.ai.cancel_button.isHidden()

    def _propose(self, build: Callable[[], logic.Request], label: str) -> None:
        if self._running():
            return
        try:
            request = build()
            require_key(self.ctx.ai)
        except (logic.PromptError, AIError) as error:
            self.ai.withdraw()
            self.ai.status.show_message(str(error), "error")
            return
        model = self.ctx.ai_model

        async def send() -> logic.Improved:
            self.adjust_button.setEnabled(False)
            return await logic.improve(self.ctx.ai, model, request)

        self.ai.propose(
            request.sending(),
            send,
            lambda result: self._done(request, label, result),
            self._failed,
            model=model,
        )

    def _done(self, request: logic.Request, label: str, result: logic.Improved) -> None:
        self.adjust_button.setEnabled(True)
        self._spent(result.usage)
        self.ai.show_usage(result.usage, result.model)
        if result.unchanged:
            message = "Nada mudou: a IA devolveu o mesmo prompt. Nenhuma versão foi criada."
            self.ai.status.show_message(message, "warn")
            return
        self._keep_edit()  # o que foi editado durante a espera
        version = self.history.add(result.prompt, label, AI)
        self._results[version.number] = result
        if request.adjustment is not None:
            self.adjustment.clear()
            self.questions.forget()
        self._show(version)
        self.ai.status.show_message(f"Versão {version.number} pronta. Confira antes de usar.", "ok")
        self._reveal(self.output)

    def _failed(self, error: Exception) -> None:
        """As versões, o ajuste e as respostas ficam como estavam."""
        self.adjust_button.setEnabled(True)
        if isinstance(error, AIResponseError):  # recusada, mas cobrada
            self._spent(error.usage)

    def _spent(self, usage: Usage) -> None:
        self._total += usage
        self._replies += 1
        tokens = f"{self._total.total_tokens:,}".replace(",", ".")
        replies = "1 resposta" if self._replies == 1 else f"{self._replies} respostas"
        self.total.setText(
            f"Total desde que a tela abriu: {tokens} tokens em {replies}. "
            "Pedidos cancelados podem ter sido cobrados e não entram na conta."
        )
        self.total.show()

    def _reveal(self, widget: QWidget) -> None:
        """Rola a tela até ``widget``: o ajuste fica longe da prévia."""
        parent = self.parentWidget()
        while parent is not None and not isinstance(parent, QScrollArea):
            parent = parent.parentWidget()
        if parent is not None:
            QTimer.singleShot(0, widget, lambda: parent.ensureWidgetVisible(widget))

    # -- versões ---------------------------------------------------------------
    def _keep_edit(self, keep: int | None = None) -> None:
        """Guarda como versão o texto mudado à mão, para nada se perder."""
        text = self.output.toPlainText()
        if text == self._shown or not text.strip():
            return
        previous = self._results.get(self._current.number) if self._current else None
        self._current = self.history.add(text, "", EDITED, keep=keep)
        self._shown = text
        if previous is not None:  # as perguntas ainda valem; os avisos eram da outra versão
            result = logic.Improved(text, questions=previous.questions)
            self._results[self._current.number] = result
        self._show_result()
        self._refresh()

    def _show(self, version: Version) -> None:
        self._current = version
        self.output.setPlainText(version.prompt)
        self._shown = self.output.toPlainText()  # a caixa troca alguns espaços especiais
        self._show_result()
        self._refresh()

    def _show_result(self) -> None:
        result = self._results.get(self._current.number) if self._current else None
        result = result or logic.Improved("")
        self.alerts.show_message("\n".join(result.warnings), "warn")
        self.alerts.setVisible(bool(result.warnings))
        prompt = self._current.prompt if self._current else ""
        notes = logic.render_notes(logic.Improved(prompt, result.changes))
        self.notes.setText(notes)
        self.notes.setVisible(bool(notes))
        self.questions.show_questions(result.questions)

    def _picked(self, item: QListWidgetItem | None) -> None:
        if item is None:
            return
        version = self.history.get(item.data(Qt.ItemDataRole.UserRole))
        if self._current is None or version.number != self._current.number:
            self._keep_edit(keep=version.number)
            self._show(version)

    def _refresh(self) -> None:
        """Acerta a lista sem refazê-la: isto roda também durante a escolha de um item."""
        items = {version.number: version for version in self.history.items}
        self.versions.blockSignals(True)
        for index in reversed(range(self.versions.count())):
            number = self.versions.item(index).data(Qt.ItemDataRole.UserRole)
            if items.pop(number, None) is None:
                self.versions.takeItem(index)
                self._results.pop(number, None)
        for version in items.values():
            item = QListWidgetItem(_title(version))
            item.setData(Qt.ItemDataRole.UserRole, version.number)
            self.versions.addItem(item)
        for index in range(self.versions.count()):
            item = self.versions.item(index)
            if self._current and item.data(Qt.ItemDataRole.UserRole) == self._current.number:
                self.versions.setCurrentItem(item)
        self.versions.blockSignals(False)
        gone = self.history.dropped
        self.dropped.setText(f"Só as {MAX_VERSIONS} últimas ficam. Já saíram: {gone}.")
        self.dropped.setVisible(bool(gone))
        self.versions_card.setVisible(bool(self.history.items))
        self.comparison.set_versions(self.history.items, self._current)

    def start_over(self) -> None:
        if (self.history.items or self.output.toPlainText().strip()) and not confirm(
            self,
            "Começar de novo?",
            "O prompt e todas as versões serão apagados. Não dá para desfazer.",
            "Apagar e começar",
        ):
            return
        self.ai.cancel()
        self.ai.withdraw()
        self._clear()

    def _clear(self) -> None:
        self.history = History()
        self._results: dict[int, logic.Improved] = {}
        self._current = None
        self.adjust_button.setEnabled(True)
        self.adjustment.clear()
        self.questions.forget()
        self.output.clear()
        self._shown = ""
        self._show_result()
        self._refresh()

    def copy(self) -> None:
        if self.output.toPlainText():
            QGuiApplication.clipboard().setText(self.output.toPlainText())
            self.ai.status.show_message("Copiado.", "ok")

    def shutdown(self) -> None:
        self.ai.shutdown()
        self.comparison.stop()


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    from .cli import deepseek_client

    context = StandaloneContext("prompt_assistant", ai=deepseek_client())
    raise SystemExit(run_page(PromptAssistantPage, context, title="Assistente de prompt"))
