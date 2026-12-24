"""Versões de um prompt, só na memória, e a comparação entre duas delas, sem IA e sem Qt."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from featherbox_kit import textdiff

MAX_VERSIONS = 30
AI = "ia"
EDITED = "edição"
NOT_A_VERDICT = "A comparação mostra o que mudou; ela não diz qual versão funciona melhor."


@dataclass(frozen=True)
class Version:
    """``request`` é o pedido que gerou a versão; vazio quando ela veio de uma edição à mão."""

    number: int
    prompt: str
    request: str
    origin: str


class History:
    """As últimas ``MAX_VERSIONS`` versões. O número de uma versão nunca é reaproveitado."""

    def __init__(self) -> None:
        self._items: list[Version] = []
        self._next = 1
        self.dropped = 0  # quantas saíram por causa do limite

    @property
    def items(self) -> tuple[Version, ...]:
        return tuple(self._items)

    def add(self, prompt: str, request: str, origin: str, *, keep: int | None = None) -> Version:
        """Guarda uma versão. Acima do limite sai a mais antiga, menos a de número ``keep``."""
        version = Version(self._next, prompt, request, origin)
        self._next += 1
        self._items.append(version)
        if len(self._items) > MAX_VERSIONS:
            oldest = next(i for i, item in enumerate(self._items) if item.number != keep)
            del self._items[oldest]
            self.dropped += 1
        return version

    def get(self, number: int) -> Version:
        """Levanta ``KeyError`` se a versão não existe ou já saiu."""
        for version in self._items:
            if version.number == number:
                return version
        raise KeyError(number)


def compare(old: Version, new: Version) -> list[textdiff.Edit]:
    """O que mudou de ``old`` para ``new``.

    Levanta ``textdiff.TextTooLargeError`` se um dos textos passar do limite do kit.
    """
    return textdiff.diff(old.prompt, new.prompt)


def marked(old: str, edits: Sequence[textdiff.Edit]) -> tuple[list, list]:
    """Os dois textos em trechos ``(texto, mudou)``, para mostrar lado a lado."""
    before: list[tuple[str, bool]] = []
    after: list[tuple[str, bool]] = []
    position = 0
    for edit in edits:
        same = (old[position : edit.start], False)
        before += (same, (edit.before, True))
        after += (same, (edit.after, True))
        position = edit.end
    rest = (old[position:], False)
    return [p for p in (*before, rest) if p[0]], [p for p in (*after, rest) if p[0]]


def describe(old: str, edits: Sequence[textdiff.Edit]) -> str:
    """As mudanças em palavras, uma por linha, com a linha do texto antigo."""
    if not edits:
        return "Nenhuma diferença entre as duas versões."
    removed = sum(bool(edit.before) for edit in edits)
    added = sum(bool(edit.after) for edit in edits)
    lines = [f"Trechos retirados: {removed}. Trechos incluídos: {added}."]
    line, position = 1, 0
    for edit in edits:
        line += old.count("\n", position, edit.start)
        position = edit.start
        parts = (("retirado", edit.before), ("incluído", edit.after))
        text = "; ".join(f"{verb} {_quoted(value)}" for verb, value in parts if value)
        lines.append(f"Linha {line}: {text}")
    return "\n".join([*lines, NOT_A_VERDICT])


def _quoted(text: str) -> str:
    shown = f"“{text.replace(chr(10), '↵')}”"
    return shown if text.strip() else f"{shown} (só espaço ou quebra de linha)"
