"""A ferramenta inteira num lugar só, para quem a usa em outro projeto.

O caminho é sempre o mesmo: ``collect`` lê os nomes, ``apply_rules`` ou ``suggest`` propõem,
``review`` monta a prévia e ``rename`` aplica, com o ``Journal`` que permite ``undo`` e ``finish``.
"""

from __future__ import annotations

from .apply import Outcome, finish, inspect, rename, undo
from .journal import Batch, Journal, RenameError
from .names import visible
from .plan import Item, Plan, Row, collect
from .rules import Rules, apply_rules
from .suggest import Request, Suggestions, prepare, review, suggest

__all__ = [
    "Batch",
    "Item",
    "Journal",
    "Outcome",
    "Plan",
    "RenameError",
    "Request",
    "Row",
    "Rules",
    "Suggestions",
    "apply_rules",
    "collect",
    "finish",
    "inspect",
    "prepare",
    "rename",
    "review",
    "suggest",
    "undo",
    "visible",
]
