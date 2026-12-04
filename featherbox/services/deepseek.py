"""Cliente único da API DeepSeek (formato OpenAI Chat Completions).

Nomes de modelo conferidos em api-docs.deepseek.com em 03/12/2026:
- "deepseek-flash": linha Flash (hoje V4.1-Flash). "deepseek-v4-flash" foi aposentado e só é
  redirecionado temporariamente, por isso não é usado aqui.
- "deepseek-v4-pro": V4-Pro.

Regra de privacidade: só chame em resposta a uma ação explícita do usuário.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any
from urllib.parse import urlsplit

import httpx
from loguru import logger


class DeepSeekModel(StrEnum):
    FLASH = "deepseek-flash"
    PRO = "deepseek-v4-pro"


class DeepSeekError(Exception):
    """Mensagem em português, segura para mostrar ao usuário (não contém a chave)."""


class MissingKeyError(DeepSeekError):
    pass


class AuthError(DeepSeekError):
    pass


class RateLimitError(DeepSeekError):
    pass


@dataclass(frozen=True)
class ChatResult:
    content: str
    model: str
    finish_reason: str = ""
    usage: Mapping[str, Any] = field(default_factory=dict)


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
    ) -> None:
        parts = urlsplit(base_url)
        local = parts.hostname in ("127.0.0.1", "localhost", "::1")
        if parts.scheme != "https" and not (parts.scheme == "http" and local):
            raise DeepSeekError("A URL da DeepSeek precisa usar HTTPS.")
        self._api_key = api_key
        self.base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._transport = transport

    @property
    def has_key(self) -> bool:
        return bool(self._api_key())

    async def chat(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        model: str = DeepSeekModel.FLASH,
        json_mode: bool = False,
        reasoning_effort: str = "low",
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> ChatResult:
        """reasoning_effort: none | low | high | max (a API usa high se omitido)."""
        key = self._api_key()
        if not key:
            raise MissingKeyError(
                "Informe sua chave da DeepSeek em Configurações (ou DEEPSEEK_API_KEY no .env)."
            )
        payload: dict[str, Any] = {
            "model": str(model),
            "messages": [dict(m) for m in messages],
            "reasoning_effort": reasoning_effort,
            "stream": False,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        if temperature is not None:
            payload["temperature"] = temperature
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens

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
            raise DeepSeekError("A DeepSeek demorou demais para responder.") from error
        except httpx.HTTPError as error:
            raise DeepSeekError("Sem conexão com a DeepSeek.") from error

        if response.status_code != 200:
            # O corpo do erro não é registrado: pode ecoar conteúdo do usuário.
            logger.warning("DeepSeek respondeu HTTP {}", response.status_code)
            message = _STATUS_MESSAGES.get(
                response.status_code, f"A DeepSeek retornou erro {response.status_code}."
            )
            kind = {401: AuthError, 429: RateLimitError}.get(response.status_code, DeepSeekError)
            raise kind(message)

        try:
            body = response.json()
            choice = body["choices"][0]
            content = choice["message"]["content"] or ""
        except (ValueError, KeyError, IndexError, TypeError) as error:
            raise DeepSeekError("Resposta inesperada da DeepSeek.") from error
        if not content.strip():
            raise DeepSeekError("A DeepSeek devolveu uma resposta vazia.")
        return ChatResult(
            content=content,
            model=body.get("model", str(model)),
            finish_reason=choice.get("finish_reason") or "",
            usage=body.get("usage") or {},
        )

    async def chat_json(self, messages: Sequence[Mapping[str, str]], **kwargs: Any) -> Any:
        """Modo JSON. As mensagens precisam pedir JSON explicitamente."""
        result = await self.chat(messages, json_mode=True, **kwargs)
        if result.finish_reason == "length":
            raise DeepSeekError("A resposta foi cortada antes de terminar.")
        try:
            return json.loads(result.content)
        except ValueError as error:
            raise DeepSeekError("A DeepSeek não devolveu um JSON válido.") from error
