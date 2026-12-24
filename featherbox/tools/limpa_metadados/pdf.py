"""Limpeza de PDF com o pypdf: o documento é regravado só com o que ainda está em uso.

O PDF guarda versões antigas e objetos soltos. Por isso a cópia nasce do que se alcança a partir do
catálogo, já sem os metadados; o resto não é gravado. Depois ela é relida e comparada.

O pypdf 7.0.1 gastava memória demais com PDF malicioso (CVE-2026-150312, nas tabelas de caracteres
das fontes; corrigida na 7.2.0). Contra falhas assim há duas defesas: a limpeza roda num processo
separado, com teto de memória e de tempo, e a conferência compara as páginas pelos dados delas, sem
extrair o texto, que é o que abriria essas tabelas.
"""

from __future__ import annotations

import hashlib
import io
import logging
import mmap
import os
import re
import time
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from featherbox_kit.processes import ProcessCancelled, ProcessError, run_process

from .embedded import clean_embedded
from .report import Cancelled, CleanError, Finding, NeedsConsent, Report

MAX_BYTES = 300 * 1024 * 1024
MAX_MEMORY = 2 * 1024 * 1024 * 1024
MAX_SECONDS = 300
MAX_FINDINGS = 200

CONTENT = (
    "O conteúdo não muda: textos, imagens, nomes e datas escritos nas páginas continuam no PDF."
)
UNSIGNED = "A assinatura digital foi removida: o documento limpo não tem mais validade de assinado."
OLD_PAGES = "Havia páginas apagadas ainda guardadas no arquivo; elas foram removidas de vez."
DAMAGED = (
    "O PDF tem trechos com erro, que podem ter sido ignorados. Confira a cópia antes de usá-la."
)

_SIGNED = (
    "Este PDF tem assinatura digital. A limpeza regrava o arquivo e remove a assinatura; a cópia "
    "não terá validade de documento assinado."
)
_LOCKED = (
    "Este PDF tem senha ou restrições de uso. Salve uma cópia sem senha e limpe a cópia. "
    "Nada foi salvo."
)
_BROKEN = "O PDF está cortado, corrompido ou malformado. Nada foi salvo."
_TOO_BIG = "O PDF passa do limite de 300 MB. Nada foi salvo."
_TOO_HEAVY = "Este PDF exige memória demais para ser limpo com segurança. Nada foi salvo."
_TOO_SLOW = "A limpeza deste PDF passou do tempo máximo. Nada foi salvo."
_NOT_VERIFIED = "A conferência da cópia contra o PDF original falhou. Nada foi salvo."


# -- processo separado -------------------------------------------------------
class _Deadline:
    """Faz o papel do ``threading.Event`` do cancelamento e também dispara quando o tempo acaba."""

    def __init__(self, cancel: Any, seconds: float) -> None:
        self._cancel, self._end = cancel, time.monotonic() + seconds

    def cancelled(self) -> bool:
        return self._cancel is not None and self._cancel.is_set()

    def is_set(self) -> bool:
        return self.cancelled() or time.monotonic() > self._end


def clean_pdf(
    source: Path,
    partial: Path,
    *,
    accept_loss: bool = False,
    cancel: Any = None,
    memory: int = MAX_MEMORY,
    seconds: float = MAX_SECONDS,
) -> Report:
    """Grava em ``partial``, que não pode existir, a cópia limpa e conferida de ``source``.

    Abre outro processo: o programa que chama precisa da guarda ``if __name__ == "__main__":``.
    Quem chama apaga ``partial`` se houver erro.
    """
    if source.stat().st_size > MAX_BYTES:
        raise CleanError(_TOO_BIG)
    deadline = _Deadline(cancel, seconds)
    task = (str(source), str(partial), accept_loss, memory)
    try:
        kind, value = run_process(_work, task, cancel=deadline, name="limpeza do PDF")
    except ProcessCancelled as error:
        if deadline.cancelled():
            raise Cancelled from error
        raise CleanError(_TOO_SLOW) from error
    except ProcessError as error:  # morreu sem responder: quase sempre, o teto de memória
        raise CleanError(_TOO_HEAVY) from error
    if kind == "consent":
        raise NeedsConsent(value)
    if kind == "error":
        raise CleanError(value)
    return value


