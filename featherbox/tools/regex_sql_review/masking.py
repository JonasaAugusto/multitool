"""Senhas em literais de SQL, que o detector geral do kit não reconhece (biblioteca padrão).

Acha pela posição: depois de PASSWORD ou IDENTIFIED BY, comparada ou atribuída a uma coluna de
nome sensível, no VALUES de um INSERT com a lista de colunas, ou dentro de um endereço de conexão.
Fica de fora, entre outros: INSERT sem a lista de colunas, coluna de nome neutro, senha em
comentário e literal entre cifrões ($$...$$). Por isso existe a prévia.
"""

from __future__ import annotations

import re

from featherbox_kit.outgoing import Span

_NAME = (
    r"(?:senha|password|passwd|passphrase|pwd|secret|segredo|token|api_?key|access_?key|"
    r"private_?key|chave_(?:api|acesso|privada|secreta))"
)
# O "+" possessivo impede o retrocesso: um literal nunca é relido.
_LITERAL = (
    r"(?:[NEUBX]&?)?(?:'(?P<single>(?:[^'\\]|\\.|'')*+)(?:'|\Z)"
    r'|"(?P<double>(?:[^"\\]|\\.|"")*+)(?:"|\Z))'
)
_CALL = r"(?:\w{1,40}\s{0,5}\(\s{0,5}){0,3}"  # crypt('...'), upper(md5('...'))
_ASSIGNED = re.compile(
    rf"(?<![A-Za-z0-9])\w{{0,40}}?{_NAME}\w{{0,40}}[\"`\]]?\s{{0,20}}"
    rf"(?:(?:=|<>|!=|:=|\bis\b|\bto\b|\b(?:not\s{{1,5}})?i?like\b|\b(?:not\s{{1,5}})?in\b|\bfor\b"
    rf"|\bas\b)[^\S\n]{{0,20}})?\(?\s{{0,20}}{_CALL}{_LITERAL}",
    re.IGNORECASE | re.DOTALL,
)
_IDENTIFIED = re.compile(
    rf"\bidentified\s{{1,20}}(?:with\s{{1,20}}\S{{1,60}}\s{{1,20}})?(?:by|as)\s{{1,20}}"
    rf"(?:password\s{{1,20}})?{_LITERAL}",
    re.IGNORECASE | re.DOTALL,
)
_URL = re.compile(r"://[^\s:/@'\"]{0,100}:(?P<single>[^\s'\"/]{1,200})@")
_INSERT = re.compile(
    r"\b(?:insert|replace)\s{1,20}into\s{1,20}[^\s(]{1,200}\s{0,20}\((?P<columns>[^()]{1,5000})\)"
    r"\s{0,20}values\s{0,20}",
    re.IGNORECASE,
)
_SENSITIVE = re.compile(_NAME, re.IGNORECASE)
_TOKEN = re.compile(rf"{_LITERAL}|[(),;]", re.IGNORECASE | re.DOTALL)


def sql_secret_spans(text: str) -> list[Span]:
    """Só o conteúdo do literal, sem as aspas. Os trechos podem se repetir."""
    spans = []
    for pattern in (_ASSIGNED, _IDENTIFIED, _URL):
        for match in pattern.finditer(text):
            _add(spans, match)
    for insert in _INSERT.finditer(text):
        columns = [bool(_SENSITIVE.search(name)) for name in insert["columns"].split(",")]
        if any(columns):
            _values(text, insert.end(), columns, spans)
    return spans


def _values(text: str, start: int, columns: list[bool], spans: list[Span]) -> None:
    depth = position = 0
    for token in _TOKEN.finditer(text, start):
        kind = token[0]
        if kind == "(":
            depth += 1
            position = 0 if depth == 1 else position
        elif kind == ")":
            depth -= 1
        elif kind == ",":
            position += depth == 1
        elif kind == ";":
            return
        elif depth and position < len(columns) and columns[position]:
            _add(spans, token)


def _add(spans: list[Span], match: re.Match[str]) -> None:
    for name in ("single", "double"):
        if name in match.re.groupindex and match[name]:
            spans.append(Span(*match.span(name), "SENHA"))
