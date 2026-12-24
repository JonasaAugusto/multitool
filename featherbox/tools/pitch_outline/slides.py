"""Exportação da estrutura para PPTX, no próprio computador. O python-pptx só carrega no uso."""

from __future__ import annotations

import math
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from featherbox_kit.chunks import split_text

from .logic import InputError, Outline

MAX_CHARS = 200_000  # o Markdown editado não tem outro teto
CONTINUED = " (continuação)"
SLIDE_CHARS = 380  # mais texto que isso continua em outro slide
SLIDE_TOPICS = 7
TOPIC_SIZES = (28, 24, 20, 18)
TITLE_SIZES = (36, 32, 28, 24)
COVER_SIZES = (48, 40, 32, 28)

_POINT = 12_700  # EMU, a unidade do PowerPoint
_WIDTH, _HEIGHT = 960, 540  # pontos: 16:9
_INSET = 7.2  # margem interna que o PowerPoint põe em cada lado da caixa
_LINE, _SPACE_AFTER, _INDENT = 1.2, 8, 24
_NAMESPACE = "{http://schemas.openxmlformats.org/drawingml/2006/main}"


@dataclass(frozen=True)
class _Box:
    left: int
    top: int
    width: int
    height: int


_COVER_TITLE = _Box(72, 120, 816, 150)
_COVER_HOOK = _Box(72, 284, 816, 160)
_TITLE = _Box(48, 28, 864, 88)
_BODY = _Box(48, 128, 864, 376)


@dataclass(frozen=True)
class _Page:
    title: str
    topics: tuple[str, ...]
    notes: str = ""


def to_pptx(outline: Outline, *, now: datetime) -> bytes:
    """PPTX em 16:9: capa, um slide por item e o objetivo nas anotações do orador.

    O texto entra só como texto, sem link, imagem, macro nem fórmula. ``now`` vai nas propriedades;
    autor e comentários ficam vazios. O que não cabe num slide continua no seguinte.
    """
    if not outline.slides:
        raise InputError("Não há nenhum slide para exportar.")
    texts = [outline.title, outline.hook, *outline.tips]
    texts += [text for slide in outline.slides for text in (slide.title, slide.goal, *slide.topics)]
    if sum(map(len, texts)) > MAX_CHARS:
        raise InputError(f"Texto grande demais para exportar (máximo de {MAX_CHARS} caracteres).")

    import pptx

    presentation = pptx.Presentation()
    _widen(presentation)
    _drop_leftovers(presentation)
    title, rest = _heading(outline.title, _COVER_TITLE, COVER_SIZES)
    hook = split_text(_clean(outline.hook), SLIDE_CHARS)
    cover = presentation.slides.add_slide(presentation.slide_layouts[0])
    _write(cover.shapes.title, _COVER_TITLE, [title], COVER_SIZES)
    if hook:
        _write(cover.placeholders[1], _COVER_HOOK, hook[:1], TOPIC_SIZES)
    else:
        _remove(cover.placeholders[1])
    pages = _pages(outline.title, (*rest, *hook[1:]), continued=True) if rest or hook[1:] else []
    for slide in outline.slides:
        goal = _clean(slide.goal)
        pages += _pages(slide.title, slide.topics, f"Objetivo: {goal}" if goal else "")
    if tips := [f"- {tip}" for tip in map(_clean, outline.tips) if tip]:
        last = pages[-1]
        notes = "\n".join(filter(None, (last.notes, "Dicas:", *tips)))
        pages[-1] = _Page(last.title, last.topics, notes)
    for page in pages:
        _add(presentation, page)
    return _save(presentation, _clean(outline.title), now)


def _clean(text: str) -> str:
    """Sem o que o XML não aceita nem o que inverte a ordem em que o texto aparece."""
    kept = []
    for char in text:
        if char.isspace():
            kept.append(" ")
        elif unicodedata.category(char) not in ("Cc", "Cs") and not (
            ord(char) & 0xFFFE == 0xFFFE
            or "\u202a" <= char <= "\u202e"
            or "\u2066" <= char <= "\u2069"
        ):
            kept.append(char)
    return "".join(kept).strip()


# -- divisão em slides ---------------------------------------------------------
def _pages(
    title: str, topics: Sequence[str], notes: str = "", *, continued: bool = False
) -> list[_Page]:
    suffix = CONTINUED if continued else ""
    head, rest = _heading(title, _TITLE, TITLE_SIZES, suffix)
    again, _ = _heading(title, _TITLE, TITLE_SIZES, CONTINUED)
    # O título da capa já foi repetido inteiro por quem chamou.
    pieces = [] if continued else list(rest)
    for topic in filter(None, map(_clean, topics)):
        pieces += split_text(topic, SLIDE_CHARS)
    groups: list[list[str]] = [[]]
    for piece in pieces:
        group = [*groups[-1], piece]
        fits = _lines_height(group, TOPIC_SIZES[-1], _BODY) <= _room(_BODY)
        if groups[-1] and (
            len(group) > SLIDE_TOPICS or sum(map(len, group)) > SLIDE_CHARS or not fits
        ):
            groups.append([piece])
        else:
            groups[-1] = group
    return [
        _Page(again if index else head, tuple(group), "" if index else notes)
        for index, group in enumerate(groups)
    ]


