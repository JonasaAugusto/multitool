"""Diálogos centralizados (fáceis de substituir em testes). Os de arquivo são nativos."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QStandardPaths, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QFileDialog, QInputDialog, QLineEdit, QMessageBox, QWidget

from ..files import FileError, saving_to

SAVED, DROPPED, CANCELLED = "salvo", "descartado", "cancelado"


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


def message_box(
    icon: QMessageBox.Icon, title: str, text: str, parent: QWidget | None
) -> QMessageBox:
    """Caixa de mensagem que mostra ``text`` como é: o Qt adivinharia se ele é HTML."""
    box = QMessageBox(icon, title, "", parent=parent)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setText(text)
    return box


def confirm(
    parent: QWidget | None,
    title: str,
    text: str,
    action: str = "Confirmar",
    refuse: str = "Cancelar",
) -> bool:
    box = message_box(QMessageBox.Icon.Question, title, text, parent)
    accept = box.addButton(action, QMessageBox.ButtonRole.AcceptRole)
    box.setDefaultButton(box.addButton(refuse, QMessageBox.ButtonRole.RejectRole))
    box.exec()
    return box.clickedButton() is accept


def offer_to_save(
    parent: QWidget | None,
    title: str,
    text: str,
    name: str,
    content: str | bytes,
    *,
    can_cancel: bool = False,
) -> str:
    """Oferece salvar o que se perderia: ``SAVED``, ``DROPPED`` ou ``CANCELLED``.

    Quem fecha a tela não tem como desistir: sem ``can_cancel``, desistir da escolha do arquivo faz
    a pergunta de novo, e com o Windows encerrando a sessão nada é perguntado.
    """
    if not can_cancel and QGuiApplication.instance().isSavingSession():
        return DROPPED
    while True:
        box = message_box(QMessageBox.Icon.Warning, title, text, parent)
        save = box.addButton("Salvar", QMessageBox.ButtonRole.AcceptRole)
        drop = box.addButton("Descartar", QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(save)
        back = box.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole) if can_cancel else drop
        box.setEscapeButton(back)
        box.exec()
        if box.clickedButton() is not save:
            return DROPPED if box.clickedButton() is drop else CANCELLED
        if save_content(parent, name, content):
            return SAVED
        if can_cancel:
            return CANCELLED


def save_content(parent: QWidget | None, name: str, content: str | bytes) -> Path | None:
    """Pergunta onde e grava. None se a pessoa desistiu ou se não deu, com a mensagem mostrada."""
    if not (chosen := ask_save_path(parent, name)):
        return None
    data = content if isinstance(content, bytes) else content.encode("utf-8", "replace")
    try:
        with saving_to(Path(chosen), replace=True) as partial:
            partial.write_bytes(data)
    except (FileError, OSError) as problem:
        known = isinstance(problem, FileError)
        message = str(problem) if known else "O arquivo não pôde ser gravado."
        error(parent, "Não foi possível salvar", message)
        return None
    return Path(chosen)


def info(parent: QWidget | None, title: str, text: str) -> None:
    message_box(QMessageBox.Icon.Information, title, text, parent).exec()


def error(parent: QWidget | None, title: str, text: str) -> None:
    message_box(QMessageBox.Icon.Warning, title, text, parent).exec()
