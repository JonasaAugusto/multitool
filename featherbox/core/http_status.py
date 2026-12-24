"""Código HTTP de um endereço escolhido pela pessoa, com redirecionamento conferido. Sem Qt."""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from collections.abc import Awaitable, Callable
from urllib.parse import urljoin

import httpx

MAX_REDIRECTS = 20  # o limite que o httpx aplica quando segue sozinho
_DNS_TIMEOUT = 20.0
_LOCAL_NAMES = (".localhost", ".local", ".internal", ".lan", ".home.arpa")
_GLOBAL_V6 = ipaddress.ip_network("2000::/3")
_NAT64 = ipaddress.ip_network("64:ff9b::/96")

Resolver = Callable[[str, int], Awaitable[list[str]]]


class RedirectError(ValueError):
    """Mensagem em português, pronta para mostrar."""


def _is_public(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return _is_public(str(ip.ipv4_mapped))
        if ip in _NAT64:
            return _is_public(str(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)))
        # Túneis e faixas especiais podem esconder um IPv4 interno.
        if ip not in _GLOBAL_V6 or ip.sixtofour is not None or ip.teredo is not None:
            return False
    return ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_unspecified)


def _port(url: httpx.URL) -> int:
    return url.port or (443 if url.scheme == "https" else 80)


async def resolve_host(host: str, port: int) -> list[str]:
    """Todos os IPs de um nome; um IP devolve ele mesmo."""
    loop = asyncio.get_running_loop()
    found = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(item[4][0] for item in found))


def _join(base: httpx.URL, location: str) -> httpx.URL:
    try:
        url = httpx.URL(urljoin(str(base), location.strip())).copy_with(fragment=None)
        host, port = url.raw_host.decode("ascii").rstrip(".").lower(), url.port
    except (httpx.InvalidURL, ValueError) as error:
        raise RedirectError("Redirecionamento recusado: endereço inválido.") from error
    if url.scheme not in ("http", "https") or not host or url.userinfo:
        raise RedirectError("Redirecionamento recusado: endereço inválido.")
    if port is not None and not 0 < port < 65536:
        raise RedirectError("Redirecionamento recusado: endereço inválido.")
    if f".{host}".endswith(_LOCAL_NAMES):
        raise RedirectError("Redirecionamento recusado: leva à rede interna.")
    # Final numérico fora do formato de IP é um IPv4 escrito de outro jeito.
    if ":" not in host and re.fullmatch(r"\d+|0x[0-9a-f]*", host.rpartition(".")[2]):
        try:
            ipaddress.ip_address(host)
        except ValueError as error:
            raise RedirectError("Redirecionamento recusado: endereço inválido.") from error
    return url


async def _public_addresses(url: httpx.URL, resolver: Resolver) -> list[str]:
    host = url.raw_host.decode("ascii")
    try:
        async with asyncio.timeout(_DNS_TIMEOUT):
            found = await resolver(host, _port(url))
    except (OSError, UnicodeError) as error:  # TimeoutError é um OSError
        raise RedirectError(f"Redirecionamento para um servidor não encontrado: {host}.") from error
    # Basta um endereço interno para recusar: o nome pode alternar entre eles.
    if not found or not all(_is_public(address) for address in found):
        raise RedirectError("Redirecionamento recusado: leva à rede interna.")
    old, new = ([a for a in found if (":" in a) is six] for six in (False, True))
    return old[:2] + new[:2]  # IPv4 primeiro


async def _send(client: httpx.AsyncClient, url: httpx.URL, addresses: list[str]) -> httpx.Response:
    """Conecta direto ao IP conferido: trocar o DNS depois da conferência não adianta."""
    client.cookies.clear()
    failure: Exception | None = None
    for address in addresses:
        request = client.build_request(
            "GET",
            url.copy_with(host=address),
            headers={"Host": url.netloc.decode("ascii")},
            extensions={"sni_hostname": url.raw_host.decode("ascii").rstrip(".")},
        )
        try:
            return await client.send(request, stream=True, follow_redirects=False)
        except (httpx.ConnectError, httpx.ConnectTimeout) as error:
            failure = error
    assert failure is not None
    raise failure


async def _came_from_outside(response: httpx.Response, url: httpx.URL, resolver: Resolver) -> bool:
    """Diz se quem respondeu está na internet, pelo endereço da própria conexão."""
    stream = response.extensions.get("network_stream")
    peer = stream.get_extra_info("server_addr") if stream is not None else None
    if peer:
        return _is_public(str(peer[0]))
    # Sem conexão de verdade (transporte trocado nos testes), vale o endereço pedido.
    try:
        found = await resolver(url.raw_host.decode("ascii"), _port(url))
    except (OSError, UnicodeError):
        return True
    return all(_is_public(address) for address in found)


async def status(client: httpx.AsyncClient, url: str, *, resolver: Resolver = resolve_host) -> int:
    """Código HTTP, sem baixar o corpo.

    O endereço digitado pode ser da rede interna, e um servidor de lá redireciona para onde quiser.
    Um servidor da internet, não: depois da primeira resposta vinda de fora, cada redirecionamento
    só vai a endereço público.
    """
    target = httpx.URL(url)
    outside = False
    addresses: list[str] = []
    for _ in range(MAX_REDIRECTS + 1):
        if outside:
            response = await _send(client, target, addresses)
        else:
            request = client.build_request("GET", target)
            response = await client.send(request, stream=True, follow_redirects=False)
        try:
            if not response.has_redirect_location:
                return response.status_code
            outside = outside or await _came_from_outside(response, target, resolver)
            location = response.headers["location"]
        finally:
            await response.aclose()
        if outside:
            target = _join(target, location)
            addresses = await _public_addresses(target, resolver)
        else:
            target = target.join(location)
    raise RedirectError("Redirecionamentos demais.")
