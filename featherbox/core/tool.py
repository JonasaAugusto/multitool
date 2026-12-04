"""Contrato de serviço em segundo plano de uma ferramenta (sem Qt)."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from featherbox.core.context import ToolContext


class ToolService:
    """Vive enquanto o app viver, independentemente da tela. Criado só quando usado.

    Roda na thread principal, sobre o loop asyncio (qasync): nada de bloqueio aqui.
    """

    def __init__(self, ctx: ToolContext) -> None:
        self.ctx = ctx

    def is_active(self) -> bool:
        return False

    def set_active(self, active: bool) -> None:
        """Usado pelo liga/desliga da bandeja (campo tray_toggle do manifesto)."""

    def on_settings_changed(self, keys: set[str]) -> None:
        pass

    def shutdown(self) -> None:
        """Chamado ao sair de verdade. Deve parar agendamentos e liberar recursos."""
