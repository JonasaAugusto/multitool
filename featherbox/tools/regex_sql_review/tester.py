"""Testa a regex de verdade, em outro processo e com limite de tempo. Nada sai do computador.

O motor é o ``re`` do Python. Uma regex pode levar anos para terminar, e o ``re`` não atende a
nenhum pedido de parada: só encerrar o processo resolve.
"""

from __future__ import annotations

import re
import signal
import threading
import time
import unicodedata
import warnings
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from featherbox_kit.processes import ProcessCancelled, ProcessError, run_process

SECONDS = 2.0  # por texto, contado depois que o processo avisa que vai começar
START_SECONDS = 20.0  # para tudo, contado do início: não depende de aviso nenhum
MAX_PATTERN = 2_000
MAX_SAMPLE = 100_000
MAX_MATCHES = 500
MAX_EXAMPLES = 100
MAX_SHOWN = 200  # caracteres de cada trecho encontrado

FLAGS = {
    "i": (re.IGNORECASE, "Ignorar maiúsculas (i)"),
    "m": (re.MULTILINE, "^ e $ em cada linha (m)"),
    "s": (re.DOTALL, "Ponto casa quebra de linha (s)"),
    "x": (re.VERBOSE, "Ignorar espaços e comentários (x)"),
}

# O ``re`` não solta o GIL enquanto casa: sem a pausa, o aviso não chega a sair do processo.
_PAUSE = 0.05
_NEXT_PAUSE = 0.02


@dataclass(frozen=True)
class Match:
    start: int
    end: int
    text: str
    groups: tuple[str | None, ...]
    names: Mapping[str, str | None]


@dataclass(frozen=True)
class RegexResult:
    matches: tuple[Match, ...]
    more: bool  # havia mais casamentos do que o limite
    seconds: float


class RegexError(ValueError):
    """Mensagem em português, segura para mostrar ao usuário."""


class RegexTimeout(RegexError):
    """``index`` é a posição do texto em que a regex travou; None se não se sabe."""

    index: int | None = None


class RegexCancelled(RegexError):
    """Quem chamou desistiu."""


@dataclass(frozen=True)
class Examples:
    """O que o usuário espera da regex: um texto por item."""

    accept: tuple[str, ...] = ()
    reject: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.accept or self.reject)

    @property
    def texts(self) -> tuple[str, ...]:
        return self.accept + self.reject


@dataclass(frozen=True)
class Failure:
    text: str
    found: str | None  # None: deveria casar e não casou; texto: casou e não deveria

    def __str__(self) -> str:
        if self.found is None:
            return f"Deveria casar e não casou: “{shorten(self.text)}”"
        return f"Não deveria casar e casou “{shorten(self.found)}” em “{shorten(self.text)}”"


@dataclass(frozen=True)
class Checked:
    """A regex diante dos exemplos e, por último, do texto livre."""

    failures: tuple[Failure, ...]
    sample: RegexResult


def read_examples(accept: str = "", reject: str = "") -> Examples:
    """Um exemplo por linha; linha em branco não conta, espaço nas pontas conta."""
    lists = [
        tuple(line for line in text.replace("\r\n", "\n").split("\n") if line.strip())
        for text in (accept, reject)
    ]
    if len(lists[0]) + len(lists[1]) > MAX_EXAMPLES:
        raise RegexError(f"São exemplos demais (máximo de {MAX_EXAMPLES}).")
    return Examples(*lists)


def try_regex(
    pattern: str,
    sample: str,
    flags: Iterable[str] = (),
    *,
    cancel: threading.Event | None = None,
    seconds: float = SECONDS,
) -> RegexResult:
    """Todos os casamentos no exemplo. Bloqueia: chame fora da thread da interface."""
    return _run(pattern, [(sample, MAX_MATCHES)], flags, cancel, seconds)[0]


def check(
    pattern: str,
    examples: Examples,
    sample: str = "",
    flags: Iterable[str] = (),
    *,
    cancel: threading.Event | None = None,
) -> Checked:
    """Confere cada exemplo, num processo só. "Casar" é achar a regex em algum ponto do texto."""
    texts = [(text, 1) for text in examples.texts]
    *results, last = _run(pattern, [*texts, (sample, MAX_MATCHES)], flags, cancel, SECONDS)
    failures = []
    for index, (text, result) in enumerate(zip(examples.texts, results, strict=True)):
        if index < len(examples.accept):
            if not result.matches:
                failures.append(Failure(text, None))
        elif result.matches:
            failures.append(Failure(text, result.matches[0].text))
    return Checked(tuple(failures), last)


