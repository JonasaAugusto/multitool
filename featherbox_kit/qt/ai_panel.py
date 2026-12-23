"""Painel de IA das ferramentas: aviso de privacidade, enviar, cancelar, andamento e tokens.

Uso típico na tela::

    self.ai = AIPanel(ctx, PRIVACY, "Explicar")
    self.ai.run_button.clicked.connect(self.explain)

    def explain(self):
        return self.ai.start(lambda: logic.explain(self.ctx.ai, self.ctx.ai_model, x), self._show)

    def shutdown(self):
        self.ai.shutdown()

O painel nunca envia nada sozinho e não conhece o fornecedor: quem o cria escreve os textos.
"""

from __future__ import annotations

import asyncio
import logging
import traceback
from collections.abc import Callable, Coroutine
from typing import Any

from PySide6.QtWidgets import QVBoxLayout, QWidget

from ..ai import AIError, Usage
from .widgets import StatusLabel, button, muted, row

_log = logging.getLogger(__name__)


def _number(value: int) -> str:
    return f"{value:,}".replace(",", ".")


class AIPanel(QWidget):
    """``privacy`` diz o que sai do computador e para onde; ``action`` é o texto do botão."""

    def __init__(
        self,
        ctx: Any,
        privacy: str,
        action: str,
        icon: str = "sparkles",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._task: asyncio.Task | None = None
        self.run_button = button(action, "primary", icon)
        self.cancel_button = button("Cancelar")
        self.cancel_button.clicked.connect(self.cancel)
        self.cancel_button.hide()
        self.status = StatusLabel()
        self.usage = muted("")
        self.usage.hide()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        layout.addWidget(muted(privacy))
        layout.addLayout(row(self.run_button, self.cancel_button))
        layout.addWidget(self.status)
        layout.addWidget(self.usage)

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
        self.cancel_button.show()
        self.show_usage(None)
        self.status.show_message(waiting, "busy")
        self._task = task = self.ctx.run_async(request(), done, failed)
        task.add_done_callback(ended)
        return task

    def show_usage(self, usage: Usage | None) -> None:
        """Mostra os tokens informados pelo cliente; sem essa informação, não mostra nada."""
        text = ""
        if usage is not None:
            parts = (
                ("entrada", usage.input_tokens),
                ("saída", usage.output_tokens),
                ("total", usage.total_tokens),
            )
            text = ", ".join(f"{name} {_number(value)}" for name, value in parts if value)
        self.usage.setText(f"Tokens usados: {text}" if text else "")
        self.usage.setVisible(bool(text))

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
        task, self._task = self._task, None
        if task is not None and not task.get_loop().is_closed():
            task.cancel()

    def _finish(self) -> None:
        self._task = None
        self.run_button.setEnabled(True)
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
