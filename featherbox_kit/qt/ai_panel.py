"""Painel de IA das ferramentas: aviso de privacidade, enviar, cancelar, andamento e tokens.

Uso típico na tela::

    self.ai = AIPanel(ctx, PRIVACY, "Explicar")
    self.ai.run_button.clicked.connect(self.explain)

    def explain(self):
        return self.ai.start(lambda: logic.explain(self.ctx.ai, self.ctx.ai_model, x), self._show)

    def shutdown(self):
        self.ai.shutdown()

Com prévia, o botão da ação só mostra o que sairia; quem envia é o "Enviar agora"::

    protected = protect(self.text.toPlainText())
    messages = logic.messages(protected.text)
    self.ai.propose(
        sending([messages], [protected]),
        lambda: logic.ask(self.ctx.ai, self.ctx.ai_model, messages),  # as mesmas mensagens
        self._show,
    )

O pedido usa as listas já montadas, nunca a tela de novo. Ligue ``withdraw`` a toda mudança da
entrada (texto, arquivo, opção), para a prévia nunca ficar velha.

Com ``maskable=True`` há a caixa que libera os dados pessoais: ``protect(text,
personal=self.ai.mask_personal)``. Trocar essa caixa fecha a prévia.

Em lote, chame ``show_progress`` antes de cada pedido.

O painel nunca envia nada sozinho e não conhece o fornecedor: quem o cria escreve os textos.
"""

from __future__ import annotations

import asyncio
import logging
import traceback
import unicodedata
from collections.abc import Callable, Coroutine, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QCheckBox, QPlainTextEdit, QVBoxLayout, QWidget

from ..ai import AIError, AIResponseError, Usage
from ..ai_cost import describe
from .widgets import StatusLabel, button, muted, row

if TYPE_CHECKING:
    from ..outgoing import Sending

_log = logging.getLogger(__name__)

LIMITS = (
    "Nomes de pessoas e endereços não são reconhecidos: se houver algum, ele aparece abaixo e "
    "será enviado. Leia o texto antes de enviar."
)
# Tipo do marcador: singular, plural e se é feminino. Outro tipo aparece com o próprio nome.
_KINDS = {
    "EMAIL": ("e-mail", "e-mails", False),
    "CPF": ("CPF", "CPFs", False),
    "CNPJ": ("CNPJ", "CNPJs", False),
    "TELEFONE": ("telefone", "telefones", False),
    "CEP": ("CEP", "CEPs", False),
    "CARTAO": ("cartão", "cartões", False),
    "PIX": ("chave Pix", "chaves Pix", True),
    "SENHA": ("senha", "senhas", True),
    "CHAVE": ("chave de acesso", "chaves de acesso", True),
    "TOKEN": ("token", "tokens", False),
}


def _number(value: int) -> str:
    return f"{value:,}".replace(",", ".")


def _masked(counts: Mapping[str, int]) -> str:
    names, feminine = [], True
    for kind, count in counts.items():
        singular, plural, is_feminine = _KINDS.get(kind, (kind, kind, False))
        names.append(f"{_number(count)} {singular if count == 1 else plural}")
        feminine = feminine and is_feminine
    if not names:
        return "Nada foi trocado por marcadores."
    subject = " e ".join(filter(None, (", ".join(names[:-1]), names[-1])))
    verb = "trocada" if feminine else "trocado"
    if sum(counts.values()) == 1:
        return f"{subject} foi {verb} por um marcador."
    return f"{subject} foram {verb}s por marcadores."


def _hidden_characters(text: str) -> int:
    """Os que a caixa não mostra, menos o que une emojis."""
    return sum(unicodedata.category(char) == "Cf" and char != "\u200d" for char in text)


def _read_only(name: str, height: int) -> QPlainTextEdit:
    box = QPlainTextEdit()
    box.setReadOnly(True)
    box.setTabChangesFocus(True)
    box.setAccessibleName(name)
    box.setMinimumHeight(height)
    return box


@dataclass(frozen=True)
class _Proposal:
    factory: Callable[[], Coroutine[Any, Any, Any]]
    on_done: Callable[[Any], None]
    on_error: Callable[[Exception], None] | None
    waiting: str
    model: str | None