def compare(
    old: str,
    new: str,
    sample: str,
    flags: Iterable[str] = (),
    *,
    cancel: threading.Event | None = None,
) -> str:
    """O que ``new`` casa a mais e a menos no exemplo."""
    flags = tuple(flags)
    return difference(
        try_regex(old, sample, flags, cancel=cancel), try_regex(new, sample, flags, cancel=cancel)
    )


def difference(old: RegexResult, new: RegexResult) -> str:
    before = {(match.start, match.end): match for match in old.matches}
    after = {(match.start, match.end): match for match in new.matches}
    lines = []
    for title, only in (
        ("A mais", [after[span] for span in after if span not in before]),
        ("A menos", [before[span] for span in before if span not in after]),
    ):
        if only:
            shown = "; ".join(f"“{shorten(m.text)}” ({m.start}–{m.end})" for m in only[:5])
            rest = f" e mais {len(only) - 5}" if len(only) > 5 else ""
            lines.append(f"{title} ({len(only)}): {shown}{rest}")
    if not lines:
        lines.append(
            "Casa os mesmos trechos que a original."
            if before
            else "Nem a original nem a sugestão casam algo no texto de teste."
        )
    if any(
        (before[span].groups, before[span].names) != (after[span].groups, after[span].names)
        for span in before.keys() & after.keys()
    ):
        lines.append("Os grupos capturados mudaram.")
    if old.more or new.more:
        lines.append(f"Só os primeiros {MAX_MATCHES} casamentos de cada uma foram comparados.")
    return "\n".join(lines)


def visible(text: str) -> str:
    """Mostra quebra de linha, controle e caractere invisível como código, numa linha só."""
    return "".join(
        {"\n": "\\n", "\r": "\\r", "\t": "\\t"}.get(char)
        or (f"\\u{ord(char):04x}" if unicodedata.category(char) in _HIDDEN else char)
        for char in text
    )


_HIDDEN = {"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"}


def shorten(text: str, limit: int = 60) -> str:
    return visible(text if len(text) <= limit else text[: limit - 1] + "…")


# -- processo ------------------------------------------------------------------
class _Stop(threading.Event):
    """Acionado pelo tempo ou por quem chamou, sem mexer no evento de quem chamou."""

    def __init__(self, outer: threading.Event | None) -> None:
        super().__init__()
        self.outer = outer
        self.timed_out = False

    def is_set(self) -> bool:
        return self.timed_out or (self.outer is not None and self.outer.is_set())

    def time_out(self) -> None:
        self.timed_out = True


def _run(
    pattern: str,
    texts: Sequence[tuple[str, int]],
    flags: Iterable[str],
    cancel: threading.Event | None,
    seconds: float,
) -> list[RegexResult]:
    if not pattern:
        raise RegexError("Escreva a regex que você quer testar.")
    if len(pattern) > MAX_PATTERN:
        raise RegexError(f"Regex longa demais para testar (máximo de {_number(MAX_PATTERN)}).")
    if sum(len(text) for text, _ in texts) > MAX_SAMPLE:
        raise RegexError(
            f"Texto de teste longo demais (máximo de {_number(MAX_SAMPLE)} caracteres)."
        )
    options = 0
    for flag in flags:
        if flag not in FLAGS:
            raise RegexError(f"Opção desconhecida: {shorten(flag)}. Use {', '.join(FLAGS)}.")
        options |= int(FLAGS[flag][0])

    stop = _Stop(cancel)
    current: int | None = None
    timer: threading.Timer | None = None

    def started(kind: str, value: Any) -> None:
        nonlocal current, timer
        if kind != "started":
            return
        if timer is not None:
            timer.cancel()
        current = value[0]
        timer = _timer(seconds, stop)

    limit = _timer(START_SECONDS, stop)
    try:
        kind, value = run_process(
            _worker,
            (pattern, options, list(texts)),
            on_message=started,
            cancel=stop,
            name="teste da regex",
        )
    except ProcessCancelled:
        if not stop.timed_out:
            raise RegexCancelled("Teste interrompido.") from None
        raise _timeout(current, seconds) from None
    except ProcessError as error:
        raise RegexError(str(error)) from None
    finally:
        limit.cancel()
        if timer is not None:
            timer.cancel()
    if kind == "invalid":
        raise RegexError(value)
    return value


