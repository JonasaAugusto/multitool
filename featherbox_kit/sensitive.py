"""Aviso de possíveis segredos colados em um texto (só biblioteca padrão)."""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_left, bisect_right
from dataclasses import dataclass

# Tipo, texto que substitui o valor e padrão. O grupo "value", se existir, delimita o segredo.
# Repetições têm limite ou começo único para o tempo não explodir com texto hostil.
_KNOWN = [
    (
        "chave privada",
        "-----BEGIN ***",
        r"-----BEGIN (?:[A-Z0-9]{1,20} ){0,3}PRIVATE KEY(?: BLOCK)?-----",
    ),
    (
        "token JWT",
        "eyJ***",
        r"(?<![\w-])eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]*",
    ),
    ("chave de API", "sk-***", r"(?<![\w-])sk-(?=[a-z_-]*[A-Z0-9])[A-Za-z0-9_-]{16,}"),
    ("chave da AWS", "AKIA***", r"(?<![A-Za-z0-9])(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Za-z0-9])"),
    (
        "token do GitHub",
        "gh***",
        r"(?<![A-Za-z0-9])(?:gh[opsur]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})",
    ),
    (
        "senha em URL",
        "://***:***@",
        r"://[^\s/?#:@\"'<>]{0,200}:(?P<value>[^\s/?#@\"'<>]{1,200})@",
    ),
    (
        "token de acesso",
        "Bearer ***",
        r"(?i)(?<![a-z0-9])bearer[ \t]{1,5}(?P<value>(?=[a-z._~+/=-]*[0-9])[\w.~+/=-]{16,})",
    ),
]
_PATTERNS = [(kind, masked, re.compile(pattern)) for kind, masked, pattern in _KNOWN]

# Só para as posições de ``secret_spans``: o aviso de ``find_sensitive`` continua o mesmo.
_OTHERS = [
    (kind, re.compile(pattern))
    for kind, pattern in (
        ("chave de API", r"(?<![A-Za-z0-9])AIza[\w-]{30,}"),
        ("chave de API", r"(?<![A-Za-z0-9])[srp]k_(?:live|test)_[A-Za-z0-9]{10,}"),
        ("token de acesso", r"(?<![A-Za-z0-9])xox[a-z]-[A-Za-z0-9-]{10,}"),
        ("token de acesso", r"(?<![A-Za-z0-9])(?:glpat-|npm_|hf_|ya29\.)[\w-]{20,}"),
        ("token de acesso", r"(?<!\d)\d{8,10}:AA[\w-]{30,}"),  # robô do Telegram
        ("token de acesso", r"(?i)(?<![a-z0-9])basic[ \t]{1,5}(?P<value>[a-z0-9+/]{12,}={0,2})"),
        (  # aspa escapada logo no começo do valor, que o padrão geral não alcança
            "senha ou token",
            r"(?i)(?:senha|password|passwd|pwd|secret|segredo|token|(?:api|access|private)[_-]?key)"
            r"[\"']?[ \t]{0,20}"
            r"(?::=|=>|=|:)[ \t]{0,20}\"(?P<value>(?:\\.|[^\"\\\r\n]){4,}+)\"",
        ),
    )
]
_KEY_END = re.compile(r"-----END (?:[A-Z0-9]{1,20} ){0,3}PRIVATE KEY(?: BLOCK)?-----")
# O que ainda é chave quando falta o END: linhas de base64, cabeçalhos e o pedaço cortado no fim.
_KEY_BODY = re.compile(
    r"(?:\s++|\\[rn]|(?:Proc-Type|DEK-Info|Version|Comment):[^\r\n]*+|[A-Za-z0-9+/]{16,}+={0,2}"
    r"|[A-Za-z0-9+/]*+={1,2}[A-Za-z0-9+/]{0,4}|(?<=\n)[A-Za-z0-9+/]++\Z|(?<=\\n)[A-Za-z0-9+/]++\Z)*+"
)
_KEY_LINE = re.compile(r"[ \t]*[A-Za-z0-9+/]{4,}={0,2}[ \t]*")
_BARE_REST = re.compile(r"[^\s\"'`,;&]*")

