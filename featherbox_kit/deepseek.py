"""Cliente único da API DeepSeek (formato OpenAI Chat Completions).

Nomes de modelo conferidos em api-docs.deepseek.com em 23/12/2026:
- "deepseek-flash": linha Flash (hoje V4.1-Flash). "deepseek-v4-flash" foi aposentado e só é
  redirecionado temporariamente, por isso não é usado aqui.
- "deepseek-v4-pro": V4-Pro.

Atende ao protocolo ``featherbox_kit.ai.AIClient``.

Regra de privacidade: só chame em resposta a uma ação explícita do usuário.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from enum import StrEnum
from typing import Any
from urllib.parse import urlsplit

import httpx

from featherbox_kit.ai import (
    AIConnectionError,
    AIError,
    AIResponseError,
    AuthError,
    ChatResult,
    MissingKeyError,
    RateLimitError,
    Usage,
    parse_json,
)

logger = logging.getLogger(__name__)


class DeepSeekModel(StrEnum):
    FLASH = "deepseek-flash"
    PRO = "deepseek-v4-pro"


DeepSeekError = AIError  # nome antigo, usado pela busca do app

_STATUS_MESSAGES = {
    400: "Requisição recusada pela DeepSeek.",
    401: "Chave da DeepSeek inválida.",
    402: "Saldo insuficiente na conta DeepSeek.",
    422: "Parâmetros recusados pela DeepSeek.",
    429: "Limite de requisições atingido. Tente de novo em instantes.",
}


class DeepSeekClient:
    def __init__(
        self,
        api_key: Callable[[], str],
        *,
        base_url: str = "https://api.deepseek.com",
        timeout: float = 120.0,
        transport: httpx.AsyncBaseTransport | None = None,
        missing_key: str = "Informe a chave da DeepSeek na variável de ambiente DEEPSEEK_API_KEY.",
    ) -> None:
        """missing_key é o aviso de quando falta a chave: diga onde o seu projeto a recebe."""
        parts = urlsplit(base_url)
        local = parts.hostname in ("127.0.0.1", "localhost", "::1")
        if parts.scheme != "https" and not (parts.scheme == "http" and local):
            raise DeepSeekError("A URL da DeepSeek precisa usar HTTPS.")
        self._api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.missing_key = missing_key
        self._timeout = timeout
        self._transport = transport

    @property
    def has_key(self) -> bool:
        return bool(self._api_key())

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
        """model None usa FLASH. reasoning_effort: none | low | high | max; None envia "low"
        (a API usaria high se o campo fosse omitido).
        """
        key = self._api_key().strip()
        if not key:
            raise MissingKeyError(self.missing_key)
        if not (key.isascii() and key.isprintable()):
            # Sem isto, o erro do httpx sobre o cabeçalho traria a própria chave.
            raise AuthError(_STATUS_MESSAGES[401])
        model = str(model or DeepSeekModel.FLASH)
        payload: dict[str, Any] = {
            "model": model,
            "messages": [dict(m) for m in messages],
            "reasoning_effort": reasoning_effort or "low",
            "stream": False,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        if temperature is not None:
            payload["temperature"] = temperature
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens

        # Enquanto a resposta não vem, a DeepSeek manda linhas vazias, e cada uma renova o tempo
        # limite de leitura: a espera pode passar de ``timeout``, até ela desistir em 10 minutos.
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout, transport=self._transport, follow_redirects=False
            ) as client:
                response = await client.post(
                    f"{self.base_url}/chat/completions",
                    json=payload,
                    headers={"Authorization": f"Bearer {key}"},
                )
        except httpx.TimeoutException as error:
            raise AIConnectionError("A DeepSeek demorou demais para responder.") from error
        except httpx.HTTPError as error:
            raise AIConnectionError("Sem conexão com a DeepSeek.") from error

        if response.status_code != 200:
            # O corpo do erro não é registrado: pode ecoar conteúdo do usuário.
            logger.warning("DeepSeek respondeu HTTP %s", response.status_code)
            message = _STATUS_MESSAGES.get(
                response.status_code, f"A DeepSeek retornou erro {response.status_code}."
            )
            kind = {401: AuthError, 429: RateLimitError}.get(response.status_code, DeepSeekError)
            raise kind(message)

        try:
            body = response.json()
            choice = body["choices"][0]
            content = choice["message"]["content"]
            finish_reason = choice.get("finish_reason")
        except (
            ValueError,
            KeyError,
            IndexError,
            TypeError,
            AttributeError,
            RecursionError,
        ) as error:
            raise AIResponseError("Resposta inesperada da DeepSeek.") from error
        if content is not None and not isinstance(content, str):
            raise AIResponseError("Resposta inesperada da DeepSeek.")
        if not content or not content.strip():
            raise AIResponseError("A DeepSeek devolveu uma resposta vazia.")
        used = body.get("model")
        return ChatResult(
            content=content,
            model=used if isinstance(used, str) else model,
            finish_reason=finish_reason if isinstance(finish_reason, str) else "",
            usage=_parse_usage(body.get("usage")),
        )

    async def chat_json(self, messages: Sequence[Mapping[str, str]], **kwargs: Any) -> Any:
        """Forma antiga de ``featherbox_kit.ai.ask_json``: devolve só os dados."""
        result = await self.chat(messages, json_mode=True, **kwargs)
        return parse_json(result, "A DeepSeek")


def _parse_usage(raw: Any) -> Usage:
    if not isinstance(raw, Mapping):
        return Usage()

    def count(name: str) -> int:
        value = raw.get(name)
        return value if type(value) is int and value >= 0 else 0

    return Usage(count("prompt_tokens"), count("completion_tokens"), count("total_tokens"))
