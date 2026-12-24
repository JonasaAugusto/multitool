"""Lê o PDF por página, sem Qt e sem IA: nenhuma página some sem aviso.

O PDF é aberto num processo separado, com teto de memória e prazo por página: um arquivo hostil é
encerrado sem travar quem chamou. Scripts, links e anexos do PDF nunca são executados nem abertos.
Usa multiprocessing com "spawn": o programa que chama precisa da guarda
``if __name__ == "__main__":``. Tudo aqui bloqueia: chame fora da thread da interface.
"""

from __future__ import annotations

import io
import re
import signal
import tempfile
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from itertools import islice
from pathlib import Path
from typing import Any

from featherbox_kit import inference, processes
from featherbox_kit.ocr import layout, runner
from featherbox_kit.quotes import find_quote

from . import logic
from .logic import SummaryError

MAX_PAGES = 2000
MAX_CHARS = 3_000_000
PAGE_SECONDS = 45  # sem notícia por esse tempo, a página é dada como perdida
MAX_BREAKS = 3  # páginas que podem travar ou derrubar a leitura antes de desistir das seguintes
MIN_LETTERS = 200  # com menos que isso, imagem em metade da página é digitalização
_HIGHLIGHT = (255, 214, 0)
_MAX_SIDE = 20_000  # pixels: uma página fininha não vira uma tira sem fim
_MAX_OBJECTS = 2000  # desenhos olhados por página à procura de imagem
OCR_BATCH = 10  # imagens no disco ao mesmo tempo
OCR_DPI = 200
MAX_PIXELS = 25_000_000  # por página
MEMORY_LIMIT = 1536 * 1024 * 1024

_STOPPED = "O reconhecimento das páginas digitalizadas parou:"

Progress = Callable[[int, int], None]  # páginas prontas, total


class Cancelled(SummaryError):
    pass


class _Broken(Exception):
    """O processo travou, caiu ou ficou sem memória."""


@dataclass(frozen=True)
class PageText:
    number: int
    text: str
    origin: str  # "texto" | "ocr" | "vazia" | "falhou"
    scanned: bool = False  # há conteúdo em imagem que o texto não traz; só o OCR lê


@dataclass(frozen=True)
class Document:
    source: str
    pages: tuple[PageText, ...]
    paged: bool  # False em HTML e texto: não há página para citar
    warnings: tuple[str, ...] = ()

    @property
    def text(self) -> str:
        return "\n\n".join(page.text for page in self.pages if page.text)


def from_text(document: logic.Document) -> Document:
    """HTML ou texto, já extraído por ``logic``, no mesmo formato do PDF."""
    warnings = ()
    if document.truncated:
        size = _number(len(document.text))
        warnings = (f"O conteúdo era grande demais: só os primeiros {size} caracteres ficaram.",)
    return Document(document.source, (PageText(1, document.text, "texto"),), False, warnings)


def read_pdf(
    data: bytes,
    source: str,
    *,
    cancel: threading.Event | None = None,
    on_progress: Progress | None = None,
) -> Document:
    """O texto de cada página. A que não pôde ser lida vem como "falhou" e entra nos avisos.

    As que passam dos limites não vêm em ``pages``: os avisos dizem quais ficaram de fora.
    """
    _check_size(data)
    pages: list[PageText] = []
    info: dict[str, Any] = {}
    options = {"max_pages": MAX_PAGES, "chars": MAX_CHARS}

    def on_page(number: int, value: Any) -> None:
        options["chars"] -= len(value[0]) if value else 0
        pages.append(PageText(number, *(value or ("", "falhou"))))
        if on_progress is not None:
            on_progress(len(pages), min(info["total"], MAX_PAGES))

    _run_pages(data, "read", None, options, info, on_page, cancel)
    total, cut = info["total"], info.get("cut")
    if not pages:
        raise SummaryError(f"A primeira página passa do limite de {_number(MAX_CHARS)} caracteres.")
    if all(page.origin == "falhou" for page in pages):
        raise SummaryError("Não foi possível ler nenhuma página do PDF.")
    if all(page.origin == "vazia" and not page.scanned for page in pages):
        raise SummaryError("O PDF não tem texto: todas as páginas estão em branco.")
    notes = []
    if total > len(pages):
        limit = f"{_number(MAX_CHARS)} caracteres" if cut else f"{_number(MAX_PAGES)} páginas"
        missing = _span(len(pages) + 1, total)
        notes.append(f"O PDF passa do limite de {limit}. Ficaram de fora as páginas: {missing}.")
    if info["form"]:
        notes.append(
            "O PDF tem formulário: o que foi preenchido nos campos pode não ter sido lido."
        )
    return Document(source, tuple(pages), True, (*notes, *_page_warnings(pages)))


