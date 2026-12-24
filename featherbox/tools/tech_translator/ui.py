"""Tela do tradutor técnico."""

from __future__ import annotations

from collections.abc import Coroutine, Sequence
from dataclasses import dataclass, field
from typing import Any

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QCheckBox, QComboBox, QLineEdit, QPlainTextEdit

from featherbox_kit.ai import Usage
from featherbox_kit.data import JsonData, MemoryData
from featherbox_kit.files import FileError
from featherbox_kit.qt import dialogs
from featherbox_kit.qt.ai_panel import AIPanel
from featherbox_kit.qt.widgets import Card, StatusLabel, ToolPage, button, muted, row

from . import glossary, logic

PRIVACY = (
    "“Revisar envio” mostra o texto exato, e só “Enviar agora” o manda para a DeepSeek, fora deste "
    "computador, com o contexto e os termos do glossário que aparecem nele. Código, links e "
    "variáveis são trocados por marcadores; o que não voltar como estava é avisado."
)


def _storage(data: Any) -> str:
    """Onde o glossário fica: só o Featherbox cifra."""
    if isinstance(data, JsonData):
        return "O glossário salvo fica no arquivo de dados que você escolheu, sem cifrar."
    if isinstance(data, MemoryData):
        return "Aqui o glossário salvo só dura até fechar a janela."
    return "O glossário salvo fica cifrado neste computador, nos dados desta ferramenta."


def _box(name: str, height: int, placeholder: str = "") -> QPlainTextEdit:
    box = QPlainTextEdit()
    box.setAccessibleName(name)
    box.setPlaceholderText(placeholder)
    box.setTabChangesFocus(True)
    box.setMinimumHeight(height)
    return box


@dataclass
class _Run:
    """Uma tradução e o que já chegou dela, que não precisa ser pago de novo."""

    job: logic.Job
    received: dict[int, logic.Block] = field(default_factory=dict)
    usage: Usage = Usage()
    partial: Usage = Usage()  # com os blocos do envio em andamento
    model: str = ""


class TechTranslatorPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.current: _Run | None = None  # a tradução que está na tela
        self.running: _Run | None = None
        self._text = ""  # a tradução exata; a caixa troca alguns espaços especiais
        self._shown = ""  # como ela ficou na caixa: diferente disso, a pessoa editou
        self._saved_lines = ""
        self.body.addWidget(self._build_source())
        self.body.addWidget(self._build_result())
        self.body.addStretch(1)
        self._load_glossary()
        self._unsubscribe = ctx.data_restored.subscribe(self._data_restored)

    # --- Montagem ---

    def _build_source(self) -> Card:
        card = Card("Texto original")
        self.direction = QComboBox()
        self.direction.setAccessibleName("Sentido da tradução")
        for value, (label, _) in logic.DIRECTIONS.items():
            self.direction.addItem(label, value)
        self.detected = muted("")
        self.detected.hide()
        self.text = _box(
            "Texto original", 180, "Cole aqui documentação, mensagem de commit, issue…"
        )
        self.context = QLineEdit()
        self.context.setAccessibleName("Contexto")
        self.context.setPlaceholderText("Contexto (opcional): API de pagamentos de uma loja")
        self.context.setMaxLength(logic.MAX_CONTEXT_CHARS)
        self.comments = QCheckBox("Traduzir comentários do código")
        self.comments.setToolTip(
            "Só dos blocos entre cercas (```). Os comentários passam a ser enviados; o resto do "
            "código, não."
        )
        self.ai = AIPanel(self.ctx, PRIVACY, "Revisar envio", maskable=True)
        self.ai.run_button.clicked.connect(self.review)
        self.ai.mask_changed.connect(self.detected.hide)
        self.ai.cancel_button.clicked.connect(self._cancelled)
        card.body.addLayout(row(self.direction))
        card.body.addWidget(self.detected)
        for widget in (self.text, self.context, self.comments):
            card.body.addWidget(widget)
        self._build_glossary(card)
        card.body.addWidget(self.ai)
        self.direction.currentIndexChanged.connect(self._input_changed)
        self.text.textChanged.connect(self._input_changed)
        self.context.textChanged.connect(self._input_changed)
        self.comments.toggled.connect(self._input_changed)
        self.terms.textChanged.connect(self._input_changed)
        return card

    def _build_glossary(self, card: Card) -> None:
        self.glossary_button = button("")
        self.glossary_button.clicked.connect(
            lambda: self._show_glossary(self.glossary_box.isHidden())
        )
        self.glossary_box = inner = Card()
        self.terms = _box("Glossário", 110, "fila = queue\npedido de compra = purchase order")
        self.save_terms = button("Salvar glossário", icon="save")
        self.save_terms.clicked.connect(self.save_glossary)
        self.delete_terms = button("Apagar glossário", "danger")
        self.delete_terms.clicked.connect(self.delete_glossary)
        inner.body.addWidget(
            muted(
                "Um termo por linha, português = inglês. Vale nos dois sentidos e já é usado sem "
                "salvar. Termo que não aparecer na tradução gera aviso."
            )
        )
        inner.body.addWidget(self.terms)
        inner.body.addLayout(row(self.save_terms, self.delete_terms))
        inner.body.addWidget(muted(_storage(self.ctx.data)))
        self.glossary_status = StatusLabel()
        inner.body.addWidget(self.glossary_status)
        card.body.addLayout(row(self.glossary_button))
        card.body.addWidget(inner)
        self._show_glossary(False)

    def _build_result(self) -> Card:
        card = Card("Tradução")
        self.result_status = StatusLabel()
        self.warnings = _box("Avisos da tradução", 60)
        self.warnings.setReadOnly(True)
        self.warnings.hide()
        self.output = _box(
            "Tradução", 220, "A tradução aparece aqui (você pode ajustar antes de usar)."
        )
        self.output.textChanged.connect(self.ai.withdraw)
        self.copy_button = button("Copiar")
        self.copy_button.clicked.connect(self.copy)
        self.retry_button = button("Refazer o que faltou", icon="refresh")
        self.retry_button.clicked.connect(self.retry)
        self.retry_button.hide()
        for widget in (self.result_status, self.warnings, self.output):
            card.body.addWidget(widget)
        card.body.addLayout(row(self.copy_button, self.retry_button))
        return card

    def apply_params(self, params: dict[str, Any]) -> None:
        """Só preenche os campos: o envio continua dependendo do clique."""
        if isinstance(params.get("texto"), str):
            self.text.setPlainText(params["texto"])
        index = self.direction.findData(params.get("direcao"))
        if index >= 0:
            self.direction.setCurrentIndex(index)

    def _input_changed(self) -> None:
        self.ai.withdraw()
        self.detected.hide()

    # --- Envio ---

    @property
    def edited(self) -> bool:
        return self.output.toPlainText() != self._shown

    def _keeps_edits(self) -> bool:
        """Pergunta antes de um envio cujo resultado tomaria o lugar do que a pessoa escreveu."""
        return self.edited and not dialogs.confirm(
            self,
            "Trocar a tradução editada?",
            "Quando a resposta chegar, o que você mudou à mão na tradução será perdido.",
            "Continuar",
        )

    def review(self) -> None:
        """Mostra o que sairia. As mensagens da prévia são as mesmas que vão, sem montar de novo."""
        if self.running is not None:
            return
        try:
            job = logic.prepare(
                self.text.toPlainText(),
                self.direction.currentData(),
                self.context.text(),
                terms=glossary.parse_lines(self.terms.toPlainText()),
                comments=self.comments.isChecked(),
                personal=self.ai.mask_personal,
            )
        except (logic.TranslationError, glossary.GlossaryError) as error:
            self.ai.status.show_message(str(error), "error")
            return
        if self._keeps_edits():
            return
        self._propose(_Run(job))
        if self.direction.currentData() == "auto" and job.direction != "auto":
            label = logic.DIRECTIONS[job.direction][0]
            self.detected.setText(f"Idioma detectado: {label}. Se não for, escolha o sentido.")
            self.detected.show()

    def retry(self) -> None:
        """Nova prévia, só com os blocos que faltam da tradução que está na tela."""
        run = self.current
        if run is None or self.running is not None:
            return
        if run.job.personal != self.ai.mask_personal:
            self.result_status.show_message(
                "A máscara de dados pessoais mudou depois desta tradução. Volte a caixa para como "
                "estava, ou traduza tudo de novo.",
                "warn",
            )
            return
        if not self._keeps_edits():
            self._propose(_Run(run.job, dict(run.received), run.usage, model=run.model))

    def _propose(self, run: _Run) -> None:
        def send() -> Coroutine[Any, Any, logic.Translation]:
            self.running = run
            self._set_busy(True)
            return logic.translate(
                self.ctx.ai,
                self.ctx.ai_model,
                run.job,
                dict(run.received),
                on_start=self._progress,
                on_block=arrived,
            )

        def arrived(index: int, block: logic.Block, usage: Usage) -> None:
            run.received[index] = block
            run.partial += usage

        run.partial = run.usage
        self.ai.propose(
            logic.preview(run.job, run.received),
            send,
            lambda result: self._done(run, result),
            self._failed,
            model=self.ctx.ai_model,
        )

    def _progress(self, number: int, total: int) -> None:
        if total > 1:
            self.ai.show_progress(number, total)

    def _set_busy(self, busy: bool) -> None:
        self.output.setReadOnly(busy)
        self.retry_button.setEnabled(not busy)

    def _done(self, run: _Run, result: logic.Translation) -> None:
        run.usage += result.usage
        run.model = result.model or run.model
        self._finish(run, result)

    def _failed(self, error: Exception) -> None:
        """Nada chegou, e o painel já disse por quê: a tradução anterior continua na tela."""
        self.running = None
        self._set_busy(False)

    def _cancelled(self) -> None:
        run, self.running = self.running, None
        if run is None:
            return
        self._set_busy(False)
        before = len(self.current.received) if self.current and self.current.job is run.job else 0
        if len(run.received) > before:
            run.usage = run.partial
            self._finish(run, logic.assemble(run.job, run.received))

    def _finish(self, run: _Run, result: logic.Translation) -> None:
        self.running, self.current = None, run
        self._set_busy(False)
        self._text = result.text
        self.output.setPlainText(result.text)
        self._shown = self.output.toPlainText()
        self.ai.show_usage(run.usage, run.model or self.ctx.ai_model)
        self._show_warnings(result.warnings)
        missing = sum(block.text is None for block in result.blocks)
        self.retry_button.setVisible(missing > 0)
        if missing:
            blocks = f"{missing} de {len(result.blocks)} blocos"
            self.result_status.show_message(
                f"Tradução parcial: falta traduzir {blocks}. O que falta está no original, entre "
                f"“{logic.UNTRANSLATED}” e “{logic.UNTRANSLATED_END}”.",
                "warn",
            )
        elif result.warnings:
            self.result_status.show_message(
                "Tradução pronta. Leia os avisos antes de usar.", "warn"
            )
        else:
            self.result_status.show_message("Tradução pronta.", "ok")

    def _show_warnings(self, warnings: Sequence[str]) -> None:
        self.warnings.setPlainText("\n".join(warnings))
        self.warnings.setFixedHeight(min(60 + 24 * len(warnings), 200))
        self.warnings.setVisible(bool(warnings))

    def copy(self) -> None:
        text = self.output.toPlainText() if self.edited else self._text
        if text:
            QGuiApplication.clipboard().setText(text)
            self.ai.status.show_message("Copiado.", "ok")

    # --- Glossário ---

    def _show_glossary(self, visible: bool) -> None:
        self.glossary_box.setVisible(visible)
        self.glossary_button.setText("Ocultar glossário" if visible else "Glossário")

    def _load_glossary(self) -> None:
        try:
            terms = glossary.load(self.ctx.data)
            ignored = glossary.unread(self.ctx.data, terms)
        except FileError as error:  # só com o arquivo de --dados
            self.glossary_status.show_message(str(error), "error")
            self._show_glossary(True)
            return
        self._saved_lines = glossary.to_lines(terms)
        self.terms.setPlainText(self._saved_lines)
        self.glossary_status.clear()
        if ignored:
            self.glossary_status.show_message(
                f"Itens do glossário salvo que não puderam ser usados: {ignored}. Salvar de novo "
                "os apaga.",
                "warn",
            )
            self._show_glossary(True)

    def _data_restored(self) -> None:
        """Os dados foram trocados por fora: o que estava sendo escrito não é jogado fora."""
        if self.terms.toPlainText() == self._saved_lines:
            self._load_glossary()
        else:
            self.glossary_status.show_message(
                "Os dados foram restaurados, mas o glossário tem mudanças não salvas e ficou como "
                "estava.",
                "warn",
            )

    def save_glossary(self) -> None:
        try:
            terms = glossary.parse_lines(self.terms.toPlainText())
            if not terms:
                self.glossary_status.show_message("Escreva um termo antes de salvar.", "warn")
                return
            glossary.store(self.ctx.data, terms)
        except (glossary.GlossaryError, FileError) as error:
            self.glossary_status.show_message(str(error), "error")
            return
        self._saved_lines = self.terms.toPlainText()
        self.ctx.confirm_change()
        count = "1 termo" if len(terms) == 1 else f"{len(terms)} termos"
        self.glossary_status.show_message(f"Glossário salvo: {count}.", "ok")

    def delete_glossary(self) -> None:
        if not dialogs.confirm(
            self, "Apagar o glossário?", "Todos os termos serão apagados.", "Apagar"
        ):
            return
        try:
            had_saved = self.ctx.data.get(glossary.KEY) is not None
            glossary.store(self.ctx.data, ())
        except FileError as error:
            self.glossary_status.show_message(str(error), "error")
            return
        self._saved_lines = ""
        self.terms.clear()
        if had_saved:
            self.ctx.confirm_change()
        self.glossary_status.show_message("Glossário apagado.", "ok")

    def shutdown(self) -> None:
        self._unsubscribe()
        self.ai.shutdown()


if __name__ == "__main__":
    import argparse

    from featherbox_kit.qt.host import StandaloneContext, run_page

    from .cli import deepseek_client

    parser = argparse.ArgumentParser(description="Abre o tradutor técnico em uma janela própria.")
    parser.add_argument(
        "--dados",
        metavar="ARQUIVO.json",
        help="guarda o glossário neste arquivo, que NÃO é cifrado; sem ele, some ao fechar",
    )
    path = parser.parse_args().dados
    context = StandaloneContext(
        "tech_translator", ai=deepseek_client(), data=JsonData(path) if path else None
    )
    raise SystemExit(run_page(TechTranslatorPage, context, title="Tradutor técnico PT↔EN"))
