"""O que toda limpeza devolve: o que saiu, o que ficou e os erros que o usuário pode ler."""

from __future__ import annotations

from dataclasses import dataclass

MAX_DETAIL = 80


class CleanError(Exception):
    """A limpeza não foi feita. A mensagem pode ser mostrada ao usuário."""


class Cancelled(CleanError):
    def __init__(self) -> None:
        super().__init__("Cancelado. Nada foi salvo.")


class NeedsConsent(CleanError):
    """A limpeza causa uma perda que o usuário precisa aceitar antes (``accept_loss=True``)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Finding:
    """Um item do arquivo. Os textos podem vir do arquivo: são cortados e perdem os controles."""

    name: str
    detail: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", _readable(self.name))
        object.__setattr__(self, "detail", _readable(self.detail))


def _readable(text: str) -> str:
    text = "".join(c if c.isprintable() else " " for c in text[: MAX_DETAIL * 4])
    text = " ".join(text.split())
    return text if len(text) <= MAX_DETAIL else text[: MAX_DETAIL - 1] + "…"


@dataclass(frozen=True)
class Report:
    kind: str
    removed: tuple[Finding, ...]
    remaining: tuple[Finding, ...]  # lido do arquivo já gravado, não do que se pretendia gravar
    warnings: tuple[str, ...]
