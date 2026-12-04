"""Download de páginas públicas com proteção contra acesso à rede local (SSRF), sem Qt.

O nome é resolvido uma vez, todos os endereços são conferidos e a conexão é feita diretamente no
IP conferido (com Host e SNI originais), o que impede troca de DNS entre a checagem e o acesso.
Cada redirecionamento passa pelas mesmas regras. Proxies do ambiente são ignorados.
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import zlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import httpx

MAX_BYTES = 20 * 1024 * 1024
MAX_REDIRECTS = 5
TOTAL_TIMEOUT = 60.0
MAX_URL_CHARS = 2048
# "esquema:" que não seja "host:porta"
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:(?!\d)")
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_GLOBAL_V6 = ipaddress.ip_network("2000::/3")
_LOCAL_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home.arpa")

Resolver = Callable[[str, int], Awaitable[list[str]]]


class FetchError(ValueError):
    """Mensagem em português, segura para mostrar ao usuário."""


@dataclass(frozen=True)
class Download:
    url: str
    content_type: str
    charset: str
    data: bytes


def is_public(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return is_public(str(ip.ipv4_mapped))
        if ip in _NAT64:
            return is_public(str(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)))
        if ip not in _GLOBAL_V6 or ip.sixtofour is not None or ip.teredo is not None:
            return False
    return ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_unspecified)


def parse_url(text: str, *, assume_https: bool = True) -> httpx.URL:
    text = text.strip()
    if not text:
        raise FetchError("Informe o endereço.")
    if len(text) > MAX_URL_CHARS or any(c.isspace() or ord(c) < 32 for c in text):
        raise FetchError("Endereço inválido.")
    if assume_https and not _SCHEME.match(text):
        text = "https://" + text
    try:
        url = httpx.URL(text)
        host, port = url.host, url.port
    except (httpx.InvalidURL, ValueError, UnicodeError) as error:
        raise FetchError("Endereço inválido.") from error
    if url.scheme not in ("http", "https"):
        raise FetchError("Só são aceitos endereços http ou https.")
    if url.userinfo:
        raise FetchError("Endereços com usuário ou senha não são aceitos.")
    if not host or "%" in host or (port is not None and not 0 < port < 65536):
        raise FetchError("Endereço inválido.")
    name = host.rstrip(".").lower()
    if name == "localhost" or name.endswith(_LOCAL_SUFFIXES):
        raise FetchError("Endereços locais ou de rede interna são bloqueados.")
    return url


async def resolve_host(host: str, port: int) -> list[str]:
    loop = asyncio.get_running_loop()
    found = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(item[4][0] for item in found))


async def _addresses(url: httpx.URL, resolver: Resolver) -> list[str]:
    host = url.raw_host.decode("ascii")
    port = url.port or (443 if url.scheme == "https" else 80)
    try:
        ipaddress.ip_address(host)
        found = [host]
    except ValueError:
        try:
            found = await resolver(host, port)
        except (OSError, UnicodeError) as error:
            raise FetchError("Não foi possível encontrar esse site.") from error
    if not found:
        raise FetchError("Não foi possível encontrar esse site.")
    if not all(is_public(address) for address in found):
        raise FetchError("Endereços locais ou de rede interna são bloqueados.")
    return sorted(found, key=lambda a: ":" in a)  # IPv4 primeiro


async def _send(client: httpx.AsyncClient, url: httpx.URL, addresses: list[str]) -> httpx.Response:
    host = url.raw_host.decode("ascii")
    headers = {
        "Host": url.netloc.decode("ascii"),
        "User-Agent": "Featherbox",
        "Accept": "text/html,application/pdf,text/plain;q=0.9,*/*;q=0.1",
        "Accept-Encoding": "identity",
    }
    failure: Exception | None = None
    for address in addresses[:4]:
        request = client.build_request(
            "GET",
            url.copy_with(host=address, fragment=None),
            headers=headers,
            extensions={"sni_hostname": host},
        )
        try:
            return await client.send(request, stream=True)
        except (httpx.ConnectError, httpx.ConnectTimeout) as error:
            failure = error
    raise FetchError("Não foi possível conectar ao site.") from failure


async def _read_limited(response: httpx.Response, limit: int) -> bytes:
    """Lê com limite no tamanho recebido e também no descompactado."""
    too_big = FetchError(f"Conteúdo grande demais (limite de {limit // (1024 * 1024)} MB).")
    declared = response.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise too_big
    encoding = response.headers.get("content-encoding", "").strip().lower()
    if encoding in ("", "identity"):
        inflater = None
    elif encoding in ("gzip", "x-gzip", "deflate"):
        inflater = zlib.decompressobj(zlib.MAX_WBITS | 32)
    else:
        raise FetchError("O site usou uma compressão não suportada.")
    data = bytearray()
    received = 0
    async for chunk in response.aiter_raw():
        received += len(chunk)
        if received > limit:
            raise too_big
        if inflater is not None:
            try:
                chunk = inflater.decompress(chunk, limit - len(data) + 1)
            except zlib.error as error:
                raise FetchError("O site enviou dados compactados inválidos.") from error
            if inflater.unconsumed_tail:
                raise too_big
        data += chunk
        if len(data) > limit:
            raise too_big
    return bytes(data)


async def fetch(
    text: str,
    *,
    resolver: Resolver = resolve_host,
    transport: httpx.AsyncBaseTransport | None = None,
    max_bytes: int = MAX_BYTES,
    total_timeout: float = TOTAL_TIMEOUT,
) -> Download:
    url = parse_url(text)
    try:
        async with asyncio.timeout(total_timeout):
            # trust_env=False: um proxy do ambiente resolveria o nome por conta própria.
            async with httpx.AsyncClient(
                transport=transport, timeout=20.0, follow_redirects=False, trust_env=False
            ) as client:
                for _ in range(MAX_REDIRECTS + 1):
                    response = await _send(client, url, await _addresses(url, resolver))
                    try:
                        if response.status_code in (301, 302, 303, 307, 308):
                            location = response.headers.get("location", "")
                            if not location:
                                raise FetchError("O site redirecionou sem informar o destino.")
                            url = parse_url(str(url.join(location)), assume_https=False)
                            client.cookies.clear()
                            continue
                        if response.status_code != 200:
                            raise FetchError(f"O site respondeu HTTP {response.status_code}.")
                        content_type = response.headers.get("content-type", "")
                        return Download(
                            str(url),
                            content_type.split(";", 1)[0].strip().lower(),
                            response.charset_encoding or "",
                            await _read_limited(response, max_bytes),
                        )
                    finally:
                        await response.aclose()
                raise FetchError("Redirecionamentos demais.")
    except (TimeoutError, httpx.TimeoutException) as error:
        raise FetchError("O site demorou demais para responder.") from error
    except (httpx.HTTPError, httpx.InvalidURL, UnicodeError) as error:
        raise FetchError("Falha ao baixar o conteúdo.") from error
