"""Papel de cada cor da página: fundo, texto e destaque. Regra local, sem IA, sem Qt e sem rede.

Só escolhe entre as cores recebidas. Sem indício suficiente, o papel fica sem cor.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import NamedTuple

ROLES = ("fundo", "texto", "destaque")
NOT_FOUND = "não identificado"

NORMAL, IMPORTANT, INLINE = range(3)  # força da declaração, da mais fraca para a mais forte


class Use(NamedTuple):
    """Declaração que resulta em uma única cor. Variáveis entram com o nome em ``property``."""

    color: str
    property: str
    selector: str
    media: str = ""  # condição que envolve a regra; vazio quando vale sempre
    strength: int = NORMAL


@dataclass(frozen=True)
class Role:
    name: str
    color: str  # vazio quando não identificado
    reason: str
    sure: bool

    def describe(self) -> str:
        """Motivo para mostrar, com "provável" quando o indício é fraco."""
        return f"provável: {self.reason}" if self.color and not self.sure else self.reason


_BACKGROUND = ("background", "background-color")
_MIN_USES = 2
_MIN_SHARE = 1 / 3
_MIN_CHROMA = 40  # distância entre o maior e o menor canal, de 0 a 255

_ALWAYS = re.compile(r"@layer\b.*|@supports\b.*|@media\s+(?:only\s+)?(?:all|screen)", re.S)
_COMMA = re.compile(r",(?![^()]*\))")
_BODY = re.compile(r"(?:(?:html|:root)\s*>?\s*)?body")
_HTML = re.compile(r"html|:root")
_LINK = re.compile(r"a(?::link|:any-link|\[href\])?")
_BUTTON = re.compile(
    r"(?:a|button)?\.(?:btn|button)(?:-primary)?|\.btn\.btn-primary|button"
    r"|(?:input|button)?\[type=[\"']?submit[\"']?\]"
)
_KINDS = (("body", _BODY), ("html", _HTML), ("link", _LINK), ("button", _BUTTON))

_FILLER = {"color", "colour", "cor", "clr", "body", "page", "site", "base", "default", "main", "bs"}
_NAMES = {
    "fundo": ("bg", "background", "fundo"),
    "texto": ("text", "fg", "foreground", "texto"),
    "destaque": ("accent", "destaque", "primary", "primaria", "brand", "marca", "link"),
}


def condition(context: Iterable[str]) -> str:
    """Regra @ que faz a declaração não valer sempre: tema escuro, largura, impressão, animação."""
    for block in context:
        if block.startswith("@") and not _ALWAYS.fullmatch(block):
            return block
    return ""


def kinds(selector: str) -> frozenset[str]:
    """O que o seletor alcança, entre body, html, link e button."""
    parts = _COMMA.split(selector[:200])
    if len(selector) >= 200:
        parts.pop()  # cortado no meio: "a" pode ser o começo de outro nome
    return frozenset(
        kind for part in parts for kind, pattern in _KINDS if pattern.fullmatch(part.strip())
    )


def _colorful(color: str) -> bool:
    channels = [int(color[i : i + 2], 16) for i in (1, 3, 5)]
    return max(channels) - min(channels) >= _MIN_CHROMA


def _word(variable: str) -> str:
    """O que sobra do nome da variável sem os termos neutros: ``--bs-body-bg`` vira ``bg``."""
    parts = [p for p in re.split(r"[-_]+", variable.lower()) if p]
    rest = [p for p in parts if p not in _FILLER]
    if not rest and "body" in parts and "color" in parts:
        return "text"  # --bs-body-color
    return rest[0] if len(rest) == 1 else ""


def _from_page(name: str, found: list[tuple[Use, frozenset[str]]]) -> Role | None:
    properties, label = (_BACKGROUND, "fundo") if name == "fundo" else (("color",), "cor")
    for element in ("body", "html"):
        uses = [u for u, what in found if element in what and u.property in properties]
        if uses:
            top = max(use.strength for use in uses)
            colors = [use.color for use in uses if use.strength == top]
            # Vale a última, mas a ordem entre as folhas baixadas não é garantida.
            return Role(name, colors[-1], f"{label} de {element}", len(set(colors)) == 1)
    return None


def _from_variable(name: str, variables: list[Use], allowed, confirmed: set[str]) -> Role | None:
    for word in _NAMES[name]:
        for use in variables:
            if _word(use.property) == word and allowed(use.color):
                reason = f"variável {use.property}"
                return Role(name, use.color, reason, use.color in confirmed)
    return None


def _from_count(name: str, colors: Iterable[str], reason: str) -> Role | None:
    count = Counter(colors)
    ranking = count.most_common(2)
    if not ranking:
        return None
    color, uses = ranking[0]
    tied = len(ranking) > 1 and ranking[1][1] == uses
    if tied or uses < _MIN_USES or uses < _MIN_SHARE * count.total():
        return None
    return Role(name, color, reason, False)


def _from_controls(found: list[tuple[str, str]], allowed) -> Role | None:
    found = [(color, origin) for color, origin in found if allowed(color)]
    if not found:
        return None
    ranking = Counter(color for color, _ in found).most_common(2)
    color, uses = ranking[0]
    origins = {origin for value, origin in found if value == color}
    if {"links", "botões"} <= origins:
        reason = "links e botões"
    elif "links" in origins:
        reason = "cor dos links"
    elif "botões" in origins:
        reason = "fundo dos botões"
    else:
        reason = "accent-color"
    return Role("destaque", color, reason, len(ranking) == 1 or ranking[1][1] < uses)


def assign(uses: Sequence[Use]) -> tuple[Role, ...]:
    """Um papel para cada nome de ``ROLES``, na mesma ordem."""
    known: dict[str, frozenset[str]] = {}
    found: list[tuple[Use, frozenset[str]]] = []
    variables: list[Use] = []
    for use in uses:
        if use.media:
            continue
        if use.property.startswith("--"):
            variables.append(use)
            continue
        if use.selector not in known:
            known[use.selector] = kinds(use.selector)
        found.append((use, known[use.selector]))

    controls: list[tuple[str, str]] = []
    others: list[Use] = []
    for use, what in found:
        if use.property == "accent-color":
            controls.append((use.color, "accent-color"))
        elif "link" in what and use.property == "color":
            controls.append((use.color, "links"))
        elif "button" in what and use.property in _BACKGROUND:
            controls.append((use.color, "botões"))
        elif not what & {"link", "button"}:
            others.append(use)  # a cor de um link ou botão não diz nada do texto e do fundo

    def missing(name: str) -> Role:
        return Role(name, "", "sem indício suficiente no CSS", False)

    background = (
        _from_page("fundo", found)
        or _from_variable("fundo", variables, lambda color: True, set())
        or _from_count(
            "fundo", (u.color for u in others if u.property in _BACKGROUND), "fundo mais usado"
        )
        or missing("fundo")
    )
    text = (
        _from_page("texto", found)
        or _from_variable("texto", variables, lambda color: color != background.color, set())
        or _from_count(
            "texto",
            (u.color for u in others if u.property == "color" and u.color != background.color),
            "cor de texto mais usada",
        )
        or missing("texto")
    )

    def stands_out(color: str) -> bool:
        return color not in (background.color, text.color) and _colorful(color)

    accent = (
        _from_variable("destaque", variables, stands_out, {color for color, _ in controls})
        or _from_controls(controls, stands_out)
        or _from_count(
            "destaque", (u.color for u in others if stands_out(u.color)), "cor viva mais usada"
        )
        or missing("destaque")
    )
    return background, text, accent
