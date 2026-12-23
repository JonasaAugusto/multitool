"""Tela da consulta de senha vazada."""

from __future__ import annotations

import asyncio

from featherbox_kit.qt.password_field import PasswordField
from featherbox_kit.qt.widgets import Card, StatusLabel, ToolPage, button, muted, row

from . import logic

_PRIVACY = (
    "O que sai do computador: só os 5 primeiros caracteres do hash SHA-1 da senha, para "
    "api.pwnedpasswords.com. A senha e o hash completo não são enviados, e a comparação é feita "
    "aqui. Nada é guardado."
)
_LEVELS = {
    logic.State.FOUND: "error",
    logic.State.NOT_FOUND: "ok",
    logic.State.UNVERIFIED: "warn",
}


def _describe(result: logic.Result) -> str:
    if result.state is logic.State.FOUND:
        count = f"{result.count:,}".replace(",", ".")
        times = "vez" if result.count == 1 else "vezes"
        return (
            f"Senha vazada: apareceu {count} {times} em vazamentos. "
            "Não a use e troque-a onde já estiver em uso."
        )
    if result.state is logic.State.NOT_FOUND:
        return "Não encontrada: não está nesta base; isso não garante que seja boa."
    return f"Não verificada: {result.reason} Isso não quer dizer que a senha seja segura."


class LeakedPasswordPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.transport = None  # os testes trocam a rede por aqui
        self._task: asyncio.Task | None = None
        self._query = 0  # um resultado de consulta cancelada não chega à tela

        card = Card("Senha")
        self.field = PasswordField()
        self.field.setPlaceholderText("Digite ou cole a senha")
        self.field.setAccessibleName("Senha a verificar")
        self.field.returnPressed.connect(self.verify)
        self.field.textEdited.connect(self._forget_result)
        self.start = button("Verificar", "primary", "search")
        self.start.clicked.connect(self.verify)
        self.stop = button("Cancelar", icon="stop")
        self.stop.clicked.connect(self.cancel)
        self.status = StatusLabel()
        card.body.addWidget(self.field)
        card.body.addLayout(row(self.start, self.stop))
        card.body.addWidget(self.status)
        card.body.addWidget(muted(_PRIVACY))
        self.body.addWidget(card)
        self.body.addStretch(1)
        self._set_running(False)

    def verify(self) -> None:
        if self._task is not None:
            return
        password = self.field.take()  # o campo esvazia antes da consulta
        if not password:
            self.status.show_message("Digite a senha.", "warn")
            return
        self._query += 1
        query = self._query
        self._set_running(True)
        self.status.show_message("Consultando…", "busy")
        self._task = self.ctx.run_async(
            logic.check(password, transport=self.transport),
            lambda result: self._finish(query, _describe(result), _LEVELS[result.state]),
            lambda error: self._finish(query, _failure(error), "warn"),
        )

    def cancel(self) -> None:
        if self._task is None:
            return
        self._abandon()
        self._set_running(False)
        self.status.show_message("Consulta cancelada: a senha não foi verificada.", "warn")

    def shutdown(self) -> None:
        self._abandon()
        self.field.wipe()

    def _abandon(self) -> None:
        self._query += 1
        task, self._task = self._task, None
        if task is not None:
            task.cancel()

    def _finish(self, query: int, text: str, level: str) -> None:
        if query != self._query:
            return
        self._task = None
        self._set_running(False)
        self.status.show_message(text, level)

    def _forget_result(self) -> None:
        """O resultado na tela é da senha anterior, não da que está sendo digitada."""
        self.status.clear()

    def _set_running(self, running: bool) -> None:
        self.field.setEnabled(not running)
        self.start.setEnabled(not running)
        self.stop.setEnabled(running)


def _failure(error: Exception) -> str:
    """Só a mensagem da própria ferramenta é mostrada; de outro erro, só o tipo."""
    if isinstance(error, logic.InputError):
        return str(error)
    return f"Não verificada: erro inesperado ({type(error).__name__})."


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    raise SystemExit(
        run_page(LeakedPasswordPage, StandaloneContext("senha_vazada"), title="Senha vazada")
    )
