"""Botão que só cria o arquivo na hora de salvar."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from featherbox_kit.files import FileError
from featherbox_kit.qt import dialogs
from featherbox_kit.qt.widgets import SaveButton


class SaveText(SaveButton):
    """``prepare`` devolve o nome e o texto. Desistir de salvar não deixa cópia."""

    def __init__(self, ctx: Any, prepare: Callable[[], tuple[str, str]], text: str) -> None:
        super().__init__(ctx, text)
        self._prepare = prepare

    def save(self) -> Path | None:
        name, text = self._prepare()
        try:
            artifact = self.ctx.files.create(name, text.encode("utf-8", "replace"))
        except (FileError, OSError):
            dialogs.error(self, "Não foi possível salvar", "O arquivo não pôde ser criado.")
            return None
        self.artifact = artifact
        saved = super().save()
        if saved is None and self.artifact is not None:
            self.ctx.files.discard(artifact.id)
        self.artifact = None
        self.setEnabled(True)
        return saved