def _work(messages: Any, task: tuple[str, str, bool, int]) -> None:
    """Corpo do processo separado."""
    source, partial, accept_loss, memory = task
    _limit_memory(memory)
    try:
        answer = ("report", rewrite(Path(source), Path(partial), accept_loss))
    except NeedsConsent as error:
        answer = ("consent", error.reason)
    except CleanError as error:
        answer = ("error", str(error))
    except OSError as error:
        answer = ("error", f"Não foi possível gravar a cópia: {error.strerror or 'erro'}.")
    except MemoryError:
        answer = ("error", _TOO_HEAVY)
    messages.put(("done", answer))


def _limit_memory(limit: int) -> None:
    """Teto de memória deste processo. Sem suporte do sistema, segue só com o teto de tempo."""
    if os.name != "nt":
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
        return
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class Extended(ctypes.Structure):
        _fields_ = [
            ("Basic", Basic),
            ("IoInfo", ctypes.c_uint64 * 6),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    info = Extended()
    info.Basic.LimitFlags = 0x100  # JOB_OBJECT_LIMIT_PROCESS_MEMORY
    info.ProcessMemoryLimit = limit
    job = kernel.CreateJobObjectW(None, None)  # fica aberto até o processo acabar
    if job and kernel.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
        kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess())


# -- limpeza -----------------------------------------------------------------
_INFO_NAMES = {
    "/Title": "Título",
    "/Author": "Autor",
    "/Subject": "Assunto",
    "/Keywords": "Palavras-chave",
    "/Creator": "Programa de origem",
    "/Producer": "Programa que gerou o PDF",
    "/CreationDate": "Data de criação",
    "/ModDate": "Data de alteração",
}
_XMP, _SIGNATURE, _OLD_PAGE = "XMP", "Assinatura digital", "Página apagada"
_THREAD_INFO = {"/Author", "/Creator", "/Producer", "/CreationDate", "/ModDate"}


@dataclass
class _Draft:
    removed: list[Finding] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def rewrite(source: Path, partial: Path, accept_loss: bool) -> Report:
    """A limpeza em si, no processo de quem chama e sem os tetos. Use ``clean_pdf``."""
    log, repairs = logging.getLogger("pypdf"), _Repairs()
    before = log.propagate
    log.addHandler(repairs)
    log.propagate = False  # os avisos do pypdf citam trechos do documento
    try:
        report = _rewrite(source, partial, accept_loss)
        if repairs.found:
            report = replace(report, warnings=(DAMAGED, *report.warnings))
        return report
    except (CleanError, OSError, MemoryError):
        raise
    except Exception as error:  # o pypdf levanta exceções variadas em PDF malformado
        from pypdf.errors import LimitReachedError

        heavy = isinstance(error, LimitReachedError)  # tetos do próprio pypdf
        raise CleanError(_TOO_HEAVY if heavy else _BROKEN) from error
    finally:
        log.removeHandler(repairs)
        log.propagate = before


class _Repairs(logging.Handler):
    """Percebe que o pypdf contornou um erro do arquivo, sem guardar a mensagem."""

    found = False

    def emit(self, _record: logging.LogRecord) -> None:
        self.found = True