def pages_to_ocr(document: Document) -> tuple[int, ...]:
    """As páginas com conteúdo em imagem que ainda não passaram pelo OCR."""
    return tuple(_pending(document.pages))


def _pending(pages: Iterable[PageText]) -> list[int]:
    return [p.number for p in pages if p.scanned and p.origin in ("texto", "vazia")]


def read_scans(
    data: bytes,
    document: Document,
    numbers: Iterable[int],
    folder: Path,
    *,
    cancel: threading.Event | None = None,
    on_progress: Progress | None = None,
    extract: Callable[..., list[runner.Document]] = runner.extract,
) -> Document:
    """Reconhece, neste computador, o texto das páginas pedidas.

    Cancelar não é erro: volta o documento com as páginas prontas, e as outras continuam em
    ``pages_to_ocr``. As imagens ficam numa subpasta de ``folder``, apagada no fim.
    """
    _check_size(data)
    pages = {page.number: page for page in document.pages}
    wanted = sorted(set(numbers))
    if not document.paged or any(number not in pages for number in wanted):
        raise SummaryError("A página pedida não está neste documento.")
    cancel = cancel or threading.Event()
    left = MAX_CHARS - sum(len(page.text) for page in pages.values())
    stopped, worked = "", False
    silent: list[int] = []
    for start in range(0, len(wanted), OCR_BATCH):
        batch = wanted[start : start + OCR_BATCH]

        def report(done: int, start: int = start) -> None:
            if on_progress is not None:
                on_progress(start + done, len(wanted))

        try:
            texts = _read_batch(data, batch, folder, cancel, report, extract, worked)
        except (Cancelled, runner.Cancelled):
            break
        except (SummaryError, runner.OcrError) as error:
            stopped = f"{_STOPPED} {error}"
            break
        worked = worked or any(text is not None for text in texts.values())
        for number in batch:
            page, text = pages[number], texts[number]
            if text is None:
                pages[number] = replace(page, origin="falhou")
            elif not text:  # nada a reconhecer: fica o que o PDF já trazia
                silent.append(number)
                origin = "texto" if page.text else "vazia"
                pages[number] = replace(page, origin=origin, scanned=False)
            elif len(text) - len(page.text) > left:
                stopped = f"{_STOPPED} limite de {_number(MAX_CHARS)} caracteres."
                break
            else:
                left -= len(text) - len(page.text)
                pages[number] = PageText(number, text, "ocr", page.scanned)
        if stopped:
            break
        report(len(batch))
    old = _page_warnings(document.pages)
    notes = [w for w in document.warnings if w not in old and not w.startswith(_STOPPED)]
    if silent:  # foto, folha em branco ou imagem que o leitor de PDF não conseguiu desenhar
        notes.append(
            f"O reconhecimento não achou texto nestas páginas; confira: {_ranges(silent)}."
        )
    result = tuple(pages[page.number] for page in document.pages)
    notes += [*_page_warnings(result), *([stopped] if stopped else [])]
    return replace(document, pages=result, warnings=tuple(notes))


def _read_batch(
    data: bytes,
    batch: list[int],
    folder: Path,
    cancel: threading.Event,
    report: Callable[[int], None],
    extract: Callable[..., list[runner.Document]],
    worked: bool,
) -> dict[int, str | None]:
    """O texto de cada página; None é a que não pôde ser desenhada ou reconhecida.

    Se o lote inteiro falha, tenta uma imagem por vez. ``worked`` diz se o OCR já leu alguma página:
    sem isso, a falha pode ser do próprio OCR, e o erro sobe em vez de condenar as páginas.
    """
    texts: dict[int, str | None] = dict.fromkeys(batch)
    with tempfile.TemporaryDirectory(
        prefix="paginas-", dir=folder, ignore_cleanup_errors=True
    ) as images:
        files: dict[int, Path] = {}

        def on_page(number: int, name: str | None) -> None:
            if name:
                files[number] = Path(images, name)

        options = {"folder": images, "dpi": OCR_DPI, "pixels": MAX_PIXELS}
        _run_pages(data, "draw", batch, options, {}, on_page, cancel)
        if not files:
            return texts
        done = 0

        def read(sources: list[Path]) -> list[runner.Document]:
            return extract(
                sources,
                on_status=lambda status: report(done + int(status.fraction * len(sources))),
                cancel=cancel,
            )

        def keep(number: int, found: runner.Document) -> None:
            if not found.error:
                texts[number] = "\n\n".join(layout.to_text(p.items) for p in found.pages).strip()

        try:
            for number, found in zip(files, read(list(files.values())), strict=True):
                keep(number, found)
            return texts
        except runner.Cancelled:
            raise
        except runner.OcrError:
            if len(files) == 1 and not worked:
                raise
        if len(files) == 1:
            return texts
        for number, file in files.items():
            try:
                keep(number, read([file])[0])
                worked = True
            except runner.Cancelled:
                raise
            except runner.OcrError:
                if not worked and done + 1 >= min(3, len(files)):
                    raise
            done += 1
    return texts


