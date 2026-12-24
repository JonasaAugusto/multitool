"""Confere a versão sugerida pela IA antes de ela ser oferecida, sem Qt.

A regex é testada em outro processo, com os exemplos do usuário. O SQL nunca é executado: só o texto
é olhado, e isso só acrescenta avisos.
"""

from __future__ import annotations

import re
import threading
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass

from . import tester
from .logic import Review
from .tester import Examples, RegexCancelled, RegexError, RegexTimeout

_NO_EXAMPLES = Examples()
PASSED, UNCHECKED, FAILED = "aprovada", "não conferida", "reprovada"


@dataclass(frozen=True)
class Verdict:
    """``PASSED`` só existe para regex que passou em todos os exemplos do usuário."""

    state: str
    title: str
    lines: tuple[str, ...] = ()

    @property
    def usable(self) -> bool:
        """Se a sugestão pode ser oferecida para copiar."""
        return self.state != FAILED


def engine_note(dialect: str) -> str:
    """O aviso sobre o motor; vazio se o dialeto é o do Python."""
    name = dialect.strip()
    if "python" in name.casefold():
        return ""
    if not name:
        return "Testado com o motor do Python (re). Em outro motor, o resultado pode mudar."
    return f"Testado com o motor do Python (re), não com o de {name}: lá o resultado pode mudar."


def verify(
    review: Review,
    original: str,
    examples: Examples = _NO_EXAMPLES,
    sample: str = "",
    flags: Iterable[str] = (),
    dialect: str = "",
    *,
    cancel: threading.Event | None = None,
) -> Verdict:
    """Bloqueia: chame fora da thread da interface. Só ``RegexCancelled`` sai daqui."""
    new = review.suggestion
    if not new:
        return Verdict(UNCHECKED, "A IA não sugeriu outra versão.")
    if review.broken:
        return Verdict(
            FAILED, "Sugestão recusada: a IA alterou o marcador de um dado que estava oculto."
        )
    notes = _hidden(new)
    if review.kind == "sql":
        lines = (*sql_alerts(new), *notes)
        return Verdict(UNCHECKED, "SQL não é executado aqui: a sugestão não foi testada.", lines)
    if review.kind != "regex":
        lines = (*sql_alerts(new), *notes)
        return Verdict(
            UNCHECKED, "A IA não disse se é regex ou SQL: a sugestão não foi testada.", lines
        )
    note = engine_note(dialect)
    if note:
        notes += (note,)
    return _verify_regex(new, original, examples, sample, tuple(flags), notes, cancel)


def _verify_regex(
    new: str,
    original: str,
    examples: Examples,
    sample: str,
    flags: tuple[str, ...],
    notes: tuple[str, ...],
    cancel: threading.Event | None,
) -> Verdict:
    try:
        checked = tester.check(new, examples, sample, flags, cancel=cancel)
    except RegexCancelled:
        raise
    except RegexTimeout as error:
        texts = (*examples.texts, sample)
        where = (
            () if error.index is None else (f"Travou em: “{tester.shorten(texts[error.index])}”",)
        )
        return Verdict(FAILED, f"Sugestão recusada. {error}", where + notes)
    except RegexError as error:
        return Verdict(FAILED, f"Sugestão recusada. {error}", notes)

    lines: tuple[str, ...] = ()
    if new == original:
        lines += ("A sugestão é igual à original.",)
    elif sample:
        try:
            old = tester.try_regex(original, sample, flags, cancel=cancel)
            lines += tuple(tester.difference(old, checked.sample).split("\n"))
        except RegexCancelled:
            raise
        except RegexTimeout:
            lines += ("A original trava no texto de teste; a sugestão terminou.",)
        except RegexError:
            lines += ("A original não pôde ser testada: não há com o que comparar.",)

    total = len(examples.texts)
    if checked.failures:
        count = len(checked.failures)
        title = f"Sugestão recusada: falhou em {count} de {total} exemplo(s)."
        return Verdict(FAILED, title, (*map(str, checked.failures), *lines, *notes))
    if examples.accept:
        if not examples.reject:
            lines += ("Sem exemplo que não deve casar, não dá para saber se ela aceita demais.",)
        return Verdict(PASSED, f"A sugestão passou nos {total} exemplo(s).", lines + notes)
    if examples.reject:
        title = "Não conferida: falta um exemplo que deve casar."
    elif sample:
        title = "Não conferida: veja a diferença no texto de teste e informe exemplos."
    else:
        title = "A sugestão é uma regex válida, mas não foi conferida: não há exemplos."
    return Verdict(UNCHECKED, title, lines + notes)


def _hidden(text: str) -> tuple[str, ...]:
    count = sum(unicodedata.category(char) == "Cf" for char in text)
    return (f"A sugestão tem {count} caractere(s) invisível(is).",) if count else ()


# -- SQL, só pelo texto ----------------------------------------------------------
_NOT_CODE = re.compile(
    r"--[^\n]*|/\*.*?(?:\*/|\Z)|'[^']*(?:'|\Z)|\"[^\"]*(?:\"|\Z)|`[^`]*(?:`|\Z)|\[[^\]]*(?:\]|\Z)",
    re.DOTALL,
)
# "ON CONFLICT DO UPDATE", "ON DUPLICATE KEY UPDATE", "FOR UPDATE" e o MERGE não pedem WHERE.
_DELETE = re.compile(r"(?<!then )(?<!on )\bdelete\b")
_UPDATE = re.compile(r"(?<!then )(?<!do )(?<!key )(?<!for )(?<!on )\bupdate\b")


def sql_alerts(text: str) -> tuple[str, ...]:
    """DELETE ou UPDATE sem WHERE. Ausência de aviso não quer dizer que é seguro."""
    code = _NOT_CODE.sub(" x ", text)
    found: dict[str, None] = {}
    levels: list[list[str]] = [[]]  # um WHERE dentro de parênteses não vale para fora
    for char in code + ";":
        if char == "(":
            levels.append([])
        elif char == ")":
            _look("".join(levels.pop()), found)
            levels = levels or [[]]
            levels[-1].append(" x ")
        elif char == ";":
            for level in levels:
                _look("".join(level), found)
            levels = [[]]
        else:
            levels[-1].append(char)
    return tuple(found)


def _look(statement: str, found: dict[str, None]) -> None:
    text = " ".join(statement.split()).casefold()
    for name, pattern, needed in (("DELETE", _DELETE, "from"), ("UPDATE", _UPDATE, "set")):
        match = pattern.search(text)
        rest = set(re.findall(r"\w+", text[match.end() :])) if match else set()
        if needed in rest and "where" not in rest:
            found[f"{name} sem WHERE na sugestão: atinge todas as linhas da tabela."] = None