def _rewrite(source: Path, partial: Path, accept_loss: bool) -> Report:
    from pypdf import PdfReader, PdfWriter

    with source.open("rb") as stream:
        _check_ending(stream)
        reader = PdfReader(stream)
        if reader.is_encrypted:
            raise CleanError(_LOCKED)
        pages = _page_numbers(reader.pages)
        if not pages:
            raise CleanError(_BROKEN)
        draft = _Draft()
        _describe_info(reader, draft)
        if _saved_again(source):
            draft.removed.append(Finding("Versões anteriores ou índice em partes"))
        writer = PdfWriter(clone_from=reader)
        writer.metadata = None
        writer._file_identifiers = None  # ``metadata = None`` não tira o identificador
        _strip(writer, draft, accept_loss)
        swapped = _clean_amount(writer, draft)
        original = _digest(list(reader.pages), pages, swapped)
        with partial.open("xb") as output:
            writer.write(output)
            output.flush()
            os.fsync(output.fileno())
        written = _digest([writer.root_object])
    del reader, writer  # libera o original antes de carregar a cópia
    with partial.open("rb") as stream:
        copy = PdfReader(stream)
        _verify(copy, len(pages), original, written)
        remaining = _remaining(copy)
    warnings = dict.fromkeys([*draft.warnings, CONTENT])
    return Report("pdf", _tidy(draft.removed), _tidy(remaining), tuple(warnings))


def _check_ending(stream: Any) -> None:
    """Recusa arquivo cortado: o pypdf o remontaria com o que sobrou, sem avisar."""
    size = stream.seek(0, os.SEEK_END)
    stream.seek(max(0, size - 2048))
    tail = stream.read()
    stream.seek(0)
    header = stream.read(1024).find(b"%PDF-")
    found = re.findall(rb"startxref\s+(\d{1,12})\s+%%EOF", tail)
    if header < 0 or not found:
        raise CleanError(_BROKEN)
    for start in {int(found[-1]), int(found[-1]) + header}:
        stream.seek(start)
        if re.match(rb"\s*(xref|\d+\s+\d+\s+obj)", stream.read(64)):
            break
    else:
        raise CleanError(_BROKEN)
    stream.seek(0)


def _saved_again(source: Path) -> bool:
    """Se há mais de um fim de arquivo; é um por gravação."""
    # Aberto à parte: o mmap muda a posição de leitura do arquivo e atrapalharia o pypdf.
    with (
        source.open("rb") as stream,
        mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data,
    ):
        first = data.find(b"startxref")
        return data.find(b"startxref", first + 1) >= 0


def _page_numbers(pages: Any) -> frozenset[int]:
    return frozenset(page.indirect_reference.idnum for page in pages)


def _describe_info(reader: Any, draft: _Draft) -> None:
    from pypdf.generic import DictionaryObject

    info = _resolve(reader.trailer.get("/Info"))
    if isinstance(info, DictionaryObject):
        for key, value in info.items():
            detail = str(_resolve(value))
            if detail:
                draft.removed.append(Finding(_INFO_NAMES.get(key, f"Propriedade {key}"), detail))
    if "/ID" in reader.trailer:
        draft.removed.append(Finding("Identificador do arquivo"))


def _strip(writer: Any, draft: _Draft, accept_loss: bool) -> None:
    """Tira os metadados do que é alcançável e apaga da memória tudo que não é."""
    from pypdf.generic import ArrayObject, NameObject, NullObject

    root = writer.root_object
    pages = _page_numbers(writer.pages) | _templates(root)
    counts: dict[str, int] = {}
    reached = set()
    stack: list[Any] = [root.indirect_reference]
    while stack:
        value = stack.pop()
        reference = _key(value)
        if reference is not None:
            if reference in reached:
                continue
            reached.add(reference)
        container = _resolve(value)
        for key, item in _entries(container):
            target = _resolve(item)
            reason = _unwanted(key, target, _key(item), pages)
            if reason is None:
                stack.append(item)
                continue
            if reason == _SIGNATURE and not accept_loss:
                raise NeedsConsent(_SIGNED)
            counts[reason] = counts.get(reason, 0) + 1
            if isinstance(container, ArrayObject):
                container[key] = NullObject()
            else:
                del container[key]
    if _SIGNATURE in counts:
        for key in ("/Perms", "/DSS"):  # permissões e certificados ligados à assinatura
            root.pop(NameObject(key), None)
        form = _resolve(root.get("/AcroForm"))
        if form is not None:
            form.pop(NameObject("/SigFlags"), None)
        draft.warnings.append(UNSIGNED)
    if _OLD_PAGE in counts:
        draft.warnings.append(OLD_PAGES)
    draft.removed += [
        Finding(name, "" if count == 1 else f"{count} vezes") for name, count in counts.items()
    ]
    # Objeto sem uso continuaria no arquivo. ``compress_identical_objects`` não basta: deixa os que
    # só são citados por outro objeto sem uso.
    reached = {number for number, _generation in _reachable(root)}
    for index in range(len(writer._objects)):
        if index + 1 not in reached:
            writer._objects[index] = None