def render_page(
    data: bytes, number: int, quote: str = "", *, width: int = 900
) -> tuple[bytes, bool]:
    """PNG da página e se o trecho foi destacado nela.

    Página reconhecida por OCR não tem texto a localizar: vem sem destaque. O PDF não muda.
    """
    _check_size(data)
    if number < 1 or width < 1:
        raise SummaryError("Essa página não existe no PDF.")
    found: list[tuple[bytes, bool] | None] = []

    def on_message(kind: str, value: Any) -> None:
        if kind == "image":
            found.append(value)

    task = {"job": "show", "data": data, "number": number, "quote": quote}
    try:
        _run(task | {"width": width, "pixels": MAX_PIXELS}, on_message, None)
    except _Broken:
        pass
    if not found or found[0] is None:
        raise SummaryError(f"Não foi possível desenhar a página {_number(number)}.")
    return found[0]


def _check_size(data: bytes) -> None:
    if len(data) > logic.MAX_FILE_BYTES:
        raise SummaryError(f"PDF grande demais (limite de {logic.MAX_FILE_BYTES // 1048576} MB).")


def _number(value: int) -> str:
    return f"{value:,}".replace(",", ".")


def _ranges(numbers: Iterable[int]) -> str:
    """1, 2, 3 e 7 viram "1 a 3, 7"."""
    groups: list[list[int]] = []
    for number in sorted(numbers):
        if groups and number == groups[-1][1] + 1:
            groups[-1][1] = number
        else:
            groups.append([number, number])
    return ", ".join(_span(first, last) for first, last in groups)


def _span(first: int, last: int) -> str:
    return _number(first) if first == last else f"{_number(first)} a {_number(last)}"


def _page_warnings(pages: Iterable[PageText]) -> tuple[str, ...]:
    """Avisos que dependem só do estado das páginas."""
    pages = tuple(pages)
    found = []
    if failed := [page.number for page in pages if page.origin == "falhou"]:
        found.append(f"Páginas que não puderam ser lidas: {_ranges(failed)}.")
    if pending := _pending(pages):
        found.append(f"Páginas digitalizadas, ainda sem reconhecimento: {_ranges(pending)}.")
    return tuple(found)


# -- processo separado: lado de quem chama -----------------------------------
def _run(
    task: dict[str, Any], on_message: Callable[[str, Any], None], cancel: threading.Event | None
) -> None:
    """Roda ``_work``. Levanta Cancelled, SummaryError (PDF recusado) ou _Broken."""
    cancel = cancel or threading.Event()
    stop, ended = threading.Event(), threading.Event()
    last = [time.monotonic()]
    refused: list[str] = []

    def message(kind: str, value: Any) -> None:
        last[0] = time.monotonic()
        if kind == "refused":
            refused.append(value)
        else:
            on_message(kind, value)

    def watch() -> None:
        while not ended.wait(0.1):
            if cancel.is_set() or time.monotonic() - last[0] > PAGE_SECONDS:
                stop.set()
                return

    if cancel.is_set():
        raise Cancelled("Leitura cancelada.")
    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    try:
        processes.run_process(
            _work, task | {"memory": MEMORY_LIMIT}, on_message=message, cancel=stop, name="leitura"
        )
    except processes.ProcessError:
        if cancel.is_set():
            raise Cancelled("Leitura cancelada.") from None
        raise _Broken from None
    finally:
        ended.set()
        watcher.join()
    if refused:
        raise SummaryError(refused[0])