_ASSIGNMENT = re.compile(
    r"""(?ix)
    (?P<name> senha | password | passwd | pwd | secret | segredo | token
            | (?: api | access | private | secret ) [_-]? key )
    \\?["']? [ \t]{0,20} (?P<sign> := | => | = | : ) [ \t]{0,20}
    (?: \\?(?P<quote>["']) (?P<quoted> (?: (?!(?P=quote)) [^\r\n] ){4,200} )
      | (?P<bare> [^\s"'`,;&]{4,200} ) )
    """
)
_PLACEHOLDER = re.compile(r"[*•.xX]+|\$[A-Z_]+|[$%#]?\{.*|<.*|%\w+%|null|none|true|false", re.I)
_CODE = re.compile(r"[A-Za-z_]\w*(?:\.\w+)*[(\[].*|[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+")


@dataclass(frozen=True)
class Finding:
    """Onde está o possível segredo, a partir de 1. ``masked`` nunca traz o valor."""

    kind: str
    line: int
    column: int
    masked: str


def find_sensitive(text: str) -> list[Finding]:
    """Aponta chaves, tokens e senhas de formato conhecido, na ordem do texto.

    É só um aviso: uma lista vazia não garante que o texto não tenha segredos, e pode haver
    alarme falso. O valor encontrado não é devolvido nem registrado.
    """
    line_starts = [0, *(match.end() for match in re.finditer("\n", text))]
    findings = []
    last_end = 0
    for start, _, end, kind, masked in sorted(_search(text)):
        if start < last_end:
            continue  # o mesmo trecho já foi apontado
        last_end = end
        line = bisect_right(line_starts, start)
        findings.append(Finding(kind, line, start - line_starts[line - 1] + 1, masked))
    return findings


def secret_spans(text: str) -> list[tuple[int, int, str]]:
    """Início, fim e tipo de cada possível segredo, em ordem e sem cruzamento, para mascarar.

    Vai além do aviso de ``find_sensitive``: cobre a chave privada inteira (até sem o começo ou o
    fim), a senha longa até o fim, outros formatos de token, caracteres invisíveis no meio e as
    outras aparições do mesmo valor. Não acha: senha solta, com menos de 4 caracteres ou dita numa
    frase ("a senha é tal"); sem aspas, a só de letras depois de "senha:", a que parece código
    ("minha.senha") e o que vem depois de vírgula, ponto e vírgula ou "&"; token de formato
    desconhecido.
    """
    spans = _secrets(text)
    clean, positions = without_invisible(text)
    if len(clean) < len(text):
        spans += [(positions[a], positions[b - 1] + 1, kind) for a, b, kind in _secrets(clean)]
    kinds: dict[str, str] = {}
    for start, end, kind in spans:
        kinds.setdefault(text[start:end], kind)
    return merge_spans(spans + _again(text, kinds))


def merge_spans(spans: list[tuple[int, int, str]]) -> list[tuple[int, int, str]]:
    """Une os trechos que se cruzam, para nada ficar de fora; vale o tipo do primeiro na lista."""
    merged: list[tuple[int, int, int, str]] = []
    ranked = ((start, end, rank, kind) for rank, (start, end, kind) in enumerate(spans))
    for start, end, rank, kind in sorted(ranked):
        if merged and start < merged[-1][1]:
            first, last, *best = merged[-1]
            merged[-1] = (first, max(last, end), *min((rank, kind), tuple(best)))
        else:
            merged.append((start, end, rank, kind))
    return [(start, end, kind) for start, end, _, kind in merged]


def without_invisible(text: str) -> tuple[str, list[int]]:
    """Texto sem caracteres invisíveis e a posição original de cada um dos que ficaram."""
    if text.isascii():
        return text, []
    positions = [i for i, char in enumerate(text) if not _invisible(char)]
    return "".join([text[i] for i in positions]), positions


def _invisible(char: str) -> bool:
    return (
        char in "\u034f\u115f\u1160\u3164\uffa0"
        or "\ufe00" <= char <= "\ufe0f"
        or unicodedata.category(char) == "Cf"
    )


