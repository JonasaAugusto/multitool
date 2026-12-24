"""Peças de tela das ferramentas.

Mantém a camada visual isolada: trocar tema ou biblioteca de widgets não altera as ferramentas.

A tela recebe um contexto (``ctx``): o do Featherbox, dentro do app, ou ``host.StandaloneContext``,
fora dele. Aqui só se usam ``ctx.manifest.name``, ``ctx.manifest.description`` e ``ctx.files``.
"""

from __future__ import annotations

import html
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..files import FileError
from . import dialogs, icons, theme

__all__ = [
    "Card",
    "EmptyState",
    "FileDropArea",
    "SaveButton",
    "StatusLabel",
    "ToolPage",
    "button",
    "dialogs",
    "heading",
    "icons",
    "muted",
    "plain_tip",
    "restyle",
    "row",
    "save_artifact",
    "subtitle",
    "theme",
]


def restyle(widget: QWidget) -> None:
    """Reaplica o QSS depois de mudar uma propriedade dinâmica."""
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def _label(text: str, role: str) -> QLabel:
    label = QLabel(text)
    label.setProperty("role", role)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


def heading(text: str) -> QLabel:
    return _label(text, "heading")


def subtitle(text: str) -> QLabel:
    return _label(text, "subtitle")


def muted(text: str) -> QLabel:
    return _label(text, "muted")


def plain_tip(text: str) -> str:
    """Dica (``setToolTip``) que mostra ``text`` como é.

    O Qt adivinha se uma dica é HTML. Use sempre que o texto vier de arquivo, da rede, da IA ou de
    quem usa.
    """
    return f'<p style="white-space: pre-wrap">{html.escape(text)}</p>' if text else ""


def button(text: str, role: str = "", icon: str = "") -> QPushButton:
    """role: "" | "primary" | "danger"."""
    result = QPushButton(text)
    result.setCursor(Qt.CursorShape.PointingHandCursor)
    if role:
        result.setProperty("role", role)
    if icon:
        palette = theme.current()
        color = palette.accent_text if role == "primary" else palette.text
        result.setIcon(icons.icon(icon, color, disabled=palette.muted))
    return result


def row(*widgets: QWidget, stretch: bool = True) -> QHBoxLayout:
    layout = QHBoxLayout()
    layout.setSpacing(8)
    for widget in widgets:
        layout.addWidget(widget)
    if stretch:
        layout.addStretch(1)
    return layout


class Card(QFrame):
    def __init__(self, title: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(16, 14, 16, 14)
        self.body.setSpacing(10)
        if title:
            self.body.addWidget(subtitle(title))


class StatusLabel(QLabel):
    """Mensagem embutida. level: "" | ok | warn | error | busy."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWordWrap(True)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.hide()

    def show_message(self, text: str, level: str = "") -> None:
        self.setText(text)
        self.setProperty("level", level)
        restyle(self)
        self.setVisible(bool(text))

    def clear(self) -> None:
        self.show_message("")


class EmptyState(QWidget):
    def __init__(
        self, icon: str, title: str, text: str = "", parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 48, 24, 48)
        layout.addStretch(1)
        picture = QLabel()
        picture.setPixmap(icons.pixmap(icon, theme.current().muted, 56))
        for widget in (picture, subtitle(title), muted(text)):
            widget.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(widget)
        layout.addStretch(1)


class FileDropArea(QFrame):
    """Área para arrastar arquivos ou clicar e escolher."""

    files_selected = Signal(list)  # list[pathlib.Path]

    def __init__(
        self,
        text: str = "Arraste um arquivo aqui ou clique para escolher",
        extensions: Iterable[str] = (),
        multiple: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("dropArea")
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(110)
        self.extensions = tuple("." + e.lower().lstrip(".") for e in extensions)
        self.multiple = multiple
        label = muted(text)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        QVBoxLayout(self).addWidget(label)

    def accepted(self, paths: Iterable[Path]) -> list[Path]:
        found = [
            p
            for p in paths
            if p.is_file() and (not self.extensions or p.suffix.lower() in self.extensions)
        ]
        return found if self.multiple else found[:1]

    def mouseReleaseEvent(self, event: Any) -> None:
        patterns = " ".join(f"*{e}" for e in self.extensions) or "*"
        chosen = dialogs.ask_open_paths(
            self, multiple=self.multiple, filters=f"Arquivos ({patterns})"
        )
        if chosen:
            self.files_selected.emit(chosen)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self._highlight(True)

    def dragLeaveEvent(self, event: Any) -> None:
        self._highlight(False)

    def dropEvent(self, event: QDropEvent) -> None:
        self._highlight(False)
        paths = (Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile())
        found = self.accepted(paths)
        if found:
            self.files_selected.emit(found)

    def _highlight(self, active: bool) -> None:
        self.setProperty("active", "true" if active else "false")
        restyle(self)


def save_artifact(parent: QWidget | None, files: Any, artifact: Any) -> Path | None:
    """Botão "Salvar" padrão: diálogo nativo e promoção do artefato.

    files é ctx.files (ou o serviço de Lixeira). Retorna None se o usuário cancelar ou falhar.
    """
    chosen = dialogs.ask_save_path(parent, artifact.name)
    if not chosen:
        return None
    try:
        return files.save_to(artifact.id, chosen)
    except (OSError, FileError) as error:
        dialogs.error(parent, "Não foi possível salvar", str(error))
        return None


class SaveButton(QPushButton):
    """Botão "Salvar" para o artefato atual de uma ferramenta que gera arquivo."""

    saved = Signal(object)  # pathlib.Path

    def __init__(self, ctx: Any, text: str = "Salvar", parent: QWidget | None = None):
        super().__init__(text, parent)
        self.ctx = ctx
        self.artifact: Any | None = None
        self.setProperty("role", "primary")
        palette = theme.current()
        self.setIcon(icons.icon("save", palette.accent_text, disabled=palette.muted))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setEnabled(False)
        self.clicked.connect(self.save)

    def set_artifact(self, artifact: Any | None) -> None:
        self.artifact = artifact
        self.setEnabled(artifact is not None)

    def save(self) -> Path | None:
        if self.artifact is None:
            return None
        try:
            # Reconsulta: o item pode ter sido salvo ou excluído pela Lixeira.
            current = self.ctx.files.get(self.artifact.id)
        except FileError as error:
            dialogs.error(self, "Não foi possível salvar", str(error))
            self.set_artifact(None)
            return None
        destination = save_artifact(self, self.ctx.files, current)
        if destination:
            self.saved.emit(destination)
        return destination


class ToolPage(QWidget):
    """Base da tela de uma ferramenta. Adicione widgets em self.body."""

    def __init__(self, ctx: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.setObjectName("page")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(6)
        layout.addWidget(heading(ctx.manifest.name))
        layout.addWidget(muted(ctx.manifest.description))
        layout.addSpacing(12)
        self.body = QVBoxLayout()
        self.body.setSpacing(12)
        layout.addLayout(self.body, 1)

    def apply_params(self, params: dict[str, Any]) -> None:
        """Pré-configuração (busca inteligente). Ignore chaves desconhecidas."""

    def on_show(self) -> None:
        """A tela voltou a ficar visível."""

    def shutdown(self) -> None:
        """O app vai encerrar."""
