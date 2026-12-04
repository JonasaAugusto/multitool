"""Pré-visualização de um item da Lixeira, com botão Salvar próprio."""

from __future__ import annotations

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QImageReader, QPixmap
from PySide6.QtWidgets import QDialog, QLabel, QPlainTextEdit, QScrollArea, QVBoxLayout, QWidget

from featherbox.core.staging import Artifact, TrashService
from featherbox.ui.api import button, muted, row, save_artifact

IMAGE = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".svg", ".ico"}
TEXT = {
    ".txt", ".md", ".json", ".csv", ".log", ".xml", ".yaml", ".yml", ".toml", ".sql", ".mmd",
    ".py", ".js", ".ts", ".css", ".html", ".srt", ".vtt",
}  # fmt: skip
# Só formatos inertes podem ser abertos em outro programa a partir daqui.
EXTERNAL = {".pdf", ".mp3", ".wav", ".flac", ".ogg", ".m4a", ".mp4", ".mkv", ".avi", ".webm"}
TEXT_LIMIT = 200_000


class PreviewDialog(QDialog):
    def __init__(self, trash: TrashService, artifact: Artifact, parent: QWidget | None = None):
        super().__init__(parent)
        self.trash = trash
        self.artifact = artifact
        self.setWindowTitle(f"Visualizar: {artifact.name}")
        self.resize(720, 560)
        layout = QVBoxLayout(self)
        layout.addWidget(muted(artifact.name))
        self.content = self._build_content()
        layout.addWidget(self.content, 1)
        self.save_button = button("Salvar", "primary", "save")
        self.save_button.clicked.connect(self.save)
        close = button("Fechar")
        close.clicked.connect(self.reject)
        actions = [self.save_button, close]
        if artifact.path.suffix.lower() in EXTERNAL:
            external = button("Abrir no aplicativo padrão")
            external.clicked.connect(
                lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(artifact.path)))
            )
            actions.insert(1, external)
        layout.addLayout(row(*actions))

    def _build_content(self) -> QWidget:
        path = self.artifact.path
        suffix = path.suffix.lower()
        if not path.is_file():
            return muted("O arquivo não existe mais.")
        if suffix in IMAGE:
            reader = QImageReader(str(path))
            size = reader.size()
            if size.isValid() and (size.width() > 1400 or size.height() > 1400):
                reader.setScaledSize(size.scaled(1400, 1400, Qt.AspectRatioMode.KeepAspectRatio))
            image = reader.read()
            if not image.isNull():
                pixmap = QPixmap.fromImage(image)
                if pixmap.width() > 660 or pixmap.height() > 430:
                    pixmap = pixmap.scaled(
                        660,
                        430,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                label = QLabel()
                label.setPixmap(pixmap)
                label.setAlignment(Qt.AlignmentFlag.AlignCenter)
                area = QScrollArea()
                area.setWidgetResizable(True)
                area.setWidget(label)
                return area
        if suffix in TEXT:
            with path.open("rb") as handle:
                data = handle.read(TEXT_LIMIT)
            editor = QPlainTextEdit(data.decode("utf-8", errors="replace"))
            editor.setReadOnly(True)
            return editor
        info = muted(
            f"Sem pré-visualização para este formato ({suffix or 'sem extensão'}, "
            f"{self.artifact.size:,} bytes). Salve para abrir.".replace(",", ".")
        )
        info.setAlignment(Qt.AlignmentFlag.AlignCenter)
        return info

    def save(self) -> None:
        if save_artifact(self, self.trash, self.artifact):
            self.accept()