class AIPanel(QWidget):
    """``privacy`` diz o que sai do computador e para onde; ``action`` é o texto do botão.

    ``maskable`` mostra a caixa de máscara; só use se a ferramenta passa o texto por ``protect``.
    """

    mask_changed = Signal()

    def __init__(
        self,
        ctx: Any,
        privacy: str,
        action: str,
        icon: str = "sparkles",
        parent: QWidget | None = None,
        *,
        maskable: bool = False,
    ) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._task: asyncio.Task | None = None
        self._proposal: _Proposal | None = None
        self.run_button = button(action, "primary", icon)
        self.cancel_button = button("Cancelar")
        self.cancel_button.clicked.connect(self.cancel)
        self.cancel_button.hide()
        self.mask_box = QCheckBox("Mascarar dados pessoais (senhas reconhecidas, sempre)")
        self.mask_box.setAccessibleDescription(
            "Senhas, chaves e tokens reconhecidos são sempre mascarados."
        )
        self.mask_box.setChecked(True)
        self.mask_box.toggled.connect(self._mask_toggled)
        self.status = StatusLabel()
        self.usage = muted("")
        self.usage.hide()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        layout.addWidget(muted(privacy))
        layout.addWidget(self.mask_box)
        self.mask_box.setVisible(maskable)
        layout.addLayout(row(self.run_button, self.cancel_button))
        layout.addWidget(self._build_preview())
        layout.addWidget(self.status)
        layout.addWidget(self.usage)

    @property
    def mask_personal(self) -> bool:
        """Se os dados pessoais devem ser mascarados; os segredos sempre são."""
        return self.mask_box.isChecked()

    def _mask_toggled(self) -> None:
        self.withdraw()
        self.mask_changed.emit()

    def _build_preview(self) -> QWidget:
        self.summary = muted("")
        self.warning = StatusLabel()
        self.preview = _read_only("Texto que será enviado", 180)
        self.instructions_button = button("Ver instruções")
        self.instructions_button.clicked.connect(self._toggle_instructions)
        self.instructions = _read_only("Instruções que também serão enviadas", 120)
        self.send_button = button("Enviar agora", "primary")
        self.send_button.clicked.connect(self.send_now)
        self.back_button = button("Voltar")
        self.back_button.clicked.connect(self._go_back)
        for item in (self.send_button, self.back_button, self.instructions_button):
            item.setAutoDefault(False)  # numa janela de diálogo, Enter não envia
        self.preview_box = QWidget()
        layout = QVBoxLayout(self.preview_box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        for widget in (self.summary, self.warning, self.preview):
            layout.addWidget(widget)
        layout.addLayout(row(self.send_button, self.back_button, self.instructions_button))
        layout.addWidget(self.instructions)
        self.summary.hide()
        self.instructions.hide()
        self.preview_box.hide()
        return self.preview_box

    def propose(
        self,
        sending: Sending,
        coroutine_factory: Callable[[], Coroutine[Any, Any, Any]],
        on_done: Callable[[Any], None],
        on_error: Callable[[Exception], None] | None = None,
        *,
        model: str | None = None,
        waiting: str = "Enviando à DeepSeek…",
    ) -> None:
        """Mostra o que sairia do computador e espera o "Enviar agora". Não envia nada.

        Monte ``sending`` com as mesmas mensagens que ``coroutine_factory`` envia. Uma proposta nova
        toma o lugar da anterior; com um pedido em andamento, não faz nada. ``model`` só serve ao
        custo, que não aparece quando não se sabe o preço.
        """
        if self._task is not None:
            return
        self._proposal = _Proposal(coroutine_factory, on_done, on_error, waiting, model)
        self.status.clear()
        self.show_usage(None)
        self.preview.setPlainText(sending.text)
        self.summary.setText(self._describe(sending, model))
        self.summary.show()
        self.warning.show_message(self._limits(sending), "warn")
        self.instructions.setPlainText(sending.instructions)
        self._show_instructions(False)
        self.instructions_button.setVisible(bool(sending.instructions))
        self.run_button.setEnabled(False)
        self.preview_box.show()
        self.back_button.setFocus()

    def send_now(self) -> asyncio.Task | None:
        """Envia o que está na prévia, uma vez só. Devolve None se não há prévia aberta."""
        proposal = self._proposal
        if proposal is None:
            return None
        self.withdraw()

        def failed(error: Exception) -> None:
            if isinstance(error, AIResponseError):  # recusada, mas cobrada
                self.show_usage(error.usage, proposal.model)
            if proposal.on_error:
                proposal.on_error(error)

        task = self.start(proposal.factory, proposal.on_done, failed, proposal.waiting)
        self.cancel_button.setFocus()
        return task

    def withdraw(self) -> None:
        """Fecha a prévia sem enviar. Sem prévia aberta, não faz nada."""
        if self._proposal is None:
            return
        self._proposal = None
        self.preview_box.hide()
        self.preview.clear()
        self.instructions.clear()
        self.run_button.setEnabled(True)

    def _go_back(self) -> None:
        self.withdraw()
        self.run_button.setFocus()

    def _toggle_instructions(self) -> None:
        self._show_instructions(self.instructions.isHidden())

    def _show_instructions(self, visible: bool) -> None:
        self.instructions.setVisible(visible)
        self.instructions_button.setText("Ocultar instruções" if visible else "Ver instruções")

    def _describe(self, sending: Sending, model: str | None) -> str:
        count = sending.requests
        requests = "1 pedido" if count == 1 else f"{_number(count)} pedidos"
        # Os tokens são estimados: "até cerca de", e não só "até".
        cost = describe(model or "", Usage(input_tokens=sending.tokens))
        cost = cost.replace("Custo: até", "Custo da entrada: até cerca de")
        cost = cost.replace("Custo: menos", "Custo da entrada: menos")
        lines = [
            _masked(sending.masked),
            *(() if self.mask_personal else ("Dados pessoais não estão sendo mascarados.",)),
            f"{requests}, entrada: até cerca de {_number(sending.tokens)} tokens.",
            *((f"{cost}.",) if cost else ()),
            "A resposta é cobrada à parte e só é conhecida no fim.",
        ]
        if count > 1:
            lines.append("As linhas “--- Pedido 1 de …” só separam os pedidos: não são enviadas.")
        return "\n".join(lines)

    def _limits(self, sending: Sending) -> str:
        hidden = _hidden_characters(sending.text)
        if not hidden:
            return LIMITS
        return f"{LIMITS}\nCaracteres invisíveis no texto, que também saem: {_number(hidden)}."

    def start(
        self,
        coroutine_factory: Callable[[], Coroutine[Any, Any, Any]],
        on_done: Callable[[Any], None],
        on_error: Callable[[Exception], None] | None = None,
        waiting: str = "Enviando à DeepSeek…",
    ) -> asyncio.Task | None:
        """Faz o pedido. Devolve None, sem enviar nada, se já houver um em andamento.

        ``coroutine_factory`` só é chamada dentro da tarefa: pode ler ``ctx.ai``, que falha quando
        não há IA configurada. O painel já mostra o erro; ``on_error`` é para o que faltar na tela.
        Depois de cancelar, nenhum dos dois retornos é chamado.
        """
        if self._task is not None:
            return None
        self.withdraw()

        async def request() -> Any:
            return await coroutine_factory()

        def done(result: Any) -> None:
            if self._task is task:
                self._finish()
                on_done(result)

        def failed(error: Exception) -> None:
            if self._task is task:
                self._finish()
                self._show_error(error)
                if on_error:
                    on_error(error)

        def ended(finished: asyncio.Task) -> None:
            # Cancelada por fora do painel: sem isto, o botão ficaria bloqueado.
            if finished.cancelled() and self._task is task:
                self._finish()

        self.run_button.setEnabled(False)
        self.mask_box.setEnabled(False)  # o pedido em andamento já saiu com a escolha anterior
        self.cancel_button.show()
        self.show_usage(None)
        self.status.show_message(waiting, "busy")
        self._task = task = self.ctx.run_async(request(), done, failed)
        task.add_done_callback(ended)
        return task

    def show_usage(self, usage: Usage | None, model: str | None = None) -> None:
        """Mostra os tokens informados pelo cliente; sem essa informação, não mostra nada.

        Com o modelo, acrescenta o teto do custo e a data da tabela, se o preço for conhecido.
        """
        text = ""
        if usage is not None:
            parts = (
                ("entrada", usage.input_tokens),
                ("saída", usage.output_tokens),
                ("total", usage.total_tokens),
            )
            text = ", ".join(f"{name} {_number(value)}" for name, value in parts if value)
        cost = describe(model, usage) if model and usage is not None else ""
        self.usage.setText(". ".join(filter(None, (text and f"Tokens usados: {text}", cost))))
        self.usage.setVisible(bool(text))

    def show_progress(self, done: int, total: int) -> None:
        """Mostra "Pedido 3 de 8". Fora de um pedido (cancelado, por exemplo), não faz nada."""
        if self._task is not None:
            self.status.show_message(f"Pedido {_number(done)} de {_number(total)}", "busy")

    def cancel(self) -> None:
        """Desiste do pedido em andamento. O que já foi enviado não volta."""
        task = self._task
        if task is None:
            return
        self._finish()  # antes de cancelar: um resultado que ainda chegue é ignorado
        task.cancel()
        self.status.show_message("Cancelado. O conteúdo pode já ter sido enviado.")

    def shutdown(self) -> None:
        """A tela vai fechar: cancela sem mexer mais nos widgets."""
        self._proposal = None
        task, self._task = self._task, None
        if task is not None and not task.get_loop().is_closed():
            task.cancel()

    def _finish(self) -> None:
        self._task = None
        self.run_button.setEnabled(True)
        self.mask_box.setEnabled(True)
        self.cancel_button.hide()
        self.status.clear()

    def _show_error(self, error: Exception) -> None:
        if isinstance(error, AIError):
            self.status.show_message(str(error), "error")
            return
        # Só o tipo e o caminho no código: a mensagem do erro pode conter o texto do usuário.
        where = "".join(traceback.format_tb(error.__traceback__))
        _log.error("Falha inesperada no pedido à IA: %s\n%s", type(error).__name__, where)
        self.status.show_message("Não foi possível concluir.", "error")
