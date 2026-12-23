"""Contrato de serviço em segundo plano de uma ferramenta (sem Qt).

No Featherbox, o manifesto declara a classe e o app cria um serviço só, que vive enquanto o app
viver; a tela o recebe por ``ctx.service()``. Fora dele esse método devolve None: a tela cria o
próprio serviço e, só nesse caso, o encerra no ``shutdown()`` dela::

    self.service = ctx.service()
    self._own_service = self.service is None
    if self._own_service:
        self.service = PingService(ctx)
"""

from __future__ import annotations

from typing import Any


class ToolService:
    """Vive enquanto o app viver, independentemente da tela. Criado só quando usado.

    Roda na thread principal, sobre o laço asyncio: nada de bloqueio aqui.
    ``ctx`` é o contexto do Featherbox ou o ``StandaloneContext`` do kit.
    """

    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx

    def is_active(self) -> bool:
        return False

    def set_active(self, active: bool) -> None:
        """Usado pelo liga/desliga da bandeja (campo tray_toggle do manifesto)."""

    def on_settings_changed(self, keys: set[str]) -> None:
        pass

    def shutdown(self) -> None:
        """Chamado ao sair de verdade. Deve parar agendamentos e liberar recursos."""
