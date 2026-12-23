"""Limpeza de DOCX, XLSX e PPTX: o ZIP é regravado parte por parte, em fluxo.

Só mudam as propriedades do documento e o que as aponta; o corpo é copiado byte a byte. Os nomes das
partes variam com o programa que gravou, então elas são achadas pelas relações de ``_rels/.rels``.
O arquivo pode ser hostil: há tetos para partes, tamanho descomprimido e XML, e DOCTYPE é recusado.
"""

from __future__ import annotations

import hashlib
import os
import posixpath
import re
import zipfile
import zlib
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote
from xml.etree import ElementTree
from xml.sax.saxutils import quoteattr

from . import images
from .embedded import clean_embedded
from .report import CleanError, Finding, NeedsConsent, Report

MAX_BYTES = 500 * 1024 * 1024
MAX_ENTRIES = 10_000
MAX_INDEX = 20 * 1024 * 1024
MAX_TOTAL = 2_000_000_000  # descomprimidos, contados na leitura
MAX_XML = 20 * 1024 * 1024
MAX_IMAGE = 100 * 1024 * 1024  # a imagem é lida inteira; maior que isso, fica como está
MAX_PROPERTIES = 5 * 1024 * 1024
MAX_FINDINGS = 200
CHUNK = 1024 * 1024

CONTENT = (
    "O conteúdo não muda: textos, comentários, revisões e nomes escritos no documento continuam "
    "nele."
)
UNSIGNED = "A assinatura digital foi removida: o documento limpo não tem mais validade de assinado."

_SIGNED = (
    "Este documento tem assinatura digital. A limpeza muda o arquivo e remove a assinatura; a "
    "cópia não terá validade de documento assinado."
)
_BROKEN = "O documento está cortado, corrompido ou malformado. Nada foi salvo."
_TOO_BIG = "O documento passa do limite de 500 MB. Nada foi salvo."
_BOMB = "O documento se expande além do limite de 2 GB. Nada foi salvo."
_TOO_MANY = "O documento tem partes demais. Nada foi salvo."
_UNSAFE = "O documento tem partes com nomes repetidos, inválidos ou protegidos. Nada foi salvo."
_DOCTYPE = "O documento traz definições de XML (DOCTYPE), que não são aceitas. Nada foi salvo."
_MACROS = "Arquivos do Office com macros não são aceitos. Salve uma cópia sem macros e limpe-a."
_NOT_VERIFIED = "A conferência da cópia contra o documento original falhou. Nada foi salvo."

_ROOT_RELS, _TYPES = "_rels/.rels", "[Content_Types].xml"
_RELATIONSHIPS = "http://schemas.openxmlformats.org/package/2006/relationships"
_CONTENT_TYPES = "http://schemas.openxmlformats.org/package/2006/content-types"
_KINDS = {
    "wordprocessingml.document.main+xml": "docx",
    "spreadsheetml.sheet.main+xml": "xlsx",
    "presentationml.presentation.main+xml": "pptx",
}
# Fim do tipo da relação, no formato comum e no estrito.
_PROPERTIES = (
    "/core-properties",
    "/extended-properties",
    "/extendedproperties",
    "/custom-properties",
    "/customproperties",
)
_NAMES = {
    "creator": "Autor",
    "lastModifiedBy": "Última pessoa que salvou",
    "title": "Título",
    "subject": "Assunto",
    "keywords": "Palavras-chave",
    "description": "Comentários do documento",
    "category": "Categoria",
    "contentStatus": "Situação",
    "created": "Data de criação",
    "modified": "Data de alteração",
    "lastPrinted": "Data de impressão",
    "revision": "Número de vezes que foi salvo",
    "Company": "Empresa",
    "Manager": "Gerente",
    "Application": "Programa",
    "AppVersion": "Versão do programa",
    "Template": "Modelo usado",
    "TotalTime": "Tempo de edição, em minutos",
    "HyperlinkBase": "Endereço de base dos links",
}
Check = Callable[[], None]
Start = Callable[[str, dict[str, str]], None]


# -- ZIP ---------------------------------------------------------------------
def detect(source: Path) -> str | None:
    """``docx``, ``xlsx`` ou ``pptx`` pelo conteúdo; ``None`` se for outro ZIP."""
    with _opened(source) as package:
        return _Package(package).kind


