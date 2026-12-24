"""Mudanças que o usuário faz nos itens da ata, sem perder o que a IA escreveu (sem Qt).

A ata é remontada a cada resposta que chega. Por isso a mudança fica à parte, ligada ao item pela
prova dele, e é aplicada de novo. O trecho original nunca muda.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace

from .transcript import NO_SPEAKER
from .verify import ItemOfMinutes

EDITED = "editado por você"


@dataclass(frozen=True)
class Edit:
    text: str
    owner: str = ""
    due: str = ""
    removed: bool = False


@dataclass(frozen=True)
class Overview:
    """Resumo único escrito pela IA. ``stale``: os itens mudaram depois dele."""

    text: str
    warnings: tuple[str, ...] = ()
    stale: bool = False


def edit_of(item: ItemOfMinutes) -> Edit:
    """O item como está, pronto para mudar."""
    return Edit(item.text, "" if item.owner == NO_SPEAKER else item.owner, item.due)


def keyed(items: Iterable[ItemOfMinutes]) -> list[tuple[str, ItemOfMinutes]]:
    """Cada item com uma chave que não muda quando a mesma resposta é conferida de novo."""
    seen: dict[str, int] = {}
    result = []
    for item in items:
        proof = item.proof
        parts = [item.kind, item.text, proof.start, proof.end, proof.quote]
        key = hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:32]
        seen[key] = seen.get(key, 0) + 1
        result.append((key if seen[key] == 1 else f"{key}-{seen[key]}", item))
    return result


def apply(item: ItemOfMinutes, edit: Edit | None) -> ItemOfMinutes:
    """O item com a mudança e a marca de quem mudou; sem mudança de verdade, o próprio item."""
    if edit is None:
        return item
    text, owner, due = (" ".join(value.split()) for value in (edit.text, edit.owner, edit.due))
    changed = replace(item, text=text or item.text, owner=owner or NO_SPEAKER, due=due)
    if changed == item:
        return item
    note = f"{EDITED}; os outros avisos são sobre o texto da IA" if item.warnings else EDITED
    return replace(changed, warnings=(note, *item.warnings))


def is_edited(item: ItemOfMinutes) -> bool:
    return bool(item.warnings) and item.warnings[0].startswith(EDITED)


def kept(items: Iterable[ItemOfMinutes], edits: Mapping[str, Edit]) -> tuple[ItemOfMinutes, ...]:
    """Os itens com as mudanças, sem os excluídos."""
    pairs = ((item, edits.get(key)) for key, item in keyed(items))
    return tuple(apply(item, edit) for item, edit in pairs if not (edit and edit.removed))


def lost(items: Iterable[ItemOfMinutes], edits: Mapping[str, Edit]) -> tuple[str, ...]:
    """Textos mudados por você cujo item não existe mais (uma parte nova o juntou a outro)."""
    keys = {key for key, _ in keyed(items)}
    return tuple(edit.text for key, edit in edits.items() if key not in keys and not edit.removed)
