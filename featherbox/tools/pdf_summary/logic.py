"""Extração de texto (PDF, HTML, texto) e resumo estruturado, sem Qt."""

from __future__ import annotations

import asyncio
import codecs
import io
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from featherbox_kit.ai import AIClient, AIError, AIResponseError, Usage
from featherbox_kit.net import Download

from . import fetch

MAX_PDF_PAGES = 500
MAX_TEXT_CHARS = 200_000
MAX_FOCUS_CHARS = 500
MAX_FILE_BYTES = fetch.MAX_BYTES
_KINDS = {".pdf": "application/pdf", ".html": "text/html", ".htm": "text/html"}

SECTIONS = (
    ("pontos_principais", "Pontos principais"),
    ("prazos_e_datas", "Prazos e datas"),
    ("requisitos", "Requisitos e obrigações"),
    ("pontos_de_atencao", "Pontos de atenção"),
)


class SummaryError(ValueError):
    """Mensagem em português, segura para mostrar ao usuário."""


@dataclass(frozen=True)
class Document:
    source: str  # nome do arquivo ou endereço sem parâmetros
    text: str
    truncated: bool = False


@dataclass(frozen=True)
class Summary:
    title: str
    summary: str
    sections: dict[str, list[str]] = field(default_factory=dict)
    usage: Usage = Usage()
    warnings: tuple[str, ...] = ()