def _clean_amount(writer: Any, draft: _Draft) -> dict[bytes, bytes]:
    """Limpa os JPEG sem recodificar. Devolve o resumo de cada um antes e depois da limpeza."""
    swapped: dict[bytes, bytes] = {}
    counts: Counter[str] = Counter()
    for image in _jpegs(writer.root_object):
        result = clean_embedded(image._data)
        if result.data != image._data:
            swapped[_sha(image._data)] = _sha(result.data)
            image._data = result.data
            counts.update(result.removed)
    draft.removed += [
        Finding(f"{name}, em imagem do PDF", _amount(count, "imagem", "imagens"))
        for name, count in counts.items()
    ]
    return swapped


def _jpegs(root: Any) -> Iterator[Any]:
    """Imagens guardadas como um arquivo JPEG inteiro, sem outra compressão por cima."""
    for _name, _reference, target in _walk(root, set()):
        if _is_image(target) and _filters(target) in (["/DCTDecode"], ["/DCT"]):
            yield target


def _is_image(target: Any) -> bool:
    from pypdf.generic import StreamObject

    return isinstance(target, StreamObject) and target.get("/Subtype") == "/Image"


def _filters(stream: Any) -> list[str]:
    value = _resolve(stream.get("/Filter"))
    return [value] if isinstance(value, str) else [_resolve(item) for item in value or ()]


