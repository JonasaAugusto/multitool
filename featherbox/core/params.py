"""Validação de parâmetros vindos de fora (IA) contra o [params] de cada manifesto.

Só passa o que a ferramenta declara, com o tipo declarado. Parâmetros apenas preenchem campos:
quem recebe nunca deve executar, enviar ou baixar nada sem outro clique.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from featherbox.core.manifest import ToolManifest

MAX_TEXT = 4000
MAX_NUMBER = 1_000_000  # cabe em qualquer campo numérico do Qt
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f‪-‮⁦-⁩]")


def validate_params(
    manifest: ToolManifest, values: Any, query: str = ""
) -> tuple[dict[str, Any], list[str]]:
    """(aceitos, nomes recusados). query é a frase do usuário: endereços precisam vir dela."""
    if not isinstance(values, Mapping):
        return {}, []
    accepted: dict[str, Any] = {}
    rejected: list[str] = []
    for name, value in values.items():
        if value is None or value == "":
            continue
        spec = manifest.params.get(name) if isinstance(name, str) else None
        result = _convert(spec, value) if isinstance(spec, Mapping) else None
        if result is not None and (name == "url" or spec.get("format") == "url"):
            result = _address(result, query)
        if result is None:
            rejected.append(str(name)[:40])
        else:
            accepted[name] = result
    return accepted, rejected


def _convert(spec: Mapping[str, Any], value: Any) -> Any:
    kind = spec.get("type")
    options = spec.get("enum")
    result: Any = None
    if kind == "string" and isinstance(value, str):
        text = value.replace("\r\n", "\n").strip()
        if text and len(text) <= MAX_TEXT and not _CONTROL.search(text):
            result = text
    elif kind in ("integer", "number") and not isinstance(value, bool):
        number = value
        if isinstance(value, str) and re.fullmatch(r"\s*-?\d{1,9}\s*", value):
            number = int(value)
        if isinstance(number, int | float) and math.isfinite(number) and abs(number) <= MAX_NUMBER:
            if kind == "number":
                result = number
            elif number == int(number):
                result = int(number)
        if result is not None:
            low, high = spec.get("minimum"), spec.get("maximum")
            if (low is not None and result < low) or (high is not None and result > high):
                result = None
    elif kind == "boolean" and isinstance(value, bool):
        result = value
    if result is None or not isinstance(options, list):
        return result
    for option in options:
        if option == result or (
            isinstance(option, str)
            and isinstance(result, str)
            and option.casefold() == result.casefold()
        ):
            return option
    return None


def _address(value: Any, query: str) -> str | None:
    """Só um endereço http(s) que o próprio usuário digitou (a IA não inventa destinos)."""
    if not isinstance(value, str) or any(c.isspace() for c in value):
        return None
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    # A palavra inteira, e não um pedaço dela: "lo.com" não é o "exemplo.com.br" digitado.
    wanted = value.rstrip("/").casefold()
    for word in query.split():
        word = word.strip("\"'“”‘’()[]<>,;!?.").rstrip("/").casefold()
        if word == wanted or ("://" not in word and word == wanted.split("://", 1)[1]):
            return value
    return None
