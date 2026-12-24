"""Contrato de IA das ferramentas, sem fornecedor definido (só biblioteca padrão).

Para usar outra IA, passe à ferramenta qualquer objeto com o método ``chat`` de ``AIClient``.
Para cancelar uma chamada, cancele a tarefa do asyncio: ``task.cancel()``.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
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


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0

    def __add__(self, other: Usage) -> Usage:
        if not isinstance(other, Usage):
            return NotImplemented
        return Usage(
            self.input_tokens + other.input_tokens,
            self.output_tokens + other.output_tokens,
            self.total_tokens + other.total_tokens,
        )


class AIResponseError(AIError):
    """Resposta vazia, não textual, cortada ou com JSON inválido.

    ``usage`` são os tokens da resposta recusada, que também é cobrada; zero se não se sabe.
    """

    def __init__(self, *args: object, usage: Usage | None = None) -> None:
        super().__init__(*args)
        self.usage = usage or Usage()


class IncompleteError(AIResponseError):
    """A IA parou antes de terminar: o conteúdo recebido é só um pedaço."""


# Motivos documentados pela DeepSeek em 23/12/2026; "max_tokens" é o "length" de outros provedores.
_CUT = "A resposta foi cortada antes de terminar."
_INCOMPLETE = {
    "length": _CUT,
    "max_tokens": _CUT,
    "content_filter": "O filtro de conteúdo da IA interrompeu a resposta.",
    "insufficient_system_resource": "Faltou capacidade no serviço da IA; a resposta parou no meio.",
    "aborted": "O serviço da IA abortou a resposta antes do fim.",
}


@dataclass(frozen=True)
class ChatResult:
    content: str
    model: str = ""
    finish_reason: str = ""  # confira com is_complete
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


def is_complete(result: ChatResult) -> bool:
    """Diz se a resposta chegou ao fim. Um motivo desconhecido conta como completo."""
    return _incomplete_reason(result) is None


def require_complete(result: ChatResult) -> None:
    """Levanta ``IncompleteError``, com o motivo em português, se a resposta parou no meio."""
    if message := _incomplete_reason(result):
        raise IncompleteError(message, usage=result.usage)


def _incomplete_reason(result: ChatResult) -> str | None:
    return _INCOMPLETE.get(str(result.finish_reason).strip().lower())


@dataclass(frozen=True)
class JsonResult:
    data: Any
    usage: Usage


def parse_json(result: ChatResult, source: str = "A IA") -> Any:
    """Converte a resposta em dados; ``source`` é quem aparece na mensagem de erro."""
    require_complete(result)
    if not isinstance(result.content, str):
        raise AIResponseError(f"{source} não devolveu um JSON válido.", usage=result.usage)
    try:
        return json.loads(result.content)
    except (ValueError, RecursionError) as error:
        message = f"{source} não devolveu um JSON válido."
        raise AIResponseError(message, usage=result.usage) from error


async def ask_json(
    client: AIClient, messages: Sequence[Mapping[str, str]], **options: Any
) -> JsonResult:
    """Pede uma resposta em JSON. As mensagens precisam pedir JSON explicitamente.

    ``options`` são os parâmetros opcionais de ``AIClient.chat``.
    """
    result = await client.chat(messages, **{**options, "json_mode": True})
    data = parse_json(result)
    if data is None or data in ({}, [], ""):
        raise AIResponseError("A IA devolveu uma resposta vazia.", usage=result.usage)
    return JsonResult(data, result.usage)


@dataclass
class BatchRun:
    """O que um lote devolveu. ``usage`` inclui as respostas recusadas, que também são cobradas."""

    results: list[Any] = field(default_factory=list)  # só os que deram certo, na ordem
    errors: dict[int, str] = field(default_factory=dict)  # posição do pedido e mensagem
    usage: Usage = Usage()
    stopped: bool = False  # parou antes do fim: sem chave, saldo, conexão...


async def run_batch(
    jobs: Sequence[Callable[[], Awaitable[tuple[Any, Usage]]]],
    *,
    on_result: Callable[[int, Any, Usage], None] | None = None,
    skip: Collection[int] = (),
) -> BatchRun:
    """Faz um pedido por vez. Resposta ruim não impede os próximos; outro ``AIError`` para o lote.

    Guarde em ``on_result`` cada resultado assim que chega: se o lote for cancelado, é só ali que
    eles ficam. Para retomar sem pagar de novo, passe em ``skip`` as posições já recebidas.
    Nenhum pedido é refeito sozinho.
    """
    run = BatchRun()
    for index, job in enumerate(jobs):
        if index in skip:
            continue
        try:
            value, usage = await job()
        except AIResponseError as error:
            run.errors[index] = str(error)
            run.usage += error.usage
        except AIError as error:
            run.errors[index] = str(error)
            run.stopped = True
            break
        else:
            run.results.append(value)
            run.usage += usage
            if on_result:
                on_result(index, value, usage)
    return run