def _sha(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


def _unwanted(key: Any, target: Any, number: Any, pages: frozenset[int]) -> str | None:
    """O nome do metadado que há em ``key``, ou ``None`` se for conteúdo."""
    from pypdf.generic import DictionaryObject, StreamObject

    if not isinstance(target, DictionaryObject):
        dated = key == "/LastModified" and isinstance(target, str | bytes)
        if dated or (isinstance(key, str) and key.startswith("/PTEX.")):
            return "Data de alteração" if dated else "Dados do TeX sobre o arquivo de origem"
        return None
    kind = target.get("/Type")
    if kind == "/Metadata" and isinstance(target, StreamObject):
        return _XMP
    if kind == "/Page" and number is not None and number[0] not in pages:
        return _OLD_PAGE
    if kind in ("/Sig", "/DocTimeStamp") or "/ByteRange" in target:
        return _SIGNATURE
    if not isinstance(key, str):
        return None
    if key.startswith("/PTEX."):
        return "Dados do TeX sobre o arquivo de origem"
    # Um recurso da página pode ter qualquer nome, até o de um metadado; ele declara o que é.
    if "/Type" in target or target.get("/Subtype") in ("/Image", "/Form"):
        return None
    if key == "/I" and _THREAD_INFO & target.keys():
        return "Dados de um artigo"
    return {
        "/Metadata": _XMP,
        "/PieceInfo": "Dados privados do programa",
        "/CreatorInfo": "Programa que criou a camada",
        "/SpiderInfo": "Endereço e data da página capturada",
    }.get(key)


def _templates(root: Any) -> frozenset[int]:
    """Páginas-modelo com nome: ficam fora da sequência de páginas, mas fazem parte do PDF."""
    names = _resolve(root.get("/Names"))
    tree = _resolve(names.get("/Templates")) if names else None
    found, seen, stack = set(), set(), [tree]
    while stack:
        node = stack.pop()
        if not hasattr(node, "get") or id(node) in seen:
            continue
        seen.add(id(node))
        stack += [_resolve(kid) for kid in _resolve(node.get("/Kids")) or ()]
        found |= {_key(item)[0] for item in _resolve(node.get("/Names")) or () if _key(item)}
    return frozenset(found)


# -- percurso ----------------------------------------------------------------
def _key(value: Any) -> tuple[int, int] | None:
    """Número e geração de uma referência; ``None`` para um valor direto."""
    from pypdf.generic import IndirectObject

    return (value.idnum, value.generation) if isinstance(value, IndirectObject) else None


def _resolve(value: Any) -> Any:
    from pypdf.generic import IndirectObject, NullObject

    for _ in range(20):
        if not isinstance(value, IndirectObject):
            break
        value = value.get_object()
    return None if isinstance(value, NullObject | IndirectObject) else value


def _entries(container: Any) -> list[tuple[Any, Any]]:
    """Chave ou posição e valor, sem seguir as referências."""
    from pypdf.generic import ArrayObject, DictionaryObject

    if isinstance(container, DictionaryObject):
        return list(container.items())
    return list(enumerate(container)) if isinstance(container, ArrayObject) else []


def _reachable(root: Any) -> set[tuple[int, int]]:
    seen: set[tuple[int, int]] = set()
    for _ in _walk(root, seen):
        pass
    return seen


def _walk(root: Any, seen: set[tuple[int, int]]) -> Iterator[tuple[Any, Any, Any]]:
    """(chave, referência, valor) de tudo que se alcança a partir de ``root``, uma vez cada."""
    stack: list[tuple[Any, Any]] = [("", root.indirect_reference)]
    while stack:
        key, value = stack.pop()
        reference = _key(value)
        if reference is not None:
            if reference in seen:
                continue
            seen.add(reference)
        target = _resolve(value)
        yield key, reference, target
        stack += _entries(target)


# -- conferência -------------------------------------------------------------
_PAGE_KEYS = ("/MediaBox", "/CropBox", "/Rotate", "/UserUnit", "/Contents", "/Resources")


def _digest(
    roots: list[Any],
    pages: frozenset[int] | None = None,
    swapped: dict[bytes, bytes] | None = None,
) -> str:
    """Resumo do que está em ``roots``, igual para dois arquivos que só diferem na numeração.

    Com ``pages``, resume só o que desenha cada página, na ordem, sem os metadados. ``swapped``
    troca o resumo de cada imagem pelo da versão limpa dela, já conferida pelo limpador de imagens.
    """
    from pypdf.generic import DictionaryObject, StreamObject

    digest, numbers, stack = hashlib.sha256(), {}, []
    for root in reversed(roots):
        if pages is None:
            stack.append(root.indirect_reference)
            continue
        annotations = _resolve(root.get("/Annots")) or ()
        stack.append(b"fim da pagina, %d anotacoes" % len(annotations))
        stack += [root.raw_get(key) for key in reversed(_PAGE_KEYS) if key in root]
    while stack:
        value = stack.pop()
        if type(value) is bytes:
            digest.update(b"%d:" % len(value) + value)
            continue
        reference = _key(value)
        if reference is not None:
            if reference in numbers:
                digest.update(b"R%d " % numbers[reference])
                continue
            numbers[reference] = len(numbers)
        target = _resolve(value)
        entries = _entries(target)
        if not isinstance(target, DictionaryObject):
            digest.update(b"[%d " % len(entries) if entries else _scalar(target))
            stack += [item for _key_, item in reversed(entries)]
            continue
        if pages is not None and target.get("/Type") == "/Page":
            digest.update(b"P ")
            continue
        digest.update(b"<<")
        stack.append(b">>")
        for key, item in sorted(entries, reverse=True):
            inner = _resolve(item)
            absent = inner is None or key == "/Length"
            if absent or (pages is not None and _unwanted(key, inner, _key(item), pages)):
                continue
            stack += [item, str(key).encode("utf-8", "surrogatepass")]
        if isinstance(target, StreamObject):
            data = _sha(target._data)
            digest.update((swapped or {}).get(data, data))
    return digest.hexdigest()


def _scalar(value: Any) -> bytes:
    if value is None:
        return b"null "
    raw = getattr(value, "original_bytes", None)
    if raw is not None:
        return b"(%d:" % len(raw) + raw
    buffer = io.BytesIO()
    value.write_to_stream(buffer)
    return buffer.getvalue() + b" "


def _verify(copy: Any, count: int, original: str, written: str) -> None:
    """Relê a cópia do disco: sem metadados, sem objetos soltos e com as mesmas páginas."""
    pages = _page_numbers(copy.pages) | _templates(copy.root_object)
    seen: set[tuple[int, int]] = set()
    for key, reference, target in _walk(copy.root_object, seen):
        reason = _unwanted(key, target, reference, pages)
        if reason:
            raise CleanError(f"A conferência ainda achou dados na cópia ({reason}).")
    stored = {number for section in copy.xref.values() for number in section}
    loose = stored - {number for number, _generation in seen}
    if loose or copy.xref_objStm or {"/Info", "/ID"} & copy.trailer.keys():
        raise CleanError("A conferência ainda achou dados soltos na cópia. Nada foi salvo.")
    same = (
        len(copy.pages) == count
        and _digest(list(copy.pages), pages) == original
        and _digest([copy.root_object]) == written
    )
    if not same:
        raise CleanError(_NOT_VERIFIED)


# Anotações que são comentário de alguém. Links e campos de formulário não são.
_COMMENTS = {
    *("/Text", "/FreeText", "/Highlight", "/Underline", "/Squiggly", "/StrikeOut", "/Stamp"),
    *("/Ink", "/Line", "/Square", "/Circle", "/Polygon", "/PolyLine", "/Caret", "/Redact"),
    *("/FileAttachment", "/Sound"),
}
_MEDIA = {"/RichMedia", "/Movie", "/Screen", "/3D", "/Sound"}
_CATALOG_KEYS = {
    *("/Type", "/Version", "/Extensions", "/Pages", "/PageLabels", "/Names", "/Dests"),
    *("/ViewerPreferences", "/PageLayout", "/PageMode", "/Outlines", "/Threads", "/OpenAction"),
    *("/AA", "/URI", "/AcroForm", "/StructTreeRoot", "/MarkInfo", "/Lang", "/OutputIntents"),
    *("/OCProperties", "/Perms", "/Legal", "/Requirements", "/Collection", "/NeedsRendering"),
    *("/DSS", "/AF", "/DPartRoot"),
}
_PAGE_FIELDS = {
    *("/Type", "/Parent", "/Resources", "/MediaBox", "/CropBox", "/BleedBox", "/TrimBox"),
    *("/ArtBox", "/BoxColorInfo", "/Contents", "/Rotate", "/Group", "/Thumb", "/B", "/Dur"),
    *("/Trans", "/Annots", "/AA", "/StructParents", "/PZ", "/SeparationInfo", "/Tabs"),
    *("/TemplateInstantiated", "/PresSteps", "/UserUnit", "/VP", "/AF", "/OutputIntents"),
    *("/DPart", "/ID"),
}


@dataclass
class _Seen:
    """O que se achou numa volta completa pelo documento."""

    comments: Counter[str] = field(default_factory=Counter)  # por autor
    files: list[str] = field(default_factory=list)
    links: list[str] = field(default_factory=list)
    layers: list[str] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)
    scripts: int = 0
    fields: int = 0
    media: int = 0
    pictures: int = 0


