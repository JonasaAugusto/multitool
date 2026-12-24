"""Quanto um envio pode custar, no máximo, antes de ele sair (sem Qt).

A resposta também é cobrada e não se sabe o tamanho dela antes. Por isso cada pedido vai com um
limite de resposta, e a conta supõe que todas cheguem a ele.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from featherbox_kit.ai import AIClient, ChatResult, Usage
from featherbox_kit.ai_cost import describe
from featherbox_kit.outgoing import Sending

MAX_REPLY = 32_000  # tokens por resposta: várias vezes o que o formato pedido ocupa


class Limited:
    """A mesma IA, com limite de tamanho em cada resposta."""

    def __init__(self, client: AIClient) -> None:
        self._client = client

    async def chat(self, messages: Sequence[Mapping[str, str]], **options: Any) -> ChatResult:
        return await self._client.chat(messages, **{"max_tokens": MAX_REPLY, **options})


def highest_cost(sending: Sending, model: str | None) -> str:
    """Frase com o teto estimado de todos os pedidos, contando as respostas no limite."""
    reply = sending.requests * MAX_REPLY
    cost = describe(model or "", Usage(sending.tokens, reply, sending.tokens + reply))
    limit = f"{MAX_REPLY:,}".replace(",", ".")
    if not cost:
        return (
            "Custo máximo: desconhecido, porque não há preço para este modelo. Cada resposta tem "
            f"limite de {limit} tokens."
        )
    return (
        f"{cost.replace('Custo:', 'Custo máximo estimado:')}, se cada resposta chegar ao limite de "
        f"{limit} tokens."
    )
