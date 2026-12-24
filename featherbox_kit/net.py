"""Download de páginas públicas com proteção contra acesso à rede interna (SSRF).

O nome é resolvido uma vez, todos os endereços são conferidos e a conexão vai direto ao IP
conferido, com Host e certificado do nome original: trocar o DNS depois da checagem não adianta.
Cada redirecionamento passa pelas mesmas regras. Proxies do ambiente são ignorados, porque
resolveriam o nome por conta própria.
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import zlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import urljoin

import httpx

MAX_REDIRECTS = 5
MAX_STATUS_REDIRECTS = 20  # o limite que o httpx aplica quando segue sozinho
MAX_URL_CHARS = 2000
# "esquema:" que não seja "servidor:porta"
_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*:(?!\d)")
_LOCAL_NAMES = (".localhost", ".local", ".internal", ".lan", ".home.arpa")
_BLOCKED = "Endereços locais ou privados são bloqueados."
_GLOBAL_V6 = ipaddress.ip_network("2000::/3")
_NAT64 = ipaddress.ip_network("64:ff9b::/96")

Resolver = Callable[[str, int], Awaitable[list[str]]]


class NetError(ValueError):
    """Mensagem em português, pronta para mostrar ao usuário."""


@dataclass(frozen=True)
class Download:
    url: str  # endereço final, depois dos redirecionamentos
    status: int
    content_type: str
    charset: str
    data: bytes


def is_public(address: str) -> bool:
    """Diz se o IP é da internet pública. Nome, texto inválido ou IP com zona não são."""
    if "%" in address:  # a zona só existe em endereços do próprio enlace
        return False
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        # Estes dois formatos levam a um IPv4: quem decide é ele.
        if ip.ipv4_mapped is not None:
            return is_public(str(ip.ipv4_mapped))
        if ip in _NAT64:
            return is_public(str(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)))
        # Túneis e faixas especiais podem esconder um IPv4 interno.
        if ip not in _GLOBAL_V6 or ip.sixtofour is not None or ip.teredo is not None:
            return False
    return ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_unspecified)


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return "%" not in host


def _check_host(host: str) -> None:
    name = host.rstrip(".").lower()
    if f".{name}".endswith(_LOCAL_NAMES):
        raise NetError(_BLOCKED)
    if _is_ip(host):
        return
    # Fora do formato de IP, final numérico é IPv4 disfarçado (2130706433, 0x7f.1, 127.1): cada
    # sistema o interpreta de um jeito.
    last = name.rpartition(".")[2]
    if not re.fullmatch(r"[a-z0-9_.-]+", name) or re.fullmatch(r"\d+|0x[0-9a-f]*", last):
        raise NetError("Endereço inválido.")


def _validate(text: str) -> httpx.URL:
    if len(text) > MAX_URL_CHARS:
        raise NetError(f"Endereço longo demais (limite de {MAX_URL_CHARS} caracteres).")
    try:
        url = httpx.URL(text).copy_with(fragment=None)
        host, port = url.raw_host.decode("ascii"), url.port
    except (httpx.InvalidURL, ValueError) as error:
        raise NetError("Endereço inválido.") from error
    if url.scheme not in ("http", "https"):
        raise NetError("Só são aceitos endereços http ou https.")
    if url.userinfo:
        raise NetError("Endereços com usuário ou senha não são aceitos.")
    if not host or (port is not None and not 0 < port < 65536):
        raise NetError("Endereço inválido.")
    _check_host(host)
    return url


def parse_url(text: str, *, assume_https: bool = True) -> httpx.URL:
    """Confere um endereço digitado, sem consultar o DNS. Sem esquema, assume https."""
    text = text.strip()
    if not text:
        raise NetError("Informe o endereço.")
    if any(c.isspace() or ord(c) < 32 for c in text):
        raise NetError("Endereço inválido.")
    if assume_https and not _SCHEME.match(text):
        text = "https://" + text
    return _validate(text)


def join_url(base: str | httpx.URL, link: str) -> httpx.URL:
    """Endereço de um link ou redirecionamento encontrado em ``base``, com as mesmas regras."""
    try:
        joined = urljoin(str(base), link.strip())
    except ValueError as error:
        raise NetError("Endereço inválido.") from error
    return _validate(joined)


async def resolve_host(host: str, port: int) -> list[str]:
    """Todos os IPs de um nome, pelo DNS do sistema."""
    loop = asyncio.get_running_loop()
    found = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(item[4][0] for item in found))


async def _public_addresses(url: httpx.URL, resolver: Resolver, timeout: float) -> list[str]:
    host = url.raw_host.decode("ascii")
    if _is_ip(host):
        found = [host]
    else:
        port = url.port or (443 if url.scheme == "https" else 80)
        try:
            async with asyncio.timeout(timeout):
                found = await resolver(host, port)
        except (OSError, UnicodeError) as error:  # TimeoutError é um OSError
            raise NetError(f"Não foi possível encontrar o servidor {host}.") from error
    if not found:
        raise NetError(f"Não foi possível encontrar o servidor {host}.")
    # Basta um endereço interno para recusar: o nome pode alternar entre eles.
    if not all(is_public(address) for address in found):
        raise NetError(_BLOCKED)
    # Dois de cada tipo, IPv4 primeiro: serve também a uma rede que só tem um dos dois.
    old, new = ([a for a in found if (":" in a) is six] for six in (False, True))
    return old[:2] + new[:2]


async def _connect(
    client: httpx.AsyncClient, url: httpx.URL, addresses: list[str], headers: dict[str, str]
) -> httpx.Response:
    host = url.raw_host.decode("ascii")
    client.cookies.clear()
    failure: Exception | None = None
    for address in addresses:
        request = client.build_request(
            "GET",
            url.copy_with(host=address),
            headers={**headers, "Host": url.netloc.decode("ascii")},
            extensions={"sni_hostname": host.rstrip(".")},
        )
        try:
            return await client.send(request, stream=True, follow_redirects=False)
        except (httpx.ConnectError, httpx.ConnectTimeout) as error:
            failure = error
    raise NetError(f"Não foi possível conectar a {host}.") from failure


async def _came_from_outside(response: httpx.Response, url: httpx.URL, resolver: Resolver) -> bool:
    """Diz se quem respondeu está na internet, pelo endereço da própria conexão."""
    stream = response.extensions.get("network_stream")
    peer = stream.get_extra_info("server_addr") if stream is not None else None
    if peer:
        return is_public(str(peer[0]))
    # Sem conexão de verdade (transporte trocado nos testes), vale o endereço pedido.
    host = url.raw_host.decode("ascii")
    if _is_ip(host):
        return is_public(host)
    try:
        found = await resolver(host, url.port or (443 if url.scheme == "https" else 80))
    except (OSError, UnicodeError):
        return True
    return all(is_public(address) for address in found)


async def status(client: httpx.AsyncClient, url: str, *, resolver: Resolver = resolve_host) -> int:
    """Código HTTP de um endereço escolhido pela pessoa, sem baixar o corpo.

    O endereço pode ser da rede interna, e um servidor de lá redireciona para onde quiser. Um
    servidor da internet, não: depois da primeira resposta vinda de fora, cada redirecionamento
    segue as regras de ``fetch`` (só endereço público, conexão direta ao IP conferido).
    """
    target = httpx.URL(url)
    outside = False
    addresses: list[str] = []
    for _ in range(MAX_STATUS_REDIRECTS + 1):
        if outside:
            response = await _connect(client, target, addresses, {})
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
            try:
                target = join_url(target, location)
                addresses = await _public_addresses(target, resolver, client.timeout.connect or 20)
            except NetError as error:
                raise NetError(f"Redirecionamento recusado. {error}") from error
        else:
            target = target.join(location)
    raise NetError("Redirecionamentos demais.")


async def _read(response: httpx.Response, limit: int) -> bytes:
    """Lê com limite no tamanho recebido e também no descompactado."""
    size = f"{limit / (1024 * 1024):.3g}".replace(".", ",")
    too_big = NetError(f"Conteúdo grande demais (limite de {size} MB).")
    declared = response.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise too_big
    encoding = response.headers.get("content-encoding", "").strip().lower()
    if encoding in ("", "identity"):
        inflater = None
    elif encoding in ("gzip", "x-gzip", "deflate"):
        inflater = zlib.decompressobj(zlib.MAX_WBITS | 32)  # reconhece os dois formatos
    else:
        raise NetError("O servidor usou uma compressão não suportada.")
    data = bytearray()
    received = 0
    async for chunk in response.aiter_raw():
        received += len(chunk)
        if received > limit:
            raise too_big
        if inflater is not None:
            try:
                # O máximo impede que um pacote pequeno vire gigabytes na memória.
                chunk = inflater.decompress(chunk, limit - len(data) + 1)
            except zlib.error as error:
                raise NetError("O servidor enviou dados compactados inválidos.") from error
        data += chunk
        if len(data) > limit:
            raise too_big
    return bytes(data)


async def fetch(
    url: str | httpx.URL,
    *,
    max_bytes: int,
    accept: str,
    user_agent: str = "Featherbox",
    request_timeout: float = 20,
    resolver: Resolver = resolve_host,
    transport: httpx.AsyncBaseTransport | None = None,
) -> Download:
    """Baixa uma página pública. O tempo total é de quem chama, com ``asyncio.timeout``."""
    target = parse_url(str(url))
    headers = {"User-Agent": user_agent, "Accept": accept, "Accept-Encoding": "identity"}
    try:
        async with httpx.AsyncClient(
            transport=transport,
            timeout=request_timeout,
            follow_redirects=False,
            trust_env=False,
            # Dois nomes podem ter o mesmo IP: reaproveitar a conexão pularia a checagem do
            # certificado do segundo.
            limits=httpx.Limits(max_keepalive_connections=0),
        ) as client:
            for _ in range(MAX_REDIRECTS + 1):
                addresses = await _public_addresses(target, resolver, request_timeout)
                response = await _connect(client, target, addresses, headers)
                try:
                    if response.status_code in (301, 302, 303, 307, 308):
                        location = response.headers.get("location", "")
                        if not location:
                            raise NetError("O servidor redirecionou sem informar o destino.")
                        target = join_url(target, location)
                        continue
                    if response.status_code >= 400:
                        raise NetError(f"O servidor respondeu HTTP {response.status_code}.")
                    content_type = response.headers.get("content-type", "")
                    return Download(
                        str(target),
                        response.status_code,
                        content_type.partition(";")[0].strip().lower(),
                        response.charset_encoding or "",
                        await _read(response, max_bytes),
                    )
                finally:
                    await response.aclose()
            raise NetError("Redirecionamentos demais.")
    except httpx.TimeoutException as error:
        raise NetError("O servidor demorou demais para responder.") from error
    except (httpx.HTTPError, httpx.InvalidURL) as error:
        raise NetError("Falha na comunicação com o servidor.") from error
