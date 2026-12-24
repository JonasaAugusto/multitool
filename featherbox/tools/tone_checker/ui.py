"""Tela do verificador de tom."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QEvent, QObject
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QLineEdit, QPlainTextEdit

from featherbox_kit.data import JsonData, MemoryData
from featherbox_kit.files import FileError
from featherbox_kit.qt.ai_panel import AIPanel
from featherbox_kit.qt.widgets import Card, StatusLabel, ToolPage, button, muted, row

from . import logic

PRIVACY = (
    "Os botões mostram antes o texto exato que vai sair deste computador. A mensagem e o contexto "
    "só são enviados à API da DeepSeek depois do “Enviar agora”; as amostras de estilo, só ao "
    "reescrever."
)
LIMITS = (
    "Gerado por IA. A conferência automática compara números, datas, links, nomes, negações e uma "
    "lista de condições e compromissos; outra mudança pode passar sem aviso. Compare com o "
    "original antes de usar. Em contrato, cobrança ou processo, isto não substitui orientação "
    "profissional."
)
_STYLE_KEY = "estilo"
_LEVELS = {"ok": "ok", "agressivo": "error", "confuso": "warn"}


def _protection(data: Any) -> str:
    """Como o estilo fica guardado: só o Featherbox cifra."""
    if isinstance(data, JsonData):
        return "sem cifrar, no arquivo de dados"
    return "até fechar a janela" if isinstance(data, MemoryData) else "cifradas"


def _box(placeholder: str, height: int) -> QPlainTextEdit:
    box = QPlainTextEdit()
    box.setPlaceholderText(placeholder)
    box.setTabChangesFocus(True)
    box.setMinimumHeight(height)
    return box


@dataclass
class _Version:
    request: logic.Request
    result: logic.Review
    text: str  # como a pessoa deixou na caixa


class ToneCheckerPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)

        source = Card("Mensagem")
        self.message = _box("Cole aqui o e-mail ou a mensagem antes de enviar", 140)
        self.context = QLineEdit()
        self.context.setPlaceholderText("Para quem é / qual a situação (opcional)")
        source.body.addWidget(self.message)
        source.body.addWidget(self.context)
        self.body.addWidget(source)

        style = Card("Seu estilo (opcional)")
        style.body.addWidget(
            muted(
                "Cole mensagens suas para a reescrita imitar. Só ficam guardadas "
                f"({_protection(ctx.data)}) se você clicar em “Salvar meu estilo”."
            )
        )
        self.style_box = _box("Exemplos de como você costuma escrever", 90)
        save_style = button("Salvar meu estilo", icon="save")
        save_style.clicked.connect(self.save_style)
        forget = button("Esquecer", "danger")
        forget.clicked.connect(self.forget_style)
        style.body.addWidget(self.style_box)
        style.body.addLayout(row(save_style, forget))
        self.style_status = StatusLabel()
        style.body.addWidget(self.style_status)
        try:
            saved = ctx.data.get(_STYLE_KEY, "")
            self.style_box.setPlainText(saved if isinstance(saved, str) else "")
        except FileError as error:  # só com o arquivo de --dados
            self.style_status.show_message(str(error), "error")
        self.body.addWidget(style)

        actions = Card()
        self.check_button = button("Verificar tom")
        self.check_button.clicked.connect(lambda: self.run(False))
        self.ai = AIPanel(ctx, PRIVACY, "Reescrever no meu estilo", maskable=True)
        self.status = self.ai.status
        self.ai.run_button.clicked.connect(lambda: self.run(True))
        self.ai.run_button.installEventFilter(self)
        for field in (self.message, self.context, self.style_box):
            field.textChanged.connect(self.ai.withdraw)
        actions.body.addLayout(row(self.check_button))
        actions.body.addWidget(self.ai)
        self.body.addWidget(actions)

        self.versions: list[_Version] = []  # só enquanto a tela está aberta
        self.current = 0
        self.result_card = Card("Resultado")
        self.back_button = button("Voltar à versão anterior")
        self.back_button.clicked.connect(lambda: self.open_version(self.current - 1))
        self.next_button = button("Ir para a versão seguinte")
        self.next_button.clicked.connect(lambda: self.open_version(self.current + 1))
        self.version_label = muted("")
        self.verdict = StatusLabel()
        self.analysis = muted("")
        self.original_title = muted("Sua mensagem original, para comparar:")
        self.original = _box("", 110)
        self.original.setReadOnly(True)
        self.original.setAccessibleName("Mensagem original")
        self.alerts = StatusLabel()
        self.words = muted("")
        self.editor_title = muted("")
        self.editor = _box("", 160)
        self.editor.setAccessibleName("Texto para ajustar e copiar")
        copy = button("Copiar texto")
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.editor.toPlainText()))
        for widget in (
            self.verdict,
            self.analysis,
            self.original_title,
            self.original,
            self.alerts,
            self.words,
            self.editor_title,
            self.editor,
            muted(LIMITS),
        ):
            self.result_card.body.addWidget(widget)
        self.result_card.body.addLayout(row(copy))
        self.result_card.body.addWidget(self.version_label)
        self.result_card.body.addLayout(row(self.back_button, self.next_button))
        self.result_card.hide()
        self.body.addWidget(self.result_card)
        self.body.addStretch(1)

    def apply_params(self, params: dict[str, Any]) -> None:
        if isinstance(params.get("texto"), str):
            self.message.setPlainText(params["texto"])
        if isinstance(params.get("contexto"), str):
            self.context.setText(params["contexto"])

    def save_style(self) -> None:
        text = self.style_box.toPlainText().strip()
        if not text:
            self.style_status.show_message("Cole algum exemplo antes de salvar.", "warn")
            return
        if len(text) > logic.MAX_STYLE_CHARS:
            self.style_status.show_message(
                f"Máximo de {logic.MAX_STYLE_CHARS} caracteres.", "error"
            )
            return
        try:
            self.ctx.data.set(_STYLE_KEY, text)
        except FileError as error:
            self.style_status.show_message(str(error), "error")
            return
        self.ctx.confirm_change()
        self.style_status.show_message("Estilo salvo.", "ok")

    def forget_style(self) -> None:
        try:
            had_saved = self.ctx.data.get(_STYLE_KEY) is not None
            self.ctx.data.delete(_STYLE_KEY)
        except FileError as error:
            self.style_status.show_message(str(error), "error")
            return
        self.style_box.clear()
        if had_saved:
            self.ctx.confirm_change()
        self.style_status.show_message("Estilo apagado.", "ok")

    def run(self, rewrite: bool) -> None:
        """Mostra o que sairia. Quem envia é o “Enviar agora” do painel."""
        if not self.ai.run_button.isEnabled():
            return
        try:
            request = logic.prepare(
                self.message.toPlainText(),
                context=self.context.text(),
                style=self.style_box.toPlainText(),
                rewrite=rewrite,
                personal=self.ai.mask_personal,
            )
        except logic.InputError as error:
            self.status.show_message(str(error), "error")
            return
        self.ai.propose(
            request.sending(),
            lambda: logic.review(self.ctx.ai, self.ctx.ai_model, request),
            lambda result: self._show(request, result),
            model=self.ctx.ai_model,
        )

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        # O painel bloqueia só o botão dele, com a prévia aberta ou o pedido em andamento.
        if watched is self.ai.run_button and event.type() == QEvent.Type.EnabledChange:
            self.check_button.setEnabled(watched.isEnabled())
        return super().eventFilter(watched, event)

    def shutdown(self) -> None:
        self.ai.shutdown()

    def _show(self, request: logic.Request, result: logic.Review) -> None:
        self.ai.show_usage(result.usage, result.model)
        self._keep_edits()
        self.versions.append(_Version(request, result, result.text))
        self._display(len(self.versions) - 1)
        if result.alerts:
            self.status.show_message("Concluído, com avisos para conferir no resultado.", "warn")
        else:
            self.status.show_message("Concluído.", "ok")

    def _keep_edits(self) -> None:
        if self.versions:
            self.versions[self.current].text = self.editor.toPlainText()

    def open_version(self, index: int) -> None:
        """Mostra outra resposta já recebida, com o texto como a pessoa o deixou."""
        if 0 <= index < len(self.versions):
            self._keep_edits()
            self._display(index)

    def _display(self, index: int) -> None:
        self.current = index
        version = self.versions[index]
        request, result = version.request, version.result
        self.verdict.show_message(logic.TONES[result.tone], _LEVELS[result.tone])
        self.analysis.setText(logic.render_analysis(result))
        self.editor_title.setText(
            "Reescrita (ajuste à vontade antes de usar):"
            if result.rewritten
            else "Sua mensagem original (ajuste à vontade antes de usar):"
        )
        self.editor.setPlainText(version.text)
        self.original.setPlainText(request.original)
        self.original_title.setVisible(result.rewritten)
        self.original.setVisible(result.rewritten)
        self.alerts.show_message(
            f"Confira antes de usar:\n{logic.render_alerts(result)}" if result.alerts else "",
            "warn",
        )
        words = logic.render_words(result)
        self.words.setText(words)
        self.words.setVisible(bool(words))
        count = len(self.versions)
        self.version_label.setText(
            f"Versão {index + 1} de {count}. Todas, com as suas edições, somem ao fechar a tela."
        )
        self.version_label.setVisible(count > 1)
        self.back_button.setVisible(count > 1)
        self.next_button.setVisible(count > 1)
        self.back_button.setEnabled(index > 0)
        self.next_button.setEnabled(index < count - 1)
        self.result_card.show()


if __name__ == "__main__":
    import argparse

    from featherbox_kit.qt.host import StandaloneContext, run_page

    from .cli import deepseek_client

    parser = argparse.ArgumentParser(description="Abre o verificador de tom em uma janela própria.")
    parser.add_argument(
        "--dados",
        metavar="ARQUIVO.json",
        help="guarda o seu estilo neste arquivo, que NÃO é cifrado; sem ele, some ao fechar",
    )
    path = parser.parse_args().dados
    context = StandaloneContext(
        "tone_checker", ai=deepseek_client(), data=JsonData(path) if path else None
    )
    raise SystemExit(run_page(ToneCheckerPage, context, title="Verificador de tom"))