@contextmanager
def _opened(source: Path) -> Iterator[zipfile.ZipFile]:
    """Abre o ZIP e troca os erros da biblioteca pelos da ferramenta."""
    try:
        with source.open("rb") as stream:
            _check_index(stream)
            with zipfile.ZipFile(stream) as package:
                yield package
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError) as error:
        raise CleanError(_BROKEN) from error
    except (ValueError, RuntimeError, LookupError) as error:  # nomes e campos absurdos
        raise CleanError(_BROKEN) from error


def _check_index(stream: Any) -> None:
    """Confere o tamanho do índice antes de a biblioteca o carregar inteiro na memória."""
    size = stream.seek(0, os.SEEK_END)
    if size > MAX_BYTES:
        raise CleanError(_TOO_BIG)
    stream.seek(max(0, size - 66_000))
    tail = stream.read()
    stream.seek(0)
    end = tail.rfind(b"PK\x05\x06")
    if end < 0 or len(tail) - end < 22:
        raise CleanError(_BROKEN)
    count = int.from_bytes(tail[end + 10 : end + 12], "little")
    index = int.from_bytes(tail[end + 12 : end + 16], "little")
    zip64 = end >= 20 and tail[end - 20 : end - 16] == b"PK\x06\x07"
    if count > MAX_ENTRIES or index > MAX_INDEX or zip64:
        raise CleanError(_TOO_MANY)


class _Package:
    """Leitura de um documento, com os tetos e o que as relações dizem de cada parte."""

    def __init__(self, package: zipfile.ZipFile, check: Check = lambda: None) -> None:
        self._zip, self.check, self._total = package, check, 0
        self.entries = package.infolist()
        self._check_names()
        self.names = {entry.filename.lower(): entry.filename for entry in self.entries}
        if _TYPES.lower() not in self.names or _ROOT_RELS not in self.names:
            self.kind = None
            return
        self.relations = self._relations(self.read(_ROOT_RELS))
        self.types = _attributes(self.read(self.names[_TYPES.lower()]))
        self.kind = self._kind()

    def _check_names(self) -> None:
        if len(self.entries) > MAX_ENTRIES:
            raise CleanError(_TOO_MANY)
        seen = set()
        for entry in self.entries:
            name = entry.orig_filename
            parts = name.removesuffix("/").split("/")
            unsafe = (
                name.lower() in seen
                or entry.flag_bits & 0x41  # cifrada
                or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                or not {"", ".", ".."}.isdisjoint(parts)
                or any(c in '\\:*?"<>|' or not c.isprintable() for c in name)
            )
            if unsafe:
                raise CleanError(_UNSAFE)
            seen.add(name.lower())

    def chunks(self, entry: zipfile.ZipInfo) -> Iterator[bytes]:
        """Conteúdo em pedaços; o total é contado aqui, porque o declarado pode mentir."""
        with self._zip.open(entry) as stream:
            while data := stream.read(CHUNK):
                self.check()
                self._total += len(data)
                if self._total > MAX_TOTAL:
                    raise CleanError(_BOMB)
                yield data

    def head(self, entry: zipfile.ZipInfo) -> bytes:
        with self._zip.open(entry) as stream:
            return stream.read(12)

    def read(self, name: str, limit: int = MAX_XML) -> bytes:
        parts, size = [], 0
        for data in self.chunks(self._zip.getinfo(name)):
            size += len(data)
            if size > limit:
                raise CleanError(f"Uma parte do documento passa de {limit // 1024**2} MB.")
            parts.append(data)
        return b"".join(parts)

    def _relations(self, data: bytes) -> list[tuple[str, str, dict[str, str]]]:
        """(fim do tipo, parte apontada, atributos) de cada relação do documento."""
        found = []
        for _tag, attributes in _attributes(data):
            target = posixpath.normpath(unquote(attributes.get("Target", ""))).lstrip("/")
            part = self.names.get(target.lower(), "")
            found.append((attributes.get("Type", "").lower(), part, attributes))
        return found

    def _kind(self) -> str | None:
        main = next((p for t, p, _ in self.relations if t.endswith("/officedocument")), "")
        types = [a.get("ContentType", "") for _, a in self.types if _part_name(a) == main.lower()]
        if any("macroenabled" in kind.lower() for kind in types):
            raise CleanError(_MACROS)
        return next((k for end, k in _KINDS.items() for t in types if t.endswith(end)), None)


