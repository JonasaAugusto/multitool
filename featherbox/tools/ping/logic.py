"""Verificação HTTP e estatísticas de disponibilidade, sem Qt."""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from urllib.parse import urlsplit, urlunsplit

import httpx

from featherbox_kit import net

TIMEOUT_SECONDS = 60.0  # serviços "dormindo" podem demorar a responder
DEFAULT_INTERVAL_MINUTES = 10
MIN_INTERVAL_SECONDS = 5.0  # repetir sem pausa sobrecarregaria o serviço verificado

Checks = list[tuple[str, "CheckResult"]]  # (endereço, resultado), na ordem pedida


class UrlError(ValueError):
    pass


def normalize_url(text: str) -> str:
    text = text.strip()
    if not text or any(c.isspace() for c in text):
        raise UrlError("Informe um endereço sem espaços.")
    if "://" not in text:
        text = "https://" + text
    try:
        parts = urlsplit(text)
    except ValueError as error:  # ex.: colchetes de IPv6 sem fechar
        raise UrlError("Use um endereço http:// ou https:// válido.") from error
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise UrlError("Use um endereço http:// ou https:// válido.")
    if parts.username or parts.password:
        raise UrlError("Não inclua usuário ou senha no endereço.")
    try:
        _ = parts.port
    except ValueError as error:
        raise UrlError("Porta inválida.") from error
    return urlunsplit(parts)


@dataclass(frozen=True)
class CheckResult:
    ok: bool
    status: int | None
    latency_ms: int | None
    detail: str
    at: float


async def check(url: str, client: httpx.AsyncClient) -> CheckResult:
    started = time.perf_counter()
    try:
        # Só o cabeçalho interessa: o corpo não é baixado.
        status = await net.status(client, url)
    except httpx.TimeoutException:
        return CheckResult(False, None, None, "Tempo esgotado", time.time())
    except net.NetError as error:  # redirecionamento que não pode ser seguido
        return CheckResult(False, None, None, str(error), time.time())
    except (httpx.HTTPError, httpx.InvalidURL):
        return CheckResult(False, None, None, "Sem resposta", time.time())
    latency = int((time.perf_counter() - started) * 1000)
    return CheckResult(status < 400, status, latency, f"HTTP {status}", time.time())


def open_client(transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    """Cliente com o tempo limite e a identificação do ping. Use com ``async with``."""
    return httpx.AsyncClient(
        timeout=TIMEOUT_SECONDS,
        transport=transport,
        headers={"User-Agent": "Featherbox-Ping"},
    )


async def check_all(urls: Iterable[str], client: httpx.AsyncClient) -> Checks:
    """Verifica todos ao mesmo tempo. Endereço com falha vira resultado, não exceção."""
    urls = list(urls)
    results = await asyncio.gather(*(check(url, client) for url in urls))
    return list(zip(urls, results, strict=True))


async def monitor(
    urls: Iterable[str],
    client: httpx.AsyncClient,
    times: int,
    interval: float,
    *,
    sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
) -> AsyncIterator[Checks]:
    """Repete a verificação ``times`` vezes, com ``interval`` segundos entre uma e outra."""
    if times < 1:
        raise ValueError("times precisa ser pelo menos 1")
    if not interval >= MIN_INTERVAL_SECONDS:  # "not": recusa também NaN
        raise ValueError(f"interval precisa ser pelo menos {MIN_INTERVAL_SECONDS}")
    urls = list(urls)
    for index in range(times):
        if index:
            await sleep(interval)
        yield await check_all(urls, client)


@dataclass
class History:
    results: deque[CheckResult] = field(default_factory=lambda: deque(maxlen=100))
    total: int = 0
    successes: int = 0

    def add(self, result: CheckResult) -> None:
        self.results.append(result)
        self.total += 1
        self.successes += result.ok

    @property
    def last(self) -> CheckResult | None:
        return self.results[-1] if self.results else None

    @property
    def uptime(self) -> float | None:
        return 100.0 * self.successes / self.total if self.total else None
