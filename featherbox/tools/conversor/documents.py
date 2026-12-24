"""Documentos: lê TXT, Markdown, DOCX e PDF para um modelo simples de blocos e escreve de volta.

A conversão preserva a estrutura (títulos, parágrafos, listas, tabelas, código, negrito, itálico
e links), não o desenho da página. Importe só no processo de conversão ou em testes.
"""

from __future__ import annotations

import os
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape

from featherbox.tools.conversor.formats import ConversionError

# Caracteres que o XML (e portanto o DOCX) não aceita.
_FORBIDDEN = [*range(0, 9), 11, 12, *range(14, 32), *range(0xD800, 0xE000), 0xFFFE, 0xFFFF]
_CONTROL = dict.fromkeys(_FORBIDDEN)  # tabela para str.translate
_SAFE_LINK = re.compile(r"^(https?://|mailto:)", re.IGNORECASE)
_LIST = ("bullet", "number")
# Do DOCX já descompactado, para um arquivo pequeno não esgotar a memória.
MAX_DOCX_BYTES = 1024 * 1024 * 1024
MAX_DOCX_TEXT = 200 * 1024 * 1024  # sem as imagens
MAX_COLUMNS = 1000  # o Word aceita 63


@dataclass
class Run:
    text: str
    bold: bool = False
    italic: bool = False
    code: bool = False
    link: str = ""


@dataclass
class Block:
    kind: str  # heading | paragraph | bullet | number | quote | code | table | rule
    runs: list[Run] = field(default_factory=list)
    level: int = 0  # nível do título (1-6) ou recuo da lista (0+)
    text: str = ""  # bloco de código
    rows: list[list[list[Run]]] = field(default_factory=list)  # tabela

    @property
    def plain(self) -> str:
        return "".join(r.text for r in self.runs)