def _look(copy: Any) -> _Seen:
    from pypdf.generic import DictionaryObject

    seen = _Seen()
    for _name, _reference, target in _walk(copy.root_object, set()):
        if not isinstance(target, DictionaryObject):
            continue
        kind, subtype = _resolve(target.get("/Type")), _resolve(target.get("/Subtype"))
        if "/Rect" in target and subtype in _COMMENTS:
            seen.comments[_text(target.get("/T"))] += 1
        seen.media += "/Rect" in target and subtype in _MEDIA
        if "/EF" in target:
            seen.files.append(_text(target.get("/UF")) or _text(target.get("/F")))
        elif kind == "/Filespec" or target.get("/S") in ("/Launch", "/GoToR", "/GoToE"):
            place = _resolve(target.get("/F"))
            if isinstance(place, str | bytes) or "/UF" in target:
                seen.links.append(_text(target.get("/UF")) or _text(place))
        seen.scripts += "/JS" in target
        seen.fields += "/FT" in target
        if kind == "/OCG":
            seen.layers.append(_text(target.get("/Name")))
        seen.pictures += _is_image(target) and any(
            name in ("/JPXDecode", "/DCTDecode", "/DCT") for name in _filters(target)
        )
        if kind == "/Page":
            seen.unknown += target.keys() - _PAGE_FIELDS
    seen.unknown += copy.root_object.keys() - _CATALOG_KEYS
    return seen


