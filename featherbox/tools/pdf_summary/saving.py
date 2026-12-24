"""Salvar só quando a pessoa pede: o texto lido e o andamento de um resumo."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QMessageBox, QWidget

from featherbox_kit.files import FileError, saving_to
from featherbox_kit.qt import dialogs
from featherbox_kit.qt.widgets import SaveButton

from .logic import SummaryError

MAX_PROGRESS = 50 * 1024 * 1024
SAVE, DROP, CANCEL = "salvar", "descartar", "cancelar"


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


def ask_unsaved(parent: QWidget | None, ready: int, total: int, *, can_cancel: bool) -> str:
    """O que fazer com as partes já respondidas que se perderiam: SAVE, DROP ou CANCEL."""
    count = "1 parte" if ready == 1 else f"{ready} partes"
    box = QMessageBox(
        QMessageBox.Icon.Warning,
        "Guardar o andamento do resumo?",
        f"A IA já respondeu {count} de {total}, e isso não foi salvo. Sem salvar, pedir de novo "
        "será cobrado outra vez.\n\nO arquivo de andamento tem trechos do documento, sem máscara.",
        parent=parent,
    )
    save = box.addButton("Salvar andamento", QMessageBox.ButtonRole.AcceptRole)
    drop = box.addButton("Descartar", QMessageBox.ButtonRole.DestructiveRole)
    box.setDefaultButton(save)
    if can_cancel:
        box.setEscapeButton(box.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole))
    else:
        box.setEscapeButton(drop)
    box.exec()
    clicked = box.clickedButton()
    if clicked is save:
        return SAVE
    return CANCEL if can_cancel and clicked is not drop else DROP


def write_progress(parent: QWidget | None, name: str, text: str) -> Path | None:
    """Pergunta onde e grava. None se a pessoa desistiu ou se não deu."""
    chosen = dialogs.ask_save_path(parent, name)
    if not chosen:
        return None
    try:
        with saving_to(Path(chosen), replace=True) as partial:
            partial.write_text(text, "utf-8")
    except (FileError, OSError) as error:
        message = str(error) if isinstance(error, FileError) else "O arquivo não pôde ser gravado."
        dialogs.error(parent, "Não foi possível salvar", message)
        return None
    return Path(chosen)


def read_progress(path: Path) -> str:
    try:
        if path.stat().st_size > MAX_PROGRESS:
            raise SummaryError("O arquivo é grande demais para ser um andamento.")
        return path.read_text("utf-8")
    except (OSError, UnicodeError) as error:
        raise SummaryError("O andamento salvo não pôde ser lido.") from error