def _part_name(attributes: dict[str, str]) -> str:
    return unquote(attributes.get("PartName", "")).lstrip("/").lower()


# -- XML ---------------------------------------------------------------------
class _Reader:
    """Recebe o XML em fluxo, sem montar a árvore, e recusa DOCTYPE antes das entidades."""

    def __init__(self, start: Start, text: Callable[[str], None] = lambda _: None) -> None:
        self._start, self.data, self.root = start, text, ""

    def doctype(self, *_details: Any) -> None:
        raise CleanError(_DOCTYPE)

    def start(self, tag: str, attributes: dict[str, str]) -> None:
        self.root = self.root or tag
        self._start(tag, attributes)

    def close(self) -> str:
        return self.root


def _local(tag: str) -> str:
    return tag.rpartition("}")[2]


def _attributes(data: bytes) -> list[tuple[str, dict[str, str]]]:
    """Nome e atributos de cada elemento abaixo da raiz."""
    found: list[tuple[str, dict[str, str]]] = []
    _parse(data, lambda tag, attributes: found.append((_local(tag), dict(attributes))))
    return found[1:]


def _parse(data: bytes, start: Start, text: Callable[[str], None] = lambda _: None) -> str:
    """Percorre o XML e devolve o nome da raiz."""
    parser = ElementTree.XMLParser(target=_Reader(start, text))
    try:
        parser.feed(data)
        return parser.close()
    except (ElementTree.ParseError, ValueError, LookupError) as error:
        raise CleanError(_BROKEN) from error


class _Prolog:
    """Confere o começo de um XML de qualquer tamanho: DOCTYPE só pode vir antes da raiz."""

    def __init__(self) -> None:
        self._reader = _Reader(lambda *_: None)
        self._parser = ElementTree.XMLParser(target=self._reader)

    def feed(self, data: bytes) -> None:
        for at in range(0, len(data), 4096):
            if self._reader.root:
                return
            try:
                self._parser.feed(data[at : at + 4096])
            except (ElementTree.ParseError, ValueError, LookupError) as error:
                raise CleanError(_BROKEN) from error


def _is_xml(name: str) -> bool:
    return name.lower().endswith((".xml", ".rels", ".vml", ".psmdcp"))


# -- limpeza -----------------------------------------------------------------
@dataclass
class _Draft:
    replaced: dict[str, bytes] = field(default_factory=dict)
    dropped: set[str] = field(default_factory=set)
    properties: set[str] = field(default_factory=set)
    removed: list[Finding] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def clean_office(
    source: Path, partial: Path, *, accept_loss: bool = False, check: Check = lambda: None
) -> Report:
    """Grava em ``partial``, que não pode existir, a cópia limpa e conferida de ``source``.

    Quem chama apaga ``partial`` se houver erro.
    """
    with _opened(source) as opened:
        package = _Package(opened, check)
        if package.kind is None:
            raise CleanError("O conteúdo não é um documento DOCX, XLSX ou PPTX. Nada foi salvo.")
        draft = _plan(package, accept_loss)
        expected = _write(package, draft, partial)
        kind = package.kind
    with _opened(partial) as opened:
        copy = _Package(opened, check)
        _verify(copy, opened, draft, expected, kind)
        remaining = _remaining(copy)
    warnings = tuple(dict.fromkeys([*draft.warnings, CONTENT]))
    return Report(kind, _tidy(draft.removed), _tidy(remaining), warnings)