def _heading(
    text: str, box: _Box, sizes: Sequence[int], suffix: str = ""
) -> tuple[str, tuple[str, ...]]:
    """Título que cabe na caixa; se precisou encurtar, também o texto inteiro, para o corpo."""
    text = _clean(text)
    if _fits([text + suffix], sizes[-1], box):
        return text + suffix, ()
    size = len(text)
    while size > 1 and not _fits([text[:size].rstrip() + "…" + suffix], sizes[-1], box):
        size = size * 9 // 10
    space = text.rfind(" ", 0, size)
    short = text[: space if space > size // 2 else size]
    while short and unicodedata.category(text[len(short)])[0] == "M":  # acento da última letra
        short = short[:-1]
    return short.rstrip() + "…" + suffix, (text,)


def _room(box: _Box) -> float:
    return box.height - _INSET


def _fits(paragraphs: Sequence[str], size: int, box: _Box) -> bool:
    return _lines_height(paragraphs, size, box) <= _room(box)


def _lines_height(paragraphs: Sequence[str], size: int, box: _Box) -> float:
    width = box.width - 2 * _INSET - _INDENT
    return sum(_lines(text, size, width) * size * _LINE + _SPACE_AFTER for text in paragraphs)


def _lines(text: str, size: int, width: float) -> int:
    """Linhas ocupadas, com folga: a fonte pode ser outra no computador de quem abre."""
    lines, used = 1, 0.0
    space = size * 0.3
    for word in text.split(" "):
        length = sum(map(_char_width, word)) * size
        if used and used + space + length > width:
            lines, used = lines + 1, 0.0
        used += (space if used else 0) + length
        if used > width:  # palavra maior que a linha
            extra = math.ceil(used / width) - 1
            lines, used = lines + extra, used - extra * width
    return lines


def _char_width(char: str) -> float:
    if unicodedata.category(char)[0] == "M":
        return 0.0
    if unicodedata.east_asian_width(char) in "WF" or ord(char) > 0xFFFF:
        return 1.25
    if char in "mwMW@%&…—":
        return 0.95
    return 0.72 if char.isupper() else 0.56


# -- arquivo -------------------------------------------------------------------
def _widen(presentation: Any) -> None:
    """O modelo do python-pptx é 4:3; alarga também os layouts, usados em slides novos."""
    ratio = _WIDTH * _POINT / presentation.slide_width
    presentation.slide_width, presentation.slide_height = _WIDTH * _POINT, _HEIGHT * _POINT
    master = presentation.slide_master
    for page in (master, *master.slide_layouts):
        for shape in page.shapes:
            if shape.element.find(f".//{_NAMESPACE}xfrm") is not None:  # os outros herdam
                shape.left, shape.width = int(shape.left * ratio), int(shape.width * ratio)


def _drop_leftovers(presentation: Any) -> None:
    """Tira a miniatura e a configuração de impressora que vêm no modelo."""
    for part in (presentation.part, presentation.part.package):
        relations = part.rels if hasattr(part, "rels") else part._rels
        for key, relation in list(relations.items()):
            if relation.reltype.endswith(("/thumbnail", "/printerSettings")):
                relations.pop(key)


def _add(presentation: Any, page: _Page) -> None:
    slide = presentation.slides.add_slide(presentation.slide_layouts[1])
    _write(slide.shapes.title, _TITLE, [page.title], TITLE_SIZES)
    if page.topics:
        _write(slide.placeholders[1], _BODY, page.topics, TOPIC_SIZES)
    else:
        _remove(slide.placeholders[1])
    if page.notes:
        slide.notes_slide.notes_text_frame.text = page.notes


def _remove(shape: Any) -> None:
    """Marcador vazio mostraria "Clique para adicionar texto" a quem edita."""
    shape.element.getparent().remove(shape.element)


def _write(shape: Any, box: _Box, paragraphs: Sequence[str], sizes: Sequence[int]) -> None:
    from pptx.enum.dml import MSO_THEME_COLOR
    from pptx.enum.lang import MSO_LANGUAGE_ID
    from pptx.enum.text import MSO_AUTO_SIZE, MSO_VERTICAL_ANCHOR, PP_ALIGN
    from pptx.util import Pt

    shape.left, shape.top = Pt(box.left), Pt(box.top)
    shape.width, shape.height = Pt(box.width), Pt(box.height)
    size = next((size for size in sizes if _fits(paragraphs, size, box)), sizes[-1])
    heading = box in (_TITLE, _COVER_TITLE)
    frame = shape.text_frame
    frame.word_wrap = True
    frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE  # só age quando alguém edita
    frame.vertical_anchor = MSO_VERTICAL_ANCHOR.BOTTOM if heading else MSO_VERTICAL_ANCHOR.TOP
    for index, text in enumerate(paragraphs):
        paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
        paragraph.alignment = PP_ALIGN.LEFT
        paragraph.space_before, paragraph.space_after = Pt(0), Pt(_SPACE_AFTER)
        run = paragraph.add_run()
        run.text = text
        run.font.size = Pt(size)
        run.font.bold = heading
        # Cor do tema: o subtítulo do modelo é cinza-claro, e assim o fundo escuro também funciona.
        run.font.color.theme_color = MSO_THEME_COLOR.TEXT_1
        run.font.language_id = MSO_LANGUAGE_ID.BRAZILIAN_PORTUGUESE


def _save(presentation: Any, title: str, now: datetime) -> bytes:
    import io

    moment = now.astimezone(UTC).replace(tzinfo=None) if now.tzinfo else now
    properties = presentation.core_properties
    properties.title = title[:255]
    properties.author = properties.last_modified_by = properties.comments = ""
    properties.created = properties.modified = moment.replace(microsecond=0)
    properties.language = "pt-BR"
    output = io.BytesIO()
    presentation.save(output)
    return output.getvalue()