def _run_pages(
    data: bytes,
    job: str,
    numbers: Iterable[int] | None,
    options: dict[str, Any],
    info: dict[str, Any],
    on_page: Callable[[int, Any], None],
    cancel: threading.Event | None,
) -> None:
    """Chama ``on_page(número, valor)`` para cada página, em ordem; None é página perdida.

    A página que trava ou derruba o processo é pulada, e a leitura continua na seguinte.
    ``numbers=None`` são todas. ``info`` recebe o que se sabe do PDF antes da primeira página.
    """
    pending = None if numbers is None else list(numbers)
    breaks = 0

    def message(kind: str, value: Any) -> None:
        nonlocal pending
        if kind == "info":
            info.update(value)
            if pending is None:
                pending = list(range(1, min(value["total"], MAX_PAGES) + 1))
        elif kind == "cut":  # o limite de caracteres acabou nesta página
            info["cut"] = value
            pending.clear()
        elif kind == "page":
            pending.remove(value[0])
            on_page(*value)

    while pending is None or pending:
        try:
            _run({"job": job, "data": data, "numbers": pending, **options}, message, cancel)
            return
        except _Broken:
            if not info:
                raise SummaryError(
                    "O PDF não pôde ser aberto: a leitura travou ou faltou memória."
                ) from None
            breaks += 1
            lost = pending[:1] if breaks <= MAX_BREAKS else pending[:]
            del pending[: len(lost)]
            for number in lost:
                on_page(number, None)


# -- processo separado: lado de dentro ---------------------------------------
class _Refused(Exception):
    pass


class _Full(Exception):
    pass


def _work(queue: Any, task: dict[str, Any]) -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # quem encerra este processo é o principal
    inference.limit_memory(task["memory"])
    try:
        document = _open(task["data"])
        try:
            _JOBS[task["job"]](queue, document, task)
        finally:
            document.close()
    except _Refused as error:
        queue.put(("refused", str(error)))
    except Exception as error:  # só o tipo: a mensagem pode citar o conteúdo
        queue.put(("error", type(error).__name__))
        return
    queue.put(("done", None))


def _open(data: bytes) -> Any:
    import pypdfium2 as pdfium
    import pypdfium2.raw as pdfium_c

    try:
        document = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as error:
        if error.err_code == pdfium_c.FPDF_ERR_PASSWORD:
            raise _Refused("O PDF está protegido por senha.") from None
        raise _Refused("Não foi possível ler o PDF (arquivo inválido ou corrompido).") from None
    if len(document) == 0:
        raise _Refused("O PDF não tem páginas.")
    return document


def _read(queue: Any, document: Any, task: dict[str, Any]) -> None:
    import pypdfium2 as pdfium

    total, left = len(document), task["chars"]
    queue.put(("info", {"total": total, "form": bool(document.get_formtype())}))
    for number in task["numbers"] or range(1, min(total, task["max_pages"]) + 1):
        try:
            page = document[number - 1]
            try:
                value = _read_page(page, left)
            finally:
                page.close()
        except (pdfium.PdfiumError, MemoryError):
            value = None
        except _Full:
            queue.put(("cut", number))
            return
        left -= len(value[0]) if value else 0
        queue.put(("page", (number, value)))


def _read_page(page: Any, limit: int) -> tuple[str, str, bool]:
    textpage = page.get_textpage()
    try:
        if textpage.count_chars() > limit:
            raise _Full
        text = _clean(textpage.get_text_range())
    finally:
        textpage.close()
    return text, "texto" if text else "vazia", _is_scan(page, sum(map(str.isalnum, text)))


def _is_scan(page: Any, letters: int) -> bool:
    """Imagem em metade da página ou mais e pouco texto; ou desenho sem texto nenhum."""
    import pypdfium2.raw as pdfium_c

    if letters >= MIN_LETTERS:
        return False
    if not letters and pdfium_c.FPDFPage_GetAnnotCount(page) > 0:
        return True
    left, bottom, right, top = page.get_bbox()
    covered = 0.0
    for index, item in enumerate(page.get_objects(max_depth=1)):
        if not letters or index >= _MAX_OBJECTS:
            return True  # letra desenhada em curvas não é texto; na dúvida, o OCR confere
        if item.type == pdfium_c.FPDF_PAGEOBJ_FORM:
            inside = page.get_objects(form=item, max_depth=4, level=1)
            picture = any(
                i.type == pdfium_c.FPDF_PAGEOBJ_IMAGE for i in islice(inside, _MAX_OBJECTS)
            )
        else:
            picture = item.type == pdfium_c.FPDF_PAGEOBJ_IMAGE
        if picture:
            x1, y1, x2, y2 = item.get_bounds()
            width = min(right, x2) - max(left, x1)
            height = min(top, y2) - max(bottom, y1)
            covered += max(0.0, width) * max(0.0, height)
    return covered >= (right - left) * (top - bottom) / 2