def _text(value: Any) -> str:
    value = _resolve(value)
    if isinstance(value, bytes):
        value = value.decode("latin-1")
    return str(value) if isinstance(value, str) else ""


def _amount(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


def _remaining(copy: Any) -> list[Finding]:
    """O que continua no arquivo gravado e pode identificar alguém."""
    seen = _look(copy)
    found = [
        Finding(
            "Comentários" if author else "Comentários sem autor",
            f"{count}, de {author}" if author else str(count),
        )
        for author, count in seen.comments.items()
    ]
    found += [Finding("Arquivo anexado, com os metadados dele", item) for item in seen.files]
    found += [Finding("Vínculo com outro arquivo", item) for item in seen.links]
    form = _resolve(copy.root_object.get("/AcroForm"))
    if form is not None:
        fields = _amount(seen.fields, "campo", "campos")
        found.append(Finding("Formulário, com o que foi preenchido", fields))
        if "/XFA" in form:
            found.append(Finding("Formulário XFA, com dados próprios"))
    if seen.scripts:
        found.append(Finding("JavaScript", _amount(seen.scripts, "trecho", "trechos")))
    if seen.media:
        found.append(Finding("Áudio, vídeo ou 3D", _amount(seen.media, "item", "itens")))
    found += [Finding("Camada", item) for item in seen.layers]
    found += [Finding("Campo fora do padrão", item) for item in sorted(set(seen.unknown))]
    if hidden := len(_templates(copy.root_object)):
        found.append(Finding("Páginas-modelo ocultas", str(hidden)))
    counts: Counter[str] = Counter()
    refused = seen.pictures
    for image in _jpegs(copy.root_object):
        result = clean_embedded(image._data)
        if result.data != image._data:
            raise CleanError("A conferência ainda achou dados numa imagem do PDF.")
        refused -= not result.refused
        counts.update(result.remaining)
    if refused:
        found.append(
            Finding("Imagem que não foi limpa por dentro", _amount(refused, "imagem", "imagens"))
        )
    found += [
        Finding(f"{name}, em imagem do PDF", _amount(count, "imagem", "imagens"))
        for name, count in counts.items()
    ]
    return found


def _tidy(findings: list[Finding]) -> tuple[Finding, ...]:
    unique = list(dict.fromkeys(findings))
    if len(unique) > MAX_FINDINGS:
        extra = len(unique) - MAX_FINDINGS
        unique[MAX_FINDINGS:] = [Finding("Outros itens", f"mais {extra}")]
    return tuple(unique)
