"""Baixa uma página pública e as folhas de estilo dela e devolve a paleta. Sem Qt.

Endereço, DNS, redirecionamento e leitura com limite são de ``featherbox_kit.net``, que recusa a
rede interna. Aqui ficam só a escolha das folhas, os limites da ferramenta e o tempo total.
"""

from __future__ import annotations

import asyncio

import httpx

from featherbox_kit import net
from featherbox_kit.net import NetError, join_url, parse_url

from . import logic

MAX_HTML_BYTES = 2 * 1024 * 1024
MAX_CSS_BYTES = 1024 * 1024
MAX_TOTAL_BYTES = 6 * 1024 * 1024
MAX_STYLESHEETS = 15
REQUEST_TIMEOUT = 10.0
TOTAL_TIMEOUT = 30.0


class _Fetcher:
    """Downloads que dividem o mesmo limite somado."""

    def __init__(self, resolver: net.Resolver, transport: httpx.AsyncBaseTransport | None) -> None:
        self.resolver = resolver
        self.transport = transport
        self.remaining = MAX_TOTAL_BYTES

    async def get(self, url: httpx.URL, limit: int, accept: str) -> net.Download:
        if self.remaining <= 0:
            raise NetError(f"Limite total de {MAX_TOTAL_BYTES // (1024 * 1024)} MB atingido.")
        found = await net.fetch(
            url,
            max_bytes=min(limit, self.remaining),
            accept=accept,
            user_agent="Featherbox-Paleta",
            request_timeout=REQUEST_TIMEOUT,
            resolver=self.resolver,
            transport=self.transport,
        )
        self.remaining -= len(found.data)
        return found


async def extract(
    text: str,
    *,
    resolver: net.Resolver = net.resolve_host,
    transport: httpx.AsyncBaseTransport | None = None,
    total_timeout: float = TOTAL_TIMEOUT,
) -> logic.Palette:
    """Baixa a página e suas folhas de estilo e devolve cores e fontes. Nada é executado."""
    url = parse_url(text)
    fetcher = _Fetcher(resolver, transport)
    deadline = asyncio.get_running_loop().time() + total_timeout
    try:
        async with asyncio.timeout_at(deadline):
            page = await fetcher.get(url, MAX_HTML_BYTES, "text/html,text/css;q=0.9")
    except TimeoutError as error:
        raise NetError("Tempo esgotado ao baixar a página.") from error

    content = logic.decode(page.data, page.charset)
    if page.content_type == "text/css":
        sources = logic.PageSources(styles=[content])
    elif page.content_type in ("", "text/html", "application/xhtml+xml"):
        sources = await asyncio.to_thread(logic.parse_html, content)
    else:
        raise NetError(f"O endereço não é uma página nem um CSS ({page.content_type[:60]}).")

    base = page.url
    if sources.base:
        try:
            base = str(join_url(base, sources.base))
        except NetError:
            pass
    queue = [(base, link) for link in sources.links]
    for style in sources.styles:
        queue.extend((base, link) for link in logic.find_imports(style))
    sheets: list[str] = []
    warnings: list[str] = []
    seen: set[str] = {page.url}
    google: list[str] = []
    attempted = 0
    try:
        async with asyncio.timeout_at(deadline):
            while queue:
                parent, link = queue.pop(0)
                try:
                    target = join_url(parent, link)
                except NetError as error:
                    # "data:" e outros esquemas não têm o que baixar e não merecem aviso.
                    if link.strip().lower().startswith(("http:", "https:", "//")):
                        warnings.append(f"Folha ignorada: {error}")
                    continue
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
                except NetError as error:
                    warnings.append(f"Folha ignorada ({target.host}): {error}")
                    continue
                style = logic.decode(sheet.data, sheet.charset)
                sheets.append(style)
                queue.extend((sheet.url, found) for found in logic.find_imports(style))
    except TimeoutError:
        warnings.append("Tempo esgotado: resultado parcial.")

    palette = await asyncio.to_thread(
        logic.analyze, [*sources.styles, *sheets], sources.inline, google
    )
    palette.url = page.url
    palette.title = sources.title
    palette.theme_color = logic.parse_color(sources.theme_color) or ""
    palette.stylesheets = len(sheets)
    palette.warnings = warnings[:8]
    return palette