def _search(text: str) -> list[tuple[int, int, int, str, str]]:
    """(início, prioridade, fim, tipo, máscara) de cada suspeita; os trechos podem se cruzar."""
    found = []
    for priority, (kind, masked, pattern) in enumerate(_PATTERNS):
        for match in pattern.finditer(text):
            group = "value" if "value" in pattern.groupindex else 0
            if not _PLACEHOLDER.fullmatch(match[group]):
                found.append((match.start(group), priority, match.end(group), kind, masked))
    for match in _ASSIGNMENT.finditer(text):
        group = "quoted" if match["quoted"] else "bare"
        value, name = match[group], match["name"]
        if _looks_secret(value, name, match["sign"], quoted=group == "quoted"):
            masked = "***" if value.lower() in name.lower() else f"{name}=***"
            found.append(
                (match.start(group), len(_PATTERNS), match.end(group), "senha ou token", masked)
            )
    return found


def _secrets(text: str) -> list[tuple[int, int, str]]:
    spans = _private_keys(text)
    for start, priority, end, kind, _ in sorted(_search(text), key=lambda item: item[1]):
        if priority == len(_PATTERNS):
            end = _value_end(text, start, end)
        if priority:  # a zero é a primeira linha da chave privada
            spans.append((start, end, kind))
    for kind, pattern in _OTHERS:
        group = "value" if "value" in pattern.groupindex else 0
        for match in pattern.finditer(text):
            if not _PLACEHOLDER.fullmatch(match[group]):
                spans.append((*match.span(group), kind))
    return spans


def _private_keys(text: str) -> list[tuple[int, int, str]]:
    kind, _, begin = _PATTERNS[0]
    begins = [match.span() for match in begin.finditer(text)]
    ends = [match.span() for match in _KEY_END.finditer(text)]
    spans = []
    for number, (start, body) in enumerate(begins):
        limit = begins[number + 1][0] if number + 1 < len(begins) else len(text)
        index = bisect_left(ends, (body, 0))
        if index < len(ends) and ends[index][0] < limit:
            stop = ends[index][1]
        else:
            stop = _KEY_BODY.match(text, body, limit).end()
            stop -= len(text[body:stop]) - len(text[body:stop].rstrip())
        spans.append((start, stop, kind))
    covered = {end for _, end, _ in spans}
    for start, end in ends:
        if end not in covered:  # o começo da chave ficou de fora do texto colado
            spans.append((_tail_start(text, start), end, kind))
    return spans


def _tail_start(text: str, start: int) -> int:
    """Recua pelas linhas de base64 que vêm logo antes do END."""
    while start:
        previous = text.rfind("\n", 0, start - 1) + 1
        if not _KEY_LINE.fullmatch(text[previous:start].rstrip("\r\n")):
            break
        start = previous
    return start


def _value_end(text: str, start: int, end: int) -> int:
    """Fim real do valor: a busca para em 200 caracteres e na primeira aspa, mesmo a escapada."""
    quote = text[start - 1]
    if quote not in "\"'":
        return _BARE_REST.match(text, end).end()
    if text[start - 2 : start - 1] == "\\":  # JSON dentro de texto: a aspa de fora é escapada
        rest = re.compile(rf"[^\r\n{quote}]*")
    else:
        rest = re.compile(rf"(?:\\.|[^\\\r\n{quote}])*+")
        end = start
    return max(end, rest.match(text, end).end())


def _again(text: str, kinds: dict[str, str]) -> list[tuple[int, int, str]]:
    """Outras aparições dos valores achados: "senha: abc123 ... entre com abc123"."""
    spans = []
    for value, kind in kinds.items():
        at = text.find(value)
        while at >= 0:
            end = at + len(value)
            if not (text[at - 1 : at] + value[0]).isalnum() or at == 0:
                if end == len(text) or not (value[-1] + text[end]).isalnum():
                    spans.append((at, end, kind))
            at = text.find(value, end)
    return spans


def _looks_secret(value: str, name: str, sign: str, *, quoted: bool) -> bool:
    if _PLACEHOLDER.fullmatch(value):
        return False
    if quoted:
        return True
    if sign == ":" and not any(char.isdigit() for char in value):
        return False  # "senha: obrigatória" é uma frase
    return value.lower() != name.lower() and not _CODE.fullmatch(value)
