"""Aviso de possíveis segredos colados em um texto (só biblioteca padrão)."""

from __future__ import annotations

import re
from bisect import bisect_right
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
    found = []  # (início, prioridade, fim, tipo, máscara)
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

    line_starts = [0, *(match.end() for match in re.finditer("\n", text))]
    findings = []
    last_end = 0
    for start, _, end, kind, masked in sorted(found):
        if start < last_end:
            continue  # o mesmo trecho já foi apontado
        last_end = end
        line = bisect_right(line_starts, start)
        findings.append(Finding(kind, line, start - line_starts[line - 1] + 1, masked))
    return findings


def _looks_secret(value: str, name: str, sign: str, *, quoted: bool) -> bool:
    if _PLACEHOLDER.fullmatch(value):
        return False
    if quoted:
        return True
    if sign == ":" and not any(char.isdigit() for char in value):
        return False  # "senha: obrigatória" é uma frase
    return value.lower() != name.lower() and not _CODE.fullmatch(value)
