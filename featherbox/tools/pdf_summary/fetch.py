"""Download do conteúdo a resumir, com os limites desta ferramenta. Sem Qt.

A proteção contra acesso à rede interna é toda de ``featherbox_kit.net``.
"""

from __future__ import annotations

import asyncio

import httpx

from featherbox_kit import net
from featherbox_kit.net import Download, NetError

MAX_BYTES = 20 * 1024 * 1024
TOTAL_TIMEOUT = 60.0


async def fetch(
    url: str,
    *,
    resolver: net.Resolver = net.resolve_host,
    transport: httpx.AsyncBaseTransport | None = None,
    max_bytes: int = MAX_BYTES,
    total_timeout: float = TOTAL_TIMEOUT,
) -> Download:
    try:
        async with asyncio.timeout(total_timeout):
            found = await net.fetch(
                url,
                max_bytes=max_bytes,
                accept="text/html,application/pdf,text/plain;q=0.9,*/*;q=0.1",
                resolver=resolver,
                transport=transport,
            )
    except TimeoutError as error:
        raise NetError("O site demorou demais para responder.") from error
    if found.status != 200:  # 204 e 206, por exemplo: não há conteúdo ou falta uma parte
        raise NetError(f"O servidor respondeu HTTP {found.status}.")
    return found
