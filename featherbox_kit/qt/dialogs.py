"""Diálogos centralizados (fáceis de substituir em testes). Os de arquivo são nativos."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QStandardPaths
from PySide6.QtWidgets import QFileDialog, QInputDialog, QLineEdit, QMessageBox, QWidget


def _documents() -> str:
    return QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)


def ask_save_path(parent: QWidget | None, suggested_name: str, title: str = "Salvar como") -> str:
    suffix = Path(suggested_name).suffix.lstrip(".")
    filters = "Todos os arquivos (*)"
    if suffix:
        filters = f"Arquivo {suffix.upper()} (*.{suffix});;{filters}"
    chosen, _ = QFileDialog.getSaveFileName(
        parent, title, str(Path(_documents()) / suggested_name), filters
    )
    return chosen


def ask_open_paths(
    parent: QWidget | None, *, multiple: bool = False, filters: str = "Todos os arquivos (*)"
) -> list[Path]:
    if multiple:
        chosen, _ = QFileDialog.getOpenFileNames(parent, "Abrir", _documents(), filters)
        return [Path(p) for p in chosen]
    path, _ = QFileDialog.getOpenFileName(parent, "Abrir", _documents(), filters)
    return [Path(path)] if path else []


def ask_directory(parent: QWidget | None, start: str = "") -> str:
    return QFileDialog.getExistingDirectory(parent, "Escolher pasta", start or _documents())


def ask_password(parent: QWidget | None, title: str, text: str) -> str:
    """Retorna "" se o usuário cancelar."""
    value, accepted = QInputDialog.getText(parent, title, text, QLineEdit.EchoMode.Password)
    return value if accepted else ""


def confirm(parent: QWidget | None, title: str, text: str, action: str = "Confirmar") -> bool:
    box = QMessageBox(QMessageBox.Icon.Question, title, text, parent=parent)
    accept = box.addButton(action, QMessageBox.ButtonRole.AcceptRole)
    box.setDefaultButton(box.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole))
    box.exec()
    return box.clickedButton() is accept


def info(parent: QWidget | None, title: str, text: str) -> None:
    QMessageBox.information(parent, title, text)


def error(parent: QWidget | None, title: str, text: str) -> None:
    QMessageBox.warning(parent, title, text)