def clean(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n").translate(_CONTROL)


def decode_text(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return clean(data.decode("utf-16", "replace"))
    if b"\x00" in data[:4096]:
        raise ConversionError("O arquivo não parece ser de texto.")
    try:
        return clean(data.decode("utf-8-sig"))
    except UnicodeDecodeError:
        return clean(data.decode("cp1252", "replace"))


# -- leitura -----------------------------------------------------------------
def read(source: Path) -> list[Block]:
    ext = source.suffix.lower()
    if ext == ".docx":
        blocks = read_docx(source)
    elif ext == ".pdf":
        blocks = read_pdf(source)
    elif ext in (".md", ".markdown"):
        blocks = read_markdown(decode_text(source.read_bytes()))
    else:
        blocks = read_plain(decode_text(source.read_bytes()))
    if not blocks:
        raise ConversionError("O documento não tem texto para converter.")
    return blocks


def read_plain(text: str) -> list[Block]:
    return [
        Block("paragraph", [Run(chunk.strip("\n"))])
        for chunk in re.split(r"\n[ \t]*\n", text)
        if chunk.strip()
    ]


def read_markdown(text: str) -> list[Block]:
    from markdown_it import MarkdownIt

    tokens = MarkdownIt("commonmark").enable("table").parse(text)
    blocks: list[Block] = []
    lists: list[str] = []
    quote = 0
    kind, level = "paragraph", 0
    table: list[list[list[Run]]] | None = None
    item_open = False
    for token in tokens:
        name = token.type
        if name == "heading_open":
            kind, level = "heading", int(token.tag[1])
        elif name in ("heading_close", "paragraph_close"):
            kind, level = "paragraph", 0
        elif name in ("bullet_list_open", "ordered_list_open"):
            lists.append("bullet" if name.startswith("bullet") else "number")
        elif name in ("bullet_list_close", "ordered_list_close"):
            lists.pop()
        elif name == "list_item_open":
            item_open = True
        elif name == "blockquote_open":
            quote += 1
        elif name == "blockquote_close":
            quote -= 1
        elif name in ("fence", "code_block"):
            blocks.append(Block("code", text=token.content.rstrip("\n")))
        elif name == "hr":
            blocks.append(Block("rule"))
        elif name == "html_block":
            blocks.append(Block("code", text=token.content.rstrip("\n")))
        elif name == "table_open":
            table = []
        elif name == "tr_open":
            table.append([])
        elif name == "table_close":
            blocks.append(Block("table", rows=table))
            table = None
        elif name == "inline":
            runs = _inline_runs(token.children or [])
            if table is not None:
                table[-1].append(runs)
            elif kind == "heading":
                blocks.append(Block("heading", runs, level))
            elif lists and item_open:
                blocks.append(Block(lists[-1], runs, len(lists) - 1))
                item_open = False
            elif quote:
                blocks.append(Block("quote", runs))
            else:
                blocks.append(Block("paragraph", runs, len(lists)))
    return blocks


def _inline_runs(children) -> list[Run]:
    runs: list[Run] = []
    bold = italic = 0
    link = ""
    for child in children:
        name = child.type
        if name == "strong_open":
            bold += 1
        elif name == "strong_close":
            bold -= 1
        elif name == "em_open":
            italic += 1
        elif name == "em_close":
            italic -= 1
        elif name == "link_open":
            link = str(child.attrGet("href") or "")
        elif name == "link_close":
            link = ""
        elif name in ("softbreak", "hardbreak"):
            runs.append(Run(" " if name == "softbreak" else "\n", bold > 0, italic > 0))
        elif name == "image":
            # Imagens não são baixadas nem embutidas: fica o texto alternativo.
            if child.content:
                runs.append(Run(f"[imagem: {child.content}]", italic=True))
        elif child.content:
            runs.append(Run(child.content, bold > 0, italic > 0, name == "code_inline", link))
    return runs


def _check_docx(source: Path) -> None:
    """O leitor abre o pacote inteiro na memória, e cada texto ocupa várias vezes o seu tamanho."""
    with zipfile.ZipFile(source) as package:
        sizes = [(item.filename.lower(), item.file_size) for item in package.infolist()]
    texts = sum(size for name, size in sizes if not name.startswith("word/media/"))
    if texts > MAX_DOCX_TEXT or sum(size for _, size in sizes) > MAX_DOCX_BYTES:
        raise ConversionError("O DOCX é grande demais depois de descompactado.")


def _check_table(table) -> None:
    """O leitor repete a célula mesclada uma vez para cada coluna que ela diz ocupar."""
    for row in table._tbl.tr_lst:
        if sum(cell.grid_span for cell in row.tc_lst) > MAX_COLUMNS:
            raise ConversionError(f"O DOCX tem uma tabela com mais de {MAX_COLUMNS} colunas.")


def read_docx(source: Path) -> list[Block]:
    import docx
    from docx.table import Table

    try:
        _check_docx(source)
        document = docx.Document(str(source))
        blocks: list[Block] = []
        for element in document.iter_inner_content():
            if isinstance(element, Table):
                _check_table(element)
                rows = [[_cell_runs(cell) for cell in row.cells] for row in element.rows]
                if rows:
                    blocks.append(Block("table", rows=rows))
                continue
            block = _docx_paragraph(element, document)
            if block:
                blocks.append(block)
        return blocks
    except ConversionError:
        raise
    except Exception as error:
        raise ConversionError("O DOCX está corrompido ou protegido por senha.") from error


def _paragraph_runs(paragraph) -> list[Run]:
    from docx.text.hyperlink import Hyperlink

    runs: list[Run] = []
    for item in paragraph.iter_inner_content():
        if isinstance(item, Hyperlink):
            runs.append(Run(clean(item.text), link=item.url or ""))
        elif item.text:
            mono = (item.font.name or "").lower() in ("consolas", "courier new")
            runs.append(Run(clean(item.text), bool(item.bold), bool(item.italic), mono))
    return runs


def _cell_runs(cell) -> list[Run]:
    runs: list[Run] = []
    for paragraph in cell.paragraphs:
        found = _paragraph_runs(paragraph)
        if found and runs:
            runs.append(Run("\n"))
        runs.extend(found)
    return runs


def _docx_paragraph(paragraph, document) -> Block | None:
    runs = _paragraph_runs(paragraph)
    if not "".join(r.text for r in runs).strip():
        return None
    style = (paragraph.style.style_id if paragraph.style is not None else "") or ""
    if style == "Title":
        return Block("heading", runs, 1)
    heading = re.fullmatch(r"(?:Heading|Ttulo|Titulo)(\d)", style)
    if heading:
        return Block("heading", runs, min(6, max(1, int(heading.group(1)))))
    numbering = paragraph._p.pPr.numPr if paragraph._p.pPr is not None else None
    depth = 0
    if numbering is not None and numbering.ilvl is not None:
        depth = numbering.ilvl.val
    trailing = re.search(r"(\d)$", style)
    if style.startswith("ListBullet"):
        return Block("bullet", runs, int(trailing.group(1)) - 1 if trailing else depth)
    if style.startswith("ListNumber"):
        return Block("number", runs, int(trailing.group(1)) - 1 if trailing else depth)
    if numbering is not None and numbering.numId is not None and numbering.numId.val:
        return Block(_numbering_kind(document, numbering.numId.val, depth), runs, depth)
    if "Quote" in style:
        return Block("quote", runs)
    return Block("paragraph", runs)


def _numbering_kind(document, number_id: int, depth: int) -> str:
    try:
        root = document.part.numbering_part.element
        abstract = root.xpath(f'./w:num[@w:numId="{int(number_id)}"]/w:abstractNumId/@w:val')[0]
        formats = root.xpath(
            f'./w:abstractNum[@w:abstractNumId="{int(abstract)}"]'
            f'/w:lvl[@w:ilvl="{int(depth)}"]/w:numFmt/@w:val'
        )
        return "bullet" if not formats or formats[0] == "bullet" else "number"
    except (KeyError, IndexError, NotImplementedError, ValueError, AttributeError):
        return "bullet"


def read_pdf(source: Path) -> list[Block]:
    """Extrai o texto. PDFs digitalizados (só imagem) não têm texto."""
    import pypdfium2 as pdfium

    try:
        document = pdfium.PdfDocument(source)
    except pdfium.PdfiumError as error:
        raise ConversionError("O PDF está corrompido ou protegido por senha.") from error
    blocks: list[Block] = []
    try:
        for index in range(len(document)):
            textpage = document[index].get_textpage()
            # O PDFium marca a hifenização de fim de linha com U+FFFE.
            text = clean(textpage.get_text_bounded().replace(chr(0xFFFE), "-"))
            if index and blocks and blocks[-1].kind != "rule":
                blocks.append(Block("rule"))
            blocks.extend(read_plain(text))
    finally:
        document.close()
    while blocks and blocks[-1].kind == "rule":
        blocks.pop()
    if not blocks:
        raise ConversionError(
            "O PDF não tem texto selecionável (provavelmente é digitalizado). "
            "Converta para PNG e use um OCR."
        )
    return blocks


# -- escrita -----------------------------------------------------------------
def write(blocks: list[Block], destination: Path, target: str, source_ext: str = "") -> None:
    if target == "txt":
        destination.write_text(to_text(blocks), "utf-8", newline="\r\n")
    elif target == "md":
        # Texto puro já é Markdown válido: não enche o arquivo de barras de escape.
        destination.write_text(to_markdown(blocks, literal=source_ext != "txt"), "utf-8")
    elif target == "docx":
        write_docx(blocks, destination)
    elif target == "pdf":
        write_pdf(blocks, destination)
    else:
        raise ConversionError(f"Formato de documento não suportado: {target}")


def _numbered(blocks: list[Block]):
    """(bloco, número do item) acompanhando listas numeradas por nível."""
    counters: dict[int, int] = {}
    for block in blocks:
        if block.kind not in _LIST:
            if not (block.kind == "paragraph" and block.level):
                counters.clear()
            yield block, 0
            continue
        for level in [k for k in counters if k > block.level]:
            del counters[level]
        if block.kind == "number":
            counters[block.level] = counters.get(block.level, 0) + 1
        yield block, counters.get(block.level, 0)


def _join(chunks: list[tuple[str, str]]) -> str:
    """Junta blocos com linha em branco, exceto entre itens da mesma lista."""
    out: list[str] = []
    previous = ""
    for kind, chunk in chunks:
        if out:
            out.append("\n" if kind in _LIST and previous in _LIST else "\n\n")
        out.append(chunk)
        previous = kind
    return "".join(out) + "\n"


def to_text(blocks: list[Block]) -> str:
    chunks = []
    for block, number in _numbered(blocks):
        indent = "  " * block.level
        if block.kind == "bullet":
            text = f"{indent}- {block.plain}"
        elif block.kind == "number":
            text = f"{indent}{number}. {block.plain}"
        elif block.kind == "code":
            text = block.text
        elif block.kind == "table":
            text = "\n".join(
                "\t".join("".join(r.text for r in cell).replace("\n", " ") for cell in row)
                for row in block.rows
            )
        elif block.kind == "rule":
            text = "----------"
        else:
            text = block.plain
        chunks.append((block.kind, text))
    return _join(chunks)


def _escape_markdown(text: str) -> str:
    return re.sub(r"([\\`*_\[\]<])", r"\\\1", text)


def _markdown_runs(runs: list[Run], literal: bool) -> str:
    out = []
    for run in runs:
        if run.code:
            fence = "``" if "`" in run.text else "`"
            out.append(f"{fence}{run.text}{fence}")
            continue
        text = _escape_markdown(run.text) if literal else run.text
        core = text.strip()
        if core and (run.bold or run.italic):
            mark = "**" * run.bold + "*" * run.italic
            head = text[: len(text) - len(text.lstrip())]
            tail = text[len(text.rstrip()) :]
            text = f"{head}{mark}{core}{mark}{tail}"
        if run.link and core:
            target = run.link.replace(" ", "%20").replace(")", "%29")
            text = f"[{text}]({target})"
        out.append(text)
    return "".join(out).replace("\n", "  \n")


def to_markdown(blocks: list[Block], literal: bool = True) -> str:
    chunks = []
    for block, number in _numbered(blocks):
        body = _markdown_runs(block.runs, literal)
        if literal and block.kind in ("paragraph", "quote"):
            # Evita que um parágrafo comum vire título, citação ou lista.
            body = re.sub(r"(?m)^(\s*)([#>+-])(?=\s)", r"\1\\\2", body)
            body = re.sub(r"(?m)^(\s*\d+)([.)])(?=\s)", r"\1\\\2", body)
        indent = "   " * block.level
        if block.kind == "heading":
            text = f"{'#' * block.level} {body}"
        elif block.kind == "bullet":
            text = f"{indent}- {body}"
        elif block.kind == "number":
            text = f"{indent}{number}. {body}"
        elif block.kind == "quote":
            text = "\n".join(f"> {line}" for line in body.split("\n"))
        elif block.kind == "code":
            fence = "~~~" if "```" in block.text else "```"
            text = f"{fence}\n{block.text}\n{fence}"
        elif block.kind == "rule":
            text = "---"
        elif block.kind == "table":
            width = max(len(row) for row in block.rows)
            lines = []
            for index, row in enumerate(block.rows):
                cells = [
                    _markdown_runs(cell, literal).replace("  \n", " ").replace("|", "\\|")
                    for cell in row
                ]
                cells += [""] * (width - len(cells))
                lines.append("| " + " | ".join(cells) + " |")
                if index == 0:
                    lines.append("|" + " --- |" * width)
            text = "\n".join(lines)
        else:
            text = body
        chunks.append((block.kind, text))
    return _join(chunks)


def write_docx(blocks: list[Block], destination: Path) -> None:
    import docx
    from docx.shared import Pt

    document = docx.Document()

    def fill(paragraph, runs: list[Run], bold: bool = False) -> None:
        for run in runs:
            added = paragraph.add_run(run.text)
            added.bold = run.bold or bold or None
            added.italic = run.italic or None
            if run.code:
                added.font.name = "Consolas"
            if run.link and run.link != run.text:
                paragraph.add_run(f" ({run.link})")

    def styled(base: str, level: int):
        return base if level == 0 else f"{base} {min(level, 2) + 1}"

    for block in blocks:
        if block.kind == "heading":
            fill(document.add_heading(level=block.level), block.runs)
        elif block.kind in _LIST:
            base = "List Bullet" if block.kind == "bullet" else "List Number"
            fill(document.add_paragraph(style=styled(base, block.level)), block.runs)
        elif block.kind == "quote":
            fill(document.add_paragraph(style="Quote"), block.runs)
        elif block.kind == "code":
            run = document.add_paragraph().add_run(block.text)
            run.font.name = "Consolas"
            run.font.size = Pt(9.5)
        elif block.kind == "rule":
            document.add_paragraph("* * *").alignment = 1
        elif block.kind == "table":
            width = max(len(row) for row in block.rows)
            table = document.add_table(rows=len(block.rows), cols=width, style="Table Grid")
            for index, (row, cells) in enumerate(zip(table.rows, block.rows, strict=True)):
                for cell, runs in zip(row.cells, cells, strict=False):
                    fill(cell.paragraphs[0], runs, bold=index == 0)
        else:
            fill(document.add_paragraph(), block.runs)
    document.core_properties.author = ""
    document.save(str(destination))


def _fonts() -> tuple[str, str]:
    """Arial e Consolas do Windows (cobrem mais caracteres); senão as fontes padrão do PDF."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFError, TTFont

    folder = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    body, mono = "Helvetica", "Courier"
    try:
        for name, file in (
            ("FbArial", "arial.ttf"),
            ("FbArial-Bold", "arialbd.ttf"),
            ("FbArial-Italic", "ariali.ttf"),
            ("FbArial-BoldItalic", "arialbi.ttf"),
        ):
            pdfmetrics.registerFont(TTFont(name, str(folder / file)))
        pdfmetrics.registerFontFamily(
            "FbArial",
            normal="FbArial",
            bold="FbArial-Bold",
            italic="FbArial-Italic",
            boldItalic="FbArial-BoldItalic",
        )
        body = "FbArial"
        pdfmetrics.registerFont(TTFont("FbMono", str(folder / "consola.ttf")))
        mono = "FbMono"
    except (OSError, TTFError):
        pass
    return body, mono


def _markup(runs: list[Run], mono: str) -> str:
    """Todo texto é escapado: o documento de origem não injeta marcação no gerador de PDF."""
    out = []
    for run in runs:
        text = escape(run.text.expandtabs(4)).replace("\n", "<br/>")
        if run.code:
            text = f'<font face="{mono}">{text}</font>'
        if run.italic:
            text = f"<i>{text}</i>"
        if run.bold:
            text = f"<b>{text}</b>"
        if run.link and _SAFE_LINK.match(run.link):
            href = escape(run.link, {'"': "&quot;"})
            text = f'<a href="{href}" color="#1a5fb4">{text}</a>'
        out.append(text)
    return "".join(out)


def write_pdf(blocks: list[Block], destination: Path) -> None:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        HRFlowable,
        Paragraph,
        Preformatted,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
    )
    from reportlab.platypus.doctemplate import LayoutError

    body, mono = _fonts()
    normal = ParagraphStyle("n", fontName=body, fontSize=10.5, leading=15, spaceAfter=7)
    code = ParagraphStyle(
        "c",
        fontName=mono,
        fontSize=9,
        leading=12,
        spaceAfter=8,
        backColor=colors.HexColor("#f3f3f3"),
        borderPadding=4,
        leftIndent=4,
        rightIndent=4,
    )
    sizes = (19, 15.5, 13, 11.5, 11, 10.5)
    margin = 20 * mm
    width = A4[0] - 2 * margin
    story = []
    for block, number in _numbered(blocks):
        if block.kind == "heading":
            size = sizes[block.level - 1]
            style = ParagraphStyle(
                f"h{block.level}",
                parent=normal,
                fontSize=size,
                leading=size * 1.3,
                spaceBefore=8,
                keepWithNext=1,
            )
            story.append(Paragraph(f"<b>{_markup(block.runs, mono)}</b>", style))
        elif block.kind in _LIST:
            indent = 16 * (block.level + 1)
            style = ParagraphStyle(
                "l",
                parent=normal,
                leftIndent=indent,
                bulletIndent=indent - 12,
                spaceAfter=3,
                bulletFontName=body,
            )
            bullet = "•" if block.kind == "bullet" else f"{number}."
            story.append(Paragraph(_markup(block.runs, mono), style, bulletText=bullet))
        elif block.kind == "quote":
            style = ParagraphStyle(
                "q", parent=normal, leftIndent=18, textColor=colors.HexColor("#555555")
            )
            story.append(Paragraph(_markup(block.runs, mono), style))
        elif block.kind == "code":
            columns = int((width - 8) / (code.fontSize * 0.6))
            story.append(
                Preformatted(block.text.expandtabs(4), code, maxLineLength=columns, newLineChars="")
            )
        elif block.kind == "rule":
            story.append(HRFlowable(width="100%", color=colors.grey, spaceBefore=4, spaceAfter=10))
        elif block.kind == "table":
            columns = max(len(row) for row in block.rows)
            cell_style = ParagraphStyle("t", parent=normal, fontSize=9, leading=12, spaceAfter=0)
            data = [
                [Paragraph(_markup(cell, mono), cell_style) for cell in row]
                + [""] * (columns - len(row))
                for row in block.rows
            ]
            table = Table(data, colWidths=[width / columns] * columns, repeatRows=1)
            table.setStyle(
                TableStyle(
                    [
                        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#999999")),
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eeeeee")),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ]
                )
            )
            story.extend([table, Spacer(1, 9)])
        else:
            style = ParagraphStyle("p", parent=normal, leftIndent=16 * block.level)
            story.append(Paragraph(_markup(block.runs, mono), style))
    document = SimpleDocTemplate(
        str(destination),
        pagesize=A4,
        leftMargin=margin,
        rightMargin=margin,
        topMargin=margin,
        bottomMargin=margin,
        title="",
        author="",
    )
    try:
        document.build(story)
    except LayoutError as error:
        raise ConversionError(
            "Um bloco do documento (provavelmente uma célula de tabela) não cabe numa página."
        ) from error
