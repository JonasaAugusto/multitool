"""Leitura de notas e limpeza de README, no próprio computador e sem Qt."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePath

from .logic import InputError

MAX_BYTES = 200 * 1024
EXTENSIONS = (".md", ".markdown", ".txt")
_MARKDOWN = (".md", ".markdown", "")
LONG_CODE = 15  # linhas: um bloco maior que isso é código, não descrição do projeto

_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})([^\n]*)")
_INLINE_CODE = re.compile(r"(?<!`)(`{1,2})(?!`)[^`\n]+\1(?!`)")
_TARGET = r"\([^()\n]*(?:\([^()\n]*\)[^()\n]*)*\)"
_IMAGE = re.compile(rf"!\[[^\[\]\n]*\](?:{_TARGET}|\[[^\[\]\n]*\])|<img\b[^<>]*>", re.IGNORECASE)
_EMPTY_LINK = re.compile(rf"\[[ \t]*\](?:{_TARGET}|\[[^\[\]\n]*\])")
_DEFINITION = re.compile(r"^ {0,3}\[[^\[\]\n]+\]:[ \t]*\S[^\n]*$", re.MULTILINE)
# Só nomes de HTML: "List<String>" e "<https://...>" continuam no texto.
_TAG = re.compile(
    r"</?(?:a|abbr|b|big|blockquote|br|center|code|dd|del|details|div|dl|dt|em|figcaption|figure|"
    r"font|footer|h[1-6]|header|hr|i|iframe|input|ins|kbd|li|main|nav|ol|p|picture|pre|q|s|samp|"
    r"section|small|source|span|strike|strong|sub|summary|sup|table|tbody|td|tfoot|th|thead|tr|tt|"
    r"u|ul|var|video)(?:\s[^<>]*)?/?>",
    re.IGNORECASE,
)
_BLOCKS = (
    (re.compile("<!--"), re.compile("-->")),
    (re.compile(r"<script\b", re.IGNORECASE), re.compile(r"</script\s*>", re.IGNORECASE)),
    (re.compile(r"<style\b", re.IGNORECASE), re.compile(r"</style\s*>", re.IGNORECASE)),
)
_BLANKS = re.compile(r"\n[ \t]*(?:\n[ \t]*){2,}")


@dataclass(frozen=True)
class Cleaned:
    text: str
    removed: tuple[str, ...]  # o que saiu, para mostrar ao usuário antes do envio


def read(name: str, data: bytes) -> str:
    """Texto de um .md ou .txt em UTF-8 ou cp1252, com quebras de linha simples."""
    suffix = PurePath(name).suffix.lower()
    if suffix and suffix not in EXTENSIONS:
        raise InputError("Use um arquivo de texto .md ou .txt.")
    if len(data) > MAX_BYTES:
        raise InputError(f"Arquivo grande demais (máximo de {MAX_BYTES // 1024} KB).")
    if b"\0" in data:
        raise InputError("O arquivo não é um texto em UTF-8 ou Windows-1252.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = data.decode("cp1252")
        except UnicodeDecodeError:
            raise InputError("O arquivo não é um texto em UTF-8 ou Windows-1252.") from None
    return text.replace("\r\n", "\n").replace("\r", "\n")


def open_notes(name: str, data: bytes) -> Cleaned:
    """``read`` e, só em Markdown, ``clean``: num .txt, "<b>" pode ser o próprio assunto."""
    text = read(name, data)
    return clean(text) if PurePath(name).suffix.lower() in _MARKDOWN else Cleaned(text, ())


def tidy(text: str) -> str:
    """README sem selos, imagens, HTML e blocos de código longos."""
    return clean(text).text


def clean(text: str) -> Cleaned:
    """``tidy`` com a lista do que foi retirado. Código curto e links ficam."""
    counts = {"image": 0, "html": 0, "definition": 0}
    long_blocks: list[int] = []
    pieces = []
    for piece, lines in _split_code(text):
        if lines > LONG_CODE:
            long_blocks.append(lines)
        else:
            pieces.append(piece if lines else _clean_prose(piece, counts))
    removed = []
    for key, one, many in (
        ("image", "imagem ou selo", "imagens ou selos"),
        ("html", "marca de HTML", "marcas de HTML"),
        ("definition", "endereço de referência", "endereços de referência"),
    ):
        if count := counts[key]:
            removed.append(f"{count} {one if count == 1 else many}")
    if long_blocks:
        name = "bloco" if len(long_blocks) == 1 else "blocos"
        removed.append(f"{len(long_blocks)} {name} de código ({sum(long_blocks)} linhas)")
    if not removed:
        return Cleaned(text, ())
    return Cleaned(_BLANKS.sub("\n\n", "".join(pieces)).strip() + "\n", tuple(removed))


def _split_code(text: str) -> list[tuple[str, int]]:
    """Trechos em ordem; em bloco de código, com quantas linhas tem dentro. Zero é texto."""
    pieces: list[tuple[str, int]] = []
    prose: list[str] = []
    block: list[str] = []
    fence = ""
    for line in text.splitlines(keepends=True):
        match = _FENCE.match(line)
        if fence:
            block.append(line)
            if match and match[1].startswith(fence) and not match[2].strip():
                pieces += [("".join(prose), 0), ("".join(block), max(1, len(block) - 2))]
                prose, block, fence = [], [], ""
        elif match:
            block, fence = [line], match[1]
        else:
            prose.append(line)
    # Bloco que nunca fecha: não dá para saber onde o código acaba, então nada dele é retirado.
    pieces.append(("".join(prose), 0))
    if block:
        pieces.append(("".join(block), 1))
    return pieces


def _clean_prose(text: str, counts: dict[str, int]) -> str:
    for start, end in _BLOCKS:
        text, count = _cut(text, start, end)
        counts["html"] += count
    result = []
    last = 0
    for code in _INLINE_CODE.finditer(text):
        result += (_clean_piece(text[last : code.start()], counts), code[0])
        last = code.end()
    result.append(_clean_piece(text[last:], counts))
    return "".join(result)


def _clean_piece(text: str, counts: dict[str, int]) -> str:
    for key, pattern in (("image", _IMAGE), ("html", _TAG), ("definition", _DEFINITION)):
        text, count = pattern.subn("", text)
        counts[key] += count
        if key != "definition":
            text = _EMPTY_LINK.sub("", text)
    return text


def _cut(text: str, start: re.Pattern[str], end: re.Pattern[str]) -> tuple[str, int]:
    """Tira de ``start`` até ``end`` em tempo linear; um trecho sem fim fica."""
    pieces = []
    last = count = 0
    while opening := start.search(text, last):
        closing = end.search(text, opening.end())
        if closing is None:
            break
        pieces.append(text[last : opening.start()])
        last = closing.end()
        count += 1
    return "".join((*pieces, text[last:])), count