def _timer(seconds: float, stop: _Stop) -> threading.Timer:
    timer = threading.Timer(seconds, stop.time_out)
    timer.daemon = True
    timer.start()
    return timer


def _timeout(index: int | None, seconds: float) -> RegexTimeout:
    if index is None:
        return RegexTimeout("O teste demorou demais para começar e foi encerrado. Tente de novo.")
    error = RegexTimeout(
        f"A regex passou de {seconds:g} segundos neste exemplo. É sinal de retrocesso "
        "catastrófico: evite repetição dentro de repetição."
    )
    error.index = index
    return error


def _number(value: int) -> str:
    return f"{value:,}".replace(",", ".")


def _worker(queue: Any, task: tuple[str, int, list[tuple[str, int]]]) -> None:
    """Alvo de ``run_process``. Compila aqui também: compilar pode demorar."""
    # No terminal, o Ctrl+C chega também aqui; quem encerra este processo é o que o abriu.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    pattern, options, texts = task
    try:
        compiled = None
        results = []
        for index, (text, limit) in enumerate(texts):
            queue.put(("started", (index,)))
            time.sleep(_NEXT_PAUSE if index else _PAUSE)
            if compiled is None:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    compiled = re.compile(pattern, options)
            results.append(_find(compiled, text, limit))
        queue.put(("done", ("ok", results)))
    except re.error as error:
        queue.put(("done", ("invalid", _explain(error))))
    except (OverflowError, RecursionError):
        queue.put(("done", ("invalid", "A regex é grande ou aninhada demais para o Python.")))
    except MemoryError:
        queue.put(("error", "Memória insuficiente para testar a regex."))
    except Exception as error:  # só o tipo: a mensagem poderia trazer o texto do usuário
        queue.put(("error", f"Não foi possível testar a regex ({type(error).__name__})."))


def _find(compiled: re.Pattern[str], text: str, limit: int) -> RegexResult:
    start = time.perf_counter()
    matches = []
    more = False
    for found in compiled.finditer(text):
        if len(matches) == limit:
            more = True
            break
        matches.append(
            Match(
                *found.span(),
                found[0][:MAX_SHOWN],
                tuple(_cut(value) for value in found.groups()),
                {name: _cut(value) for name, value in found.groupdict().items()},
            )
        )
    return RegexResult(tuple(matches), more, time.perf_counter() - start)


def _cut(value: str | None) -> str | None:
    return None if value is None else value[:MAX_SHOWN]


_MESSAGES = (
    ("missing ), unterminated subpattern", "falta fechar um parêntese"),
    ("unterminated character set", "falta fechar um colchete"),
    ("unbalanced parenthesis", "há um parêntese fechado a mais"),
    ("nothing to repeat", "não há o que repetir antes do quantificador"),
    ("multiple repeat", "há dois quantificadores seguidos"),
    ("min repeat greater", "o mínimo de repetições é maior que o máximo"),
    ("bad escape", "escape que o Python não aceita"),
    ("incomplete escape", "escape incompleto"),
    ("bad character range", "intervalo de caracteres invertido"),
    ("look-behind requires fixed-width", "o (?<=…) e o (?<!…) exigem tamanho fixo no Python"),
    ("redefinition of group name", "há dois grupos com o mesmo nome"),
    ("unknown group name", "grupo que não existe"),
    ("invalid group reference", "grupo que não existe"),
    ("cannot refer to an open group", "referência a um grupo ainda aberto"),
    ("bad character in group name", "nome de grupo inválido"),
    ("missing group name", "falta o nome do grupo"),
    ("unknown extension", "construção (?…) que o Python não aceita"),
    ("global flags not at the start", "opções como (?i) só valem no começo"),
)


def _explain(error: re.error) -> str:
    reason = next(
        (text for start, text in _MESSAGES if error.msg.startswith(start)), "erro de sintaxe"
    )
    where = "" if error.pos is None else f", na posição {error.pos + 1}"
    return f"A regex não é válida{where}: {reason}."