def _clean(text: str) -> str:
    # O pdfium marca com U+FFFE (ou U+0002) o hífen do fim da linha e já junta as duas linhas.
    text = re.sub(r"(?<=[^\W\d_])[\ufffe\x02](?=[^\W\d_])", "", text)
    text = re.sub(r"[\ufffe\x02]", "-", text).replace("\x00", "")
    text = re.sub(r"[ \t\xa0]+", " ", text)
    text = re.sub(r" ?\r?\n ?", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _draw(queue: Any, document: Any, task: dict[str, Any]) -> None:
    """Uma imagem PNG por página, em ``folder``."""
    import pypdfium2 as pdfium

    queue.put(("info", {"total": len(document)}))
    for number in task["numbers"]:
        name = f"pagina-{number:04d}.png"
        try:
            page = document[number - 1]
            try:
                image = _image(page, task["dpi"] / 72, task["pixels"])
                image.save(Path(task["folder"], name), "PNG", compress_level=1)
            finally:
                page.close()
        except (pdfium.PdfiumError, MemoryError, ValueError):
            name = None
        queue.put(("page", (number, name)))


def _image(page: Any, scale: float, pixels: int) -> Any:
    """A página desenhada, em RGB; a escala diminui se a imagem passar do limite."""
    width, height = page.get_size()
    if not (width > 0 and height > 0):
        raise ValueError("página sem tamanho")
    scale = min(scale, (pixels / (width * height)) ** 0.5, _MAX_SIDE / max(width, height))
    bitmap = page.render(scale=scale)
    try:
        return bitmap.to_pil().convert("RGB")
    finally:
        bitmap.close()


def _show(queue: Any, document: Any, task: dict[str, Any]) -> None:
    import pypdfium2 as pdfium
    from PIL import Image

    number = task["number"]
    if number > len(document):
        raise _Refused("Essa página não existe no PDF.")
    try:
        page = document[number - 1]
        try:
            image = _image(page, task["width"] / max(page.get_width(), 1), task["pixels"])
            boxes = _quote_boxes(page, task["quote"], image.size) if task["quote"] else []
        finally:
            page.close()
    except (pdfium.PdfiumError, MemoryError, ValueError):
        queue.put(("image", None))
        return
    for box in boxes:
        area = image.crop(box)
        image.paste(Image.blend(area, Image.new("RGB", area.size, _HIGHLIGHT), 0.4), box)
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    queue.put(("image", (buffer.getvalue(), bool(boxes))))


def _quote_boxes(page: Any, quote: str, size: tuple[int, int]) -> list[tuple[int, int, int, int]]:
    """Onde o trecho está na imagem, uma faixa por linha; vazio se ele não estiver na página."""
    import ctypes

    import pypdfium2.raw as pdfium_c

    textpage = page.get_textpage()
    try:
        if textpage.count_chars() > MAX_CHARS:
            return []
        text = textpage.get_text_range()
        match = find_quote(text, quote)
        if match is None:
            return []
        # O pdfium conta em UTF-16 e tem uma lista própria de caracteres.
        first, last = (
            pdfium_c.FPDFText_GetCharIndexFromTextIndex(
                textpage, len(text[:index].encode("utf-16-le", "surrogatepass")) // 2
            )
            for index in (match.start, match.end - 1)
        )
        count = last - first + 1
        if first < 0 or count < 1 or textpage.get_text_range(first, count) != match.text:
            return []  # melhor nenhum destaque do que um no lugar errado
        boxes = []
        for index in range(textpage.count_rects(first, count)):
            left, bottom, right, top = textpage.get_rect(index)
            corners = []
            for x, y in ((left, top), (right, bottom)):
                across, down = ctypes.c_int(), ctypes.c_int()
                # Leva em conta a rotação e o recorte da página.
                pdfium_c.FPDF_PageToDevice(page, 0, 0, *size, 0, x, y, across, down)
                corners.append((across.value, down.value))
            (x1, y1), (x2, y2) = corners
            box = (
                max(0, min(x1, x2) - 2),
                max(0, min(y1, y2) - 2),
                min(size[0], max(x1, x2) + 2),
                min(size[1], max(y1, y2) + 2),
            )
            if box[0] < box[2] and box[1] < box[3]:
                boxes.append(box)
        return boxes
    finally:
        textpage.close()


_JOBS = {"read": _read, "draw": _draw, "show": _show}
