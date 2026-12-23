"""Contrato de IA das ferramentas, sem fornecedor definido (só biblioteca padrão).

Para usar outra IA, passe à ferramenta qualquer objeto com o método ``chat`` de ``AIClient``.
Para cancelar uma chamada, cancele a tarefa do asyncio: ``task.cancel()``.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol


class AIError(Exception):
    """Mensagem em português, segura para mostrar ao usuário (não contém a chave)."""


class MissingKeyError(AIError):
    """Nenhuma chave foi informada."""


class AuthError(AIError):
    """O serviço recusou a chave."""


class RateLimitError(AIError):
    """Limite de requisições atingido."""


class AIConnectionError(AIError):
    """Sem conexão ou tempo esgotado."""


class AIResponseError(AIError):
    """Resposta vazia, não textual, cortada ou com JSON inválido."""


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0


@dataclass(frozen=True)
class ChatResult:
    content: str
    model: str = ""
    finish_reason: str = ""  # "length" indica resposta cortada
    usage: Usage = Usage()


class AIClient(Protocol):
    async def chat(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        model: str | None = None,
        json_mode: bool = False,
        reasoning_effort: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> ChatResult:
        """Envia a conversa e devolve a resposta. ``None`` usa o padrão do cliente."""
        ...


def require_key(client: AIClient, message: str = "") -> None:
    """Levanta ``MissingKeyError`` se o cliente informa, em ``has_key``, que falta a chave.

    Sem ``message``, usa a do cliente, que sabe onde a chave é informada: ``missing_key``. Os dois
    atributos são opcionais, e um cliente sem ``has_key`` passa.
    """
    if not getattr(client, "has_key", True):
        raise MissingKeyError(
            message or getattr(client, "missing_key", "") or "Falta a chave da IA."
        )


@dataclass(frozen=True)
class JsonResult:
    data: Any
    usage: Usage


def parse_json(result: ChatResult, source: str = "A IA") -> Any:
    """Converte a resposta em dados; ``source`` é quem aparece na mensagem de erro."""
    if result.finish_reason == "length":
        raise AIResponseError("A resposta foi cortada antes de terminar.")
    if not isinstance(result.content, str):
        raise AIResponseError(f"{source} não devolveu um JSON válido.")
    try:
        return json.loads(result.content)
    except (ValueError, RecursionError) as error:
        raise AIResponseError(f"{source} não devolveu um JSON válido.") from error


async def ask_json(
    client: AIClient, messages: Sequence[Mapping[str, str]], **options: Any
) -> JsonResult:
    """Pede uma resposta em JSON. As mensagens precisam pedir JSON explicitamente.

    ``options`` são os parâmetros opcionais de ``AIClient.chat``.
    """
    result = await client.chat(messages, **{**options, "json_mode": True})
    data = parse_json(result)
    if data is None or data in ({}, [], ""):
        raise AIResponseError("A IA devolveu uma resposta vazia.")
    return JsonResult(data, result.usage)