def _plan(package: _Package, accept_loss: bool) -> _Draft:
    """Decide que partes trocar e tirar; as demais são copiadas como estão."""
    draft = _Draft()
    gone, signed = [], False
    for number, (kind, part, _details) in enumerate(package.relations):
        if part and kind.endswith(_PROPERTIES):
            draft.properties.add(part)
        elif kind.endswith("/metadata/thumbnail"):
            gone.append(number)
            draft.dropped |= {part} - {""}
            draft.removed.append(Finding("Miniatura da primeira página"))
        elif kind.endswith("/digital-signature/origin"):
            gone.append(number)
            signed = True
            draft.dropped |= {part} - {""}
    names = [entry.filename for entry in package.entries]
    signatures = {name for name in names if name.lower().startswith("_xmlsignatures/")}
    draft.properties |= {
        name for name in names if re.fullmatch(r"docprops/(core|app|custom)\.xml", name.lower())
    }
    draft.dropped |= {n for n in names if re.fullmatch(r"docprops/thumbnail\.\w+", n.lower())}
    if signed or signatures:
        if not accept_loss:
            raise NeedsConsent(_SIGNED)
        draft.dropped |= signatures
        draft.removed.append(Finding("Assinatura digital"))
        draft.warnings.append(UNSIGNED)
    for part in sorted(draft.properties):
        draft.replaced[part] = _emptied(package.read(part, MAX_PROPERTIES), draft)
    if gone:
        kept = [a for n, (_, _, a) in enumerate(package.relations) if n not in gone]
        draft.replaced[_ROOT_RELS] = _listing(
            "Relationships", _RELATIONSHIPS, [("Relationship", item) for item in kept]
        )
    dropped = {name.lower() for name in draft.dropped}
    kept = [(tag, a) for tag, a in package.types if _part_name(a) not in dropped]
    if kept != package.types:
        draft.replaced[package.names[_TYPES.lower()]] = _listing("Types", _CONTENT_TYPES, kept)
    if any(entry.date_time != _DATE for entry in package.entries):
        draft.removed.append(Finding("Datas de gravação das partes internas"))
    return draft


def _emptied(data: bytes, draft: _Draft) -> bytes:
    """A mesma parte sem nenhuma propriedade. Conta as que havia."""
    _parse(data, lambda *_: None)  # recusa DOCTYPE antes de montar a árvore
    root = ElementTree.fromstring(data)
    if _local(root.tag) not in ("coreProperties", "Properties"):  # é outra parte, não as apague
        raise CleanError(_BROKEN)
    for item in root:
        name, value = _local(item.tag), " ".join(" ".join(item.itertext()).split())
        if name == "property":
            draft.removed.append(Finding(f"Propriedade {item.get('name', '')}", value))
        elif value and name in _NAMES:
            draft.removed.append(Finding(_NAMES[name], value))
        elif value:
            draft.removed.append(Finding(f"Propriedade {name}", value))
    space, _, name = root.tag.lstrip("{").rpartition("}")
    return f"{_HEADER}<p:{name} xmlns:p={quoteattr(space)}/>".encode()


def _listing(root: str, space: str, items: list[tuple[str, dict[str, str]]]) -> bytes:
    body = "".join(
        f"<{tag} {' '.join(f'{key}={quoteattr(value)}' for key, value in attributes.items())}/>"
        for tag, attributes in items
    )
    return f"{_HEADER}<{root} xmlns={quoteattr(space)}>{body}</{root}>".encode()


_HEADER = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
_DATE = (1980, 1, 1, 0, 0, 0)


def _is_image(package: _Package, entry: zipfile.ZipInfo) -> bool:
    """JPEG, PNG ou WebP em ``media/``, pelo conteúdo."""
    return (
        "/media/" in entry.filename.lower()
        and entry.file_size <= MAX_IMAGE
        and images.detect(package.head(entry)) is not None
    )


def _pictures(names: Counter[str]) -> list[Finding]:
    return [
        Finding(f"{name}, em imagem do documento", _amount(count, "imagem", "imagens"))
        for name, count in names.items()
    ]


