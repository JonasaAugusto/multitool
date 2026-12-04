"""Download restrito de páginas públicas. Sem Qt.

Proteções: só http/https; o nome é resolvido aqui, todos os endereços precisam ser públicos e a
conexão vai para o IP validado (sem segunda consulta de DNS), mantendo Host e certificado do nome
original; cada redirecionamento é revalidado; há limites de tamanho, quantidade e tempo; proxies
do ambiente são ignorados.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import zlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import urljoin

import httpx

from featherbox.tools.paleta_site import logic

MAX_HTML_BYTES = 2 * 1024 * 1024
MAX_CSS_BYTES = 1024 * 1024
MAX_TOTAL_BYTES = 6 * 1024 * 1024
MAX_STYLESHEETS = 15
MAX_REDIRECTS = 5
REQUEST_TIMEOUT = 10.0
TOTAL_TIMEOUT = 30.0
MAX_URL_LENGTH = 2000
_MAX_ADDRESSES_TRIED = 3
_USER_AGENT = "Featherbox-Paleta"
_GLOBAL_UNICAST_V6 = ipaddress.ip_network("2000::/3")

Resolver = Callable[[str, int], Awaitable[list[str]]]


class FetchError(ValueError):
    """Mensagem em português, pronta para a tela."""


def normalize_url(text: str) -> httpx.URL:
    """Endereço digitado pelo usuário: sem esquema, assume https."""
    text = text.strip()
    if not text or any(c.isspace() or ord(c) < 32 for c in text):
        raise FetchError("Informe um endereço sem espaços.")
    if "://" not in text:
        text = "https://" + text
    return validate_url(text)


def validate_url(text: str) -> httpx.URL:
    """Regras que valem também para redirecionamentos e links encontrados nas páginas."""
    if len(text) > MAX_URL_LENGTH:
        raise FetchError("Endereço longo demais.")
    try:
        url = httpx.URL(text).copy_with(fragment=None)
        port = url.port
    except (httpx.InvalidURL, ValueError, TypeError) as error:
        raise FetchError("Endereço inválido.") from error
    if url.scheme not in ("http", "https"):
        raise FetchError("Só endereços http:// ou https:// são aceitos.")
    if not url.host:
        raise FetchError("Endereço sem nome de servidor.")
    if url.userinfo:
        raise FetchError("Não inclua usuário ou senha no endereço.")
    if port is not None and not 0 < port < 65536:
        raise FetchError("Porta inválida.")
    return url


def join_url(base: str, link: str) -> httpx.URL:
    try:
        joined = urljoin(base, link.strip())
    except ValueError as error:
        raise FetchError("Endereço inválido.") from error
    return validate_url(joined)


def is_public_address(text: str) -> bool:
    try:
        address = ipaddress.ip_address(text.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            address = address.ipv4_mapped
        elif (
            address not in _GLOBAL_UNICAST_V6
            or address.sixtofour is not None
            or address.teredo is not None
        ):
            return False  # túneis e faixas especiais podem esconder um IPv4 interno
    return address.is_global and not (
        address.is_multicast
        or address.is_reserved
        or address.is_loopback
        or address.is_link_local
        or address.is_unspecified
    )


async def system_resolver(host: str, port: int) -> list[str]:
    found = await asyncio.to_thread(socket.getaddrinfo, host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(info[4][0] for info in found))


async def resolve_public(url: httpx.URL, resolver: Resolver) -> list[str]:
    host = url.raw_host.decode("ascii")
    port = url.port or (443 if url.scheme == "https" else 80)
    try:
        addresses = await resolver(host, port)
    except (OSError, UnicodeError) as error:
        raise FetchError(f"Não foi possível localizar o servidor {host}.") from error
    if not addresses:
        raise FetchError(f"Não foi possível localizar o servidor {host}.")
    # Basta um endereço interno para recusar: o nome pode alternar entre eles.
    if not all(is_public_address(a) for a in addresses):
        raise FetchError(f"Endereço local ou privado bloqueado: {host}.")
    return addresses


@dataclass(frozen=True)
class Download:
    url: httpx.URL  # endereço final, depois dos redirecionamentos
    content_type: str
    charset: str
    body: bytes


class _Fetcher:
    def __init__(self, resolver: Resolver, transport: httpx.AsyncBaseTransport | None) -> None:
        self.resolver = resolver
        self.transport = transport
        self.remaining = MAX_TOTAL_BYTES

    async def get(self, url: httpx.URL, limit: int, accept: str) -> Download:
        for _ in range(MAX_REDIRECTS + 1):
            addresses = await resolve_public(url, self.resolver)
            result = await self._request(url, addresses, limit, accept)
            if isinstance(result, Download):
                return result
            url = join_url(str(url), result)
        raise FetchError("Redirecionamentos demais.")

    async def _request(
        self, url: httpx.URL, addresses: list[str], limit: int, accept: str
    ) -> Download | str:
        """Devolve o conteúdo ou o destino de um redirecionamento."""
        host = url.raw_host.decode("ascii")
        host_header = f"[{host}]" if ":" in host else host
        if url.port is not None:
            host_header += f":{url.port}"
        headers = {
            "Host": host_header,
            "User-Agent": _USER_AGENT,
            "Accept": accept,
            "Accept-Encoding": "identity",
        }
        failure: Exception | None = None
        for address in addresses[:_MAX_ADDRESSES_TRIED]:
            try:
                # Um cliente por requisição: conexões não são reaproveitadas entre nomes.
                async with httpx.AsyncClient(
                    transport=self.transport,
                    timeout=REQUEST_TIMEOUT,
                    follow_redirects=False,
                    trust_env=False,
                ) as client:
                    async with client.stream(
                        "GET",
                        url.copy_with(host=address.split("%", 1)[0]),
                        headers=headers,
                        extensions={"sni_hostname": host},
                    ) as response:
                        return await self._read(url, response, limit)
            except (httpx.ConnectError, httpx.ConnectTimeout) as error:
                failure = error
            except httpx.TimeoutException as error:
                raise FetchError("O servidor demorou demais para responder.") from error
            except (httpx.HTTPError, httpx.InvalidURL) as error:
                raise FetchError("Falha na comunicação com o servidor.") from error
        raise FetchError(f"Não foi possível conectar a {host}.") from failure

    async def _read(self, url: httpx.URL, response: httpx.Response, limit: int) -> Download | str:
        if response.status_code in (301, 302, 303, 307, 308):
            location = response.headers.get("location")
            if not location:
                raise FetchError("Redirecionamento sem destino.")
            return location
        if response.status_code >= 400:
            raise FetchError(f"O servidor respondeu HTTP {response.status_code}.")
        encoding = response.headers.get("content-encoding", "").strip().lower()
        if encoding in ("", "identity"):
            decoder = None
        elif encoding in ("gzip", "x-gzip"):
            decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
        elif encoding == "deflate":
            decoder = zlib.decompressobj()
        else:
            raise FetchError("O servidor usou uma compressão não suportada.")
        limit = min(limit, self.remaining)
        body = bytearray()
        try:
            async for chunk in response.aiter_raw():
                if decoder is not None:
                    # max_length impede que um pacote pequeno vire gigabytes na memória.
                    chunk = decoder.decompress(chunk, limit - len(body) + 1)
                body += chunk
                if len(body) > limit or (decoder is not None and decoder.unconsumed_tail):
                    raise FetchError("Conteúdo acima do limite de tamanho.")
        except zlib.error as error:
            raise FetchError("Conteúdo comprimido inválido.") from error
        self.remaining -= len(body)
        content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
        return Download(url, content_type, response.charset_encoding or "", bytes(body))


async def extract(
    text: str,
    *,
    resolver: Resolver = system_resolver,
    transport: httpx.AsyncBaseTransport | None = None,
    total_timeout: float = TOTAL_TIMEOUT,
) -> logic.Palette:
    """Baixa a página e suas folhas de estilo e devolve cores e fontes. Nada é executado."""
    url = normalize_url(text)
    fetcher = _Fetcher(resolver, transport)
    deadline = asyncio.get_running_loop().time() + total_timeout
    try:
        async with asyncio.timeout_at(deadline):
            page = await fetcher.get(url, MAX_HTML_BYTES, "text/html,text/css;q=0.9")
    except TimeoutError as error:
        raise FetchError("Tempo esgotado ao baixar a página.") from error

    content = logic.decode(page.body, page.charset)
    if page.content_type == "text/css":
        sources = logic.PageSources(styles=[content])
    elif page.content_type in ("", "text/html", "application/xhtml+xml"):
        sources = await asyncio.to_thread(logic.parse_html, content)
    else:
        raise FetchError(f"O endereço não é uma página nem um CSS ({page.content_type[:60]}).")

    base = str(page.url)
    if sources.base:
        try:
            base = str(join_url(base, sources.base))
        except FetchError:
            pass
    queue = [(base, link) for link in sources.links]
    for style in sources.styles:
        queue.extend((base, link) for link in logic.find_imports(style))
    sheets: list[str] = []
    warnings: list[str] = []
    seen: set[str] = {str(page.url)}
    google: list[str] = []
    attempted = 0
    try:
        async with asyncio.timeout_at(deadline):
            while queue:
                parent, link = queue.pop(0)
                try:
                    target = join_url(parent, link)
                except FetchError:
                    continue  # ex.: "data:" ou outro esquema; nada a baixar
                if str(target) in seen:
                    continue
                seen.add(str(target))
                google.extend(logic.google_fonts(str(target)))
                if attempted >= MAX_STYLESHEETS:
                    warnings.append(f"Só as primeiras {MAX_STYLESHEETS} folhas de estilo.")
                    break
                attempted += 1
                try:
                    sheet = await fetcher.get(target, MAX_CSS_BYTES, "text/css")
                except FetchError as error:
                    warnings.append(f"Folha ignorada ({target.host}): {error}")
                    continue
                style = logic.decode(sheet.body, sheet.charset)
                sheets.append(style)
                queue.extend((str(sheet.url), found) for found in logic.find_imports(style))
    except TimeoutError:
        warnings.append("Tempo esgotado: resultado parcial.")

    palette = await asyncio.to_thread(
        logic.analyze, [*sources.styles, *sheets], sources.inline, google
    )
    palette.url = str(page.url)
    palette.title = sources.title
    palette.theme_color = logic.parse_color(sources.theme_color) or ""
    palette.stylesheets = len(sheets)
    palette.warnings = warnings[:8]
    return palette