def _document(source: str, text: str, truncated: bool = False) -> Document:
    text = text.encode("utf-8", "replace").decode("utf-8").replace("\x00", "")
    text = re.sub(r"[ \t\xa0]+", " ", text)
    text = re.sub(r" ?\r?\n ?", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if not text:
        raise SummaryError("Não encontrei texto para resumir.")
    if len(text) > MAX_TEXT_CHARS:
        text, truncated = text[:MAX_TEXT_CHARS], True
    return Document(source, text, truncated)


def _too_big(what: str = "PDF") -> SummaryError:
    return SummaryError(f"{what} grande demais (limite de {MAX_FILE_BYTES // 1048576} MB).")


def extract_pdf(data: bytes, source: str) -> Document:
    if len(data) > MAX_FILE_BYTES:
        raise _too_big()
    from pypdf import PdfReader  # importado só quando um PDF é lido

    parts: list[str] = []
    size = 0
    truncated = False
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise SummaryError("O PDF está protegido por senha.")
        total = len(reader.pages)
        for number in range(min(total, MAX_PDF_PAGES)):
            part = reader.pages[number].extract_text() or ""
            parts.append(part)
            size += len(part)
            if size > MAX_TEXT_CHARS:
                truncated = True
                break
        truncated = truncated or total > MAX_PDF_PAGES
    except SummaryError:
        raise
    except Exception as error:  # a biblioteca levanta tipos variados em arquivos corrompidos
        raise SummaryError(
            "Não foi possível ler o PDF (arquivo inválido ou corrompido)."
        ) from error
    if not "".join(parts).strip():
        raise SummaryError("O PDF não tem texto extraível (pode ser digitalizado; não há OCR).")
    return _document(source, "\n\n".join(parts), truncated)


class _Text(HTMLParser):
    _SKIP = frozenset("script style noscript template svg nav footer aside iframe".split())
    _MAIN = frozenset(("article", "main"))
    _BLOCK = frozenset(
        "p div br li tr section table ul ol pre blockquote article main h1 h2 h3 h4 h5 h6".split()
    )

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.everything: list[str] = []
        self.main: list[str] = []
        self.skip = 0
        self.inside_main = 0

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in self._SKIP:
            self.skip += 1
        elif tag in self._MAIN:
            self.inside_main += 1
        if tag in self._BLOCK:
            self._add("\n")

    def handle_startendtag(self, tag: str, attrs: list) -> None:
        if tag in self._BLOCK:
            self._add("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._BLOCK:
            self._add("\n")
        if tag in self._SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag in self._MAIN:
            self.inside_main = max(0, self.inside_main - 1)

    def handle_data(self, data: str) -> None:
        self._add(re.sub(r"\s+", " ", data))

    def _add(self, text: str) -> None:
        if not self.skip:
            self.everything.append(text)
            if self.inside_main:
                self.main.append(text)


def html_to_text(html: str) -> str:
    parser = _Text()
    try:
        parser.feed(html)
        parser.close()
    except (AssertionError, ValueError) as error:  # marcação muito malformada
        raise SummaryError("Não foi possível interpretar a página.") from error
    main = "".join(parser.main).strip()
    # Só confia em <article>/<main> se houver conteúdo de verdade ali.
    return main if len(main) >= 500 else "".join(parser.everything)


def _decode(data: bytes, charset: str) -> str:
    if not charset:
        found = re.search(rb"charset=[\"']?([A-Za-z0-9_\-]+)", data[:4096])
        charset = found.group(1).decode("ascii") if found else ""
    for name in (charset, "utf-8"):
        if not name:
            continue
        try:
            codecs.lookup(name)
            return data.decode(name)
        except (LookupError, UnicodeError, ValueError):
            continue
    return data.decode("cp1252", "replace")


def _public_name(url: str) -> str:
    """Endereço sem parâmetros, que podem conter tokens."""
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def extract_content(source: str, data: bytes, kind: str = "", charset: str = "") -> Document:
    """Texto de um PDF, HTML ou texto; ``kind`` é o tipo MIME, se for conhecido."""
    if data[:1024].lstrip().startswith(b"%PDF-") or kind == "application/pdf":
        return extract_pdf(data, source)
    head = data[:1024].lstrip().lower()
    if kind in ("text/html", "application/xhtml+xml") or head.startswith(
        (b"<!doctype html", b"<html")
    ):
        return _document(source, html_to_text(_decode(data, charset)))
    textual = kind.startswith("text/") or kind in ("application/json", "application/xml", "")
    if textual and b"\x00" not in data[:4096]:
        return _document(source, _decode(data, charset))
    raise SummaryError("Tipo de conteúdo não suportado (use PDF, página HTML ou texto).")


def extract_download(download: Download) -> Document:
    return extract_content(
        _public_name(download.url), download.data, download.content_type, download.charset
    )


def read_file(path: Path) -> Document:
    """PDF, HTML ou texto deste computador."""
    path = Path(path)
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            raise _too_big("PDF" if path.suffix.lower() == ".pdf" else "Arquivo")
        data = path.read_bytes()
    except OSError as error:
        raise SummaryError("Não foi possível abrir o arquivo.") from error
    data = data.removeprefix(codecs.BOM_UTF8)
    return extract_content(path.name, data, _KINDS.get(path.suffix.lower(), ""))


async def load(path: Path | None, url: str, **fetch_options: Any) -> Document:
    if path is not None:
        return await asyncio.to_thread(read_file, path)
    download = await fetch.fetch(url, **fetch_options)
    return await asyncio.to_thread(extract_download, download)


def build_messages(document: Document, focus: str = "") -> list[dict[str, str]]:
    """O primeiro pedido do resumo. ``digest.prepare_digest`` traz todos, com a prévia."""
    from .digest import prepare_digest
    from .pages import from_text

    return prepare_digest(from_text(document), focus).parts[0].messages


def _clean(value: Any) -> str:
    if not isinstance(value, str | int | float):
        return ""
    return str(value).encode("utf-8", "replace").decode("utf-8").strip()


def parse_summary(data: Any) -> Summary:
    if not isinstance(data, dict) or not _clean(data.get("resumo")):
        raise SummaryError("A resposta da IA não veio no formato esperado. Tente de novo.")
    sections = {}
    for key, _ in SECTIONS:
        raw = data.get(key)
        items = raw if isinstance(raw, list) else [raw]
        sections[key] = [text for text in map(_clean, items) if text]
    return Summary(_clean(data.get("titulo")) or "Resumo", _clean(data["resumo"]), sections)


def render(summary: Summary, document: Document) -> str:
    lines = [f"# {summary.title}", "", f"Fonte: {document.source}"]
    if document.truncated:
        lines.append("Aviso: o conteúdo era grande demais; só o início foi resumido.")
    lines += [f"Aviso: {warning}" for warning in summary.warnings]
    lines += ["", "## Resumo", "", summary.summary]
    for key, title in SECTIONS:
        if summary.sections.get(key):
            lines += ["", f"## {title}", ""]
            lines += [f"- {item}" for item in summary.sections[key]]
    return "\n".join(lines) + "\n"


async def summarize(
    client: AIClient, model: str | None, document: Document, focus: str = ""
) -> Summary:
    """Resume o documento inteiro, em quantos pedidos forem precisos, e junta tudo sem outra IA.

    Não mostra prévia: para isso, para retomar e para citar páginas, use ``digest``. O que a IA
    disse sem um trecho do documento que comprove vem marcado no próprio item.
    """
    from . import digest as parts
    from .pages import from_text
    from .proof import NO_PROOF

    source = from_text(document)
    request = parts.prepare_digest(source, focus)
    result = await parts.digest(client, model, request)
    if not result.parts:
        error = AIError if result.stopped else AIResponseError
        raise error(next(iter(request.errors.values())))
    several = len(request.parts) > 1
    texts = [
        f"{part.label[:1].upper()}{part.label[1:]}: {part.summary}" if several else part.summary
        for part in result.parts
    ]
    sections: dict[str, list[str]] = {key: [] for key, _ in SECTIONS}
    for point in (point for part in result.parts for point in part.points):
        notes = f" ({'; '.join(point.warnings)})" if point.warnings else ""
        sections[point.kind].append(point.text + notes)
    warnings = [note for note in result.warnings if note not in source.warnings]
    warnings += [f"{part.label}: {note}" for part in result.parts for note in part.warnings]
    if any(not point.proven for part in result.parts for point in part.points):
        warnings.append(f'confira no documento os itens marcados com "{NO_PROOF}".')
    title = next((part.title for part in result.parts if part.title), "Resumo")
    return Summary(title, "\n\n".join(texts), sections, result.usage, tuple(warnings))


async def run(
    client: AIClient,
    model: str | None,
    *,
    path: Path | None = None,
    url: str = "",
    focus: str = "",
    **fetch_options: Any,
) -> str:
    """Carrega o conteúdo, resume e devolve o texto em Markdown."""
    document = await load(path, url, **fetch_options)
    return render(await summarize(client, model, document, focus), document)