def _amount(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


def _write(package: _Package, draft: _Draft, partial: Path) -> dict[str, bytes]:
    """Grava a cópia na mesma ordem e devolve o resumo esperado de cada parte."""
    expected = {}
    counts: Counter[str] = Counter()
    with partial.open("xb") as output:
        with zipfile.ZipFile(output, "w") as target:
            for entry in package.entries:
                name = entry.filename
                if name in draft.dropped:
                    continue
                info = zipfile.ZipInfo(name, _DATE)
                info.compress_type, info.create_system = entry.compress_type, 0
                digest, prolog = hashlib.sha256(), _Prolog() if _is_xml(name) else None
                new = draft.replaced.get(name)
                if new is None and _is_image(package, entry):
                    result = clean_embedded(package.read(name, MAX_IMAGE), package.check)
                    new = result.data
                    counts.update(result.removed)
                with target.open(info, "w") as part:
                    for data in package.chunks(entry) if new is None else [new]:
                        if prolog:
                            prolog.feed(data)
                        digest.update(data)
                        part.write(data)
                expected[name] = digest.digest()
        output.flush()
        os.fsync(output.fileno())
    draft.removed += _pictures(counts)
    return expected


def _verify(
    copy: _Package,
    opened: zipfile.ZipFile,
    draft: _Draft,
    expected: dict[str, bytes],
    kind: str,
) -> None:
    """Relê a cópia do disco: as mesmas partes, com o mesmo conteúdo, e propriedades vazias."""
    found = {}
    for entry in copy.entries:
        digest = hashlib.sha256()
        for data in copy.chunks(entry):  # a leitura até o fim também confere o CRC
            digest.update(data)
        found[entry.filename] = digest.digest()
        if entry.extra or entry.comment or entry.date_time != _DATE:
            raise CleanError("A conferência ainda achou dados no índice da cópia.")
    empty = all(not _attributes(copy.read(name)) for name in draft.properties)
    if found != expected or copy.kind != kind or opened.comment or not empty:
        raise CleanError(_NOT_VERIFIED)


# Partes que são outro arquivo ou guardam dados próprios: contadas pelo nome.
_PARTS = (
    (r".*/vbaproject\.bin", "Macros"),
    (r".*/activex/activex\d*\.xml", "Controle ActiveX"),
    (r"customxml/item\d+\.xml", "Dados XML personalizados"),
    (r".*/printersettings/.*", "Configuração de impressora, que pode ter o nome dela"),
    (r"docmetadata/labelinfo\.xml", "Rótulo de confidencialidade da empresa"),
    (r"xl/connections\.xml", "Conexões com fontes de dados"),
    (r"ppt/notesslides/[^/]*\.xml", "Anotações do apresentador"),
)
# Só dados das células e aparência; podem ser enormes e não dizem quem fez o quê.
_PLAIN = re.compile(
    r"xl/(worksheets/[^/]*|sharedstrings|styles|calcchain|pivotcache/pivotcacherecords\d*)\.xml"
    r"|.*/theme/[^/]*"
)


class _Look:
    """O que se achou no XML do documento."""

    def __init__(self) -> None:
        self.comments: Counter[str] = Counter()  # por autor, ou pelo número dele em ``people``
        self.revisions: Counter[str] = Counter()
        self.people: dict[str, str] = {}
        self.counts: Counter[str] = Counter()
        self.items: list[Finding] = []
        self._authors: list[str] = []  # numerados dentro de cada parte do XLSX
        self._cells: list[str] = []
        self._open = False

    def part(self, kind: str, data: bytes) -> None:
        self._authors, self._cells, self._open = [], [], False
        look = {"docx": self._word, "xlsx": self._excel, "pptx": self._powerpoint}[kind]

        def start(tag: str, attributes: dict[str, str]) -> None:
            self._open = False
            values = {_local(key): value for key, value in attributes.items()}
            name = _local(tag)
            if name in ("docPr", "cNvPr") and values.get("descr"):
                self.counts["Texto alternativo de imagem"] += 1
            look(name, values)

        _parse(data, start, self._text)
        for number in self._cells:
            known = number.isdecimal() and int(number) < len(self._authors)
            author = self._authors[int(number)].strip() if known else ""
            if not author.startswith("tc="):  # cópia de um comentário em conversa, já contado
                self.comments[author] += 1

    def _text(self, text: str) -> None:
        if self._open:
            self._authors[-1] += text

    def _word(self, name: str, values: dict[str, str]) -> None:
        if name == "person":
            self.people[f"pessoa {len(self.people)}"] = values.get("author", "")
        elif name == "comment":
            self.comments[values.get("author", "")] += 1
        elif "author" in values:  # inserção, exclusão, mudança de formato ou de tabela
            self.revisions[values["author"]] += 1
        elif name == "rsid":
            self.counts["Código de sessão de edição (rsid)"] += 1
        elif name == "docVar":
            self.items.append(Finding("Variável do documento", values.get("name", "")))

    def _excel(self, name: str, values: dict[str, str]) -> None:
        if name == "author":
            self._authors.append("")
            self._open = True
        elif name == "comment":
            self._cells.append(values.get("authorId", ""))
        elif name == "threadedComment":
            self.comments[values.get("personId", "")] += 1
        elif name == "person":
            self.people[values.get("id", "")] = values.get("displayName", "")
        elif name == "sheet" and values.get("state") in ("hidden", "veryHidden"):
            self.items.append(Finding("Planilha oculta", values.get("name", "")))
        elif name == "absPath":
            self.items.append(Finding("Pasta em que foi salvo", values.get("url", "")))
        elif name == "header" and "userName" in values:
            self.revisions[values["userName"]] += 1
        elif name == "fileSharing" and values.get("userName"):
            self.items.append(Finding("Quem protegeu o arquivo", values["userName"]))
        elif name == "pivotCacheDefinition" and values.get("refreshedBy"):
            self.items.append(Finding("Quem atualizou a tabela dinâmica", values["refreshedBy"]))

    def _powerpoint(self, name: str, values: dict[str, str]) -> None:
        if name in ("cmAuthor", "author"):
            self.people[values.get("id", "")] = values.get("name", "")
        elif name == "cm":
            self.comments[values.get("authorId", "")] += 1
        elif name == "sld" and values.get("show") in ("0", "false"):
            self.counts["Slide oculto"] += 1

    def links(self, data: bytes) -> None:
        for _tag, attributes in _attributes(data):
            target = attributes.get("Target", "")
            web = attributes.get("Type", "").endswith("/hyperlink") and re.match(
                r"(?i)(https?|mailto):", target
            )
            if attributes.get("TargetMode") == "External" and not web:
                self.items.append(Finding("Vínculo externo", target))

    def findings(self) -> list[Finding]:
        found = []
        for title, authors in (("Comentários", self.comments), ("Revisões", self.revisions)):
            for author, count in authors.items():
                person = self.people.pop(author, author)
                detail = f"{count}, de {person}" if person else str(count)
                found.append(Finding(title, detail))
        used = {finding.detail.partition(", de ")[2] for finding in found}
        people = [name for name in dict.fromkeys(self.people.values()) if name not in used]
        found += [Finding("Pessoa na lista de autores", name) for name in people if name]
        found += self.items
        return found + [Finding(name, str(count)) for name, count in self.counts.items()]


def _examine(copy: _Package) -> list[Finding]:
    look = _Look()
    for entry in copy.entries:
        name = entry.filename.lower()
        if entry.is_dir():
            continue
        if "/embeddings/" in name and not name.endswith(".rels"):
            title = "Arquivo incorporado, com os metadados dele"
            look.items.append(Finding(title, entry.filename.rpartition("/")[2]))
        look.counts.update(title for part, title in _PARTS if re.fullmatch(part, name))
        if not _is_xml(name) or name == _TYPES.lower() or _PLAIN.fullmatch(name):
            continue
        if entry.file_size > MAX_XML:
            look.items.append(Finding("Parte grande demais para ser examinada", entry.filename))
        elif name.endswith(".rels"):
            look.links(copy.read(entry.filename))
        elif name.startswith(("word/", "xl/", "ppt/")) and not name.endswith(".vml"):
            look.part(copy.kind, copy.read(entry.filename))
    return look.findings()


def _remaining(copy: _Package) -> list[Finding]:
    """O que continua no arquivo gravado e pode identificar alguém."""
    counts: Counter[str] = Counter()
    refused = 0
    for entry in copy.entries:
        if not _is_image(copy, entry):
            # EMF, SVG, GIF, TIFF, áudio e vídeo também podem ter metadados
            refused += "/media/" in entry.filename.lower() and not entry.is_dir()
            continue
        data = copy.read(entry.filename, MAX_IMAGE)
        result = clean_embedded(data, copy.check)
        if result.data != data:
            raise CleanError("A conferência ainda achou dados numa imagem do documento.")
        refused += result.refused
        counts.update(result.remaining)
    found = _examine(copy) + _pictures(counts)
    if refused:
        text = _amount(refused, "arquivo", "arquivos")
        found.append(Finding("Imagem ou mídia que não foi limpa por dentro", text))
    return found


def _tidy(findings: list[Finding]) -> tuple[Finding, ...]:
    unique = list(dict.fromkeys(findings))
    if len(unique) > MAX_FINDINGS:
        extra = len(unique) - MAX_FINDINGS
        unique[MAX_FINDINGS:] = [Finding("Outros itens", f"mais {extra}")]
    return tuple(unique)
