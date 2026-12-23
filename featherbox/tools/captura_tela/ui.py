"""Tela do print com anotações."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from PIL.Image import Image
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QComboBox, QWidget

from featherbox_kit.qt import dialogs
from featherbox_kit.qt.widgets import Card, StatusLabel, ToolPage, button, muted, row

from . import logic, overlay, render, screens
from .editor import Editor

HIDE_MS = 300  # tempo para o Windows terminar de esconder a janela
WAITS = (0, 3, 5, 10)
IMAGE_TYPES = ("png", "jpg", "jpeg", "webp", "bmp", "gif", "tif", "tiff")
_log = logging.getLogger(__name__)


class CapturePage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.task: asyncio.Task | None = None
        self.selector: overlay.Selector | None = None
        self._busy = False
        self._mode = ""
        self._target: logic.Screen | None = None
        self._hidden: tuple[QWidget, Qt.WindowState] | None = None  # janela a devolver
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._capture)

        self._build_capture()
        self._build_editor()
        self.body.addStretch(1)
        self.refresh_monitors()
        self._sync()

    def _build_capture(self) -> None:
        card = Card("Capturar")
        self.region_button = button("Região", "primary")
        self.region_button.clicked.connect(lambda: self.start("region"))
        self.monitor_button = button("Este monitor")
        self.monitor_button.clicked.connect(lambda: self.start("monitor"))
        self.monitors = QComboBox()
        self.all_button = button("Todas as telas")
        self.all_button.clicked.connect(lambda: self.start("all"))
        self.wait = QComboBox()
        for seconds in WAITS:
            self.wait.addItem(f"Esperar {seconds} s" if seconds else "Sem espera", seconds)
        self.open_button = button("Abrir imagem…", icon="folder")
        self.open_button.clicked.connect(self.open_image)
        card.body.addLayout(row(self.region_button, self.monitor_button, self.monitors))
        card.body.addLayout(row(self.all_button, self.wait, self.open_button))
        card.body.addWidget(
            muted(
                "Esta janela se esconde durante a captura e volta em seguida. A captura fica só na "
                "memória até você copiar ou salvar."
            )
        )
        self.status = StatusLabel()
        card.body.addWidget(self.status)
        self.body.addWidget(card)

    def _build_editor(self) -> None:
        self.result = Card("Anotar")
        self.editor = Editor()
        self.editor.notice.connect(lambda text: self.status.show_message(text, "warn"))
        self.editor.changed.connect(self.status.clear)
        self.result.body.addWidget(self.editor)
        self.body.addWidget(self.result)

    # -- monitores ----------------------------------------------------------
    def refresh_monitors(self) -> None:
        """A lista só aparece quando há mais de um monitor. O primeiro item é o desta janela."""
        found, chosen = screens.available(), self.monitors.currentData()
        self.monitors.clear()
        self.monitors.addItem("Onde está esta janela", None)
        for number, screen in enumerate(found, 1):
            width, height = round(screen.width * screen.scale), round(screen.height * screen.scale)
            self.monitors.addItem(f"{number}: {screen.name} ({width} x {height})", screen)
            if screen == chosen:
                self.monitors.setCurrentIndex(number)
        self.monitors.setVisible(len(found) > 1)
        self.all_button.setVisible(len(found) > 1)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.refresh_monitors()

    # -- captura ------------------------------------------------------------
    def start(self, mode: str) -> None:
        """mode: "region", "monitor" ou "all"."""
        if self._busy or not self._may_replace():
            return
        self._mode, self._target = mode, None
        if mode == "monitor":
            self._target = self.monitors.currentData() or screens.describe(self.screen())
        self._set_busy(True)
        self.status.clear()
        window = self.window()
        if window.isVisible():
            self._hidden = window, window.windowState()
            window.hide()
        self._timer.start(HIDE_MS + 1000 * self.wait.currentData())

    def _capture(self) -> None:
        if self._hidden and self._hidden[0].isVisible():  # reaberta durante a espera
            self._hidden[0].hide()
            self._timer.start(HIDE_MS)
            return
        try:
            parts = screens.grab_all(self._target)
            if self._mode == "region":
                self._select(parts)
                return
            image = screens.join(parts)
        except Exception as error:
            self._capture_failed(error)
            return
        self._captured(image, any(screens.is_blank(part) for _, part in parts))

    def _select(self, parts: list[screens.Part]) -> None:
        self.selector = overlay.Selector(parts, self)

        def selected(info: logic.Screen, area: logic.Rect) -> None:
            try:
                source = next(image for screen, image in parts if screen == info)
                image, blank = render.crop(source, area), screens.is_blank(source)
            except Exception as error:  # a janela volta mesmo assim
                self._capture_failed(error)
                return
            self._captured(image, blank)

        self.selector.selected.connect(selected)
        self.selector.cancelled.connect(self._cancelled)
        self.selector.show()

    def _captured(self, image: Image, blank: bool) -> None:
        self._finish_capture()
        self._edit(image)
        if blank:
            self.status.show_message(screens.BLANK_NOTICE, "warn")

    def _cancelled(self) -> None:
        self._finish_capture()
        self.status.show_message("Captura cancelada.")

    def _capture_failed(self, error: Exception) -> None:
        self._finish_capture()
        self.refresh_monitors()
        self._show_error(error, "Não foi possível capturar a tela.")

    def _finish_capture(self) -> None:
        """Único ponto que devolve a janela: sucesso, cancelamento, erro e encerramento."""
        self._timer.stop()
        hidden, self._hidden = self._hidden, None
        if hidden:
            window, state = hidden
            window.setWindowState(state)
            window.show()
            window.raise_()
            window.activateWindow()
        selector, self.selector = self.selector, None
        if selector:
            selector.close()
            selector.deleteLater()
        self._set_busy(False)

    # -- imagem -------------------------------------------------------------
    def _may_replace(self) -> bool:
        return not self.editor.items or dialogs.confirm(
            self,
            "Descartar as anotações?",
            "O print atual tem anotações. Elas serão perdidas.",
            "Descartar",
        )

    def _edit(self, image: Image) -> None:
        self.editor.load(image)
        self._sync()
        self.editor.canvas.setFocus()

    def open_image(self) -> None:
        if self._busy or not self._may_replace():
            return
        patterns = " ".join(f"*.{extension}" for extension in IMAGE_TYPES)
        chosen = dialogs.ask_open_paths(self, filters=f"Imagens ({patterns})")
        if chosen:
            self.open_path(Path(chosen[0]))

    def open_path(self, path: Path) -> None:
        def work() -> Image:
            if path.stat().st_size > render.MAX_BYTES:
                raise logic.CaptureError("A imagem passa de 100 MB.")
            return render.load(path.read_bytes())

        def done(image: Image) -> None:
            self._set_busy(False)
            self._edit(image)
            self.status.show_message(
                "Imagem aberta sem o perfil de cor: algumas fotos podem mudar um pouco de tom."
            )

        def failed(error: Exception) -> None:
            self._set_busy(False)
            self._show_error(error, "Não foi possível abrir a imagem.")

        self._set_busy(True)
        self.status.show_message("Abrindo…", "busy")
        self.task = self.ctx.run_async(asyncio.to_thread(work), done, failed)

    # -- estado -------------------------------------------------------------
    def _show_error(self, error: Exception, fallback: str) -> None:
        if isinstance(error, logic.CaptureError):
            fallback = str(error)
        elif isinstance(error, OSError) and error.strerror:
            fallback = f"{fallback} {error.strerror}."
        else:  # só o tipo: a mensagem pode ter dado do usuário
            _log.error("Falha inesperada no print: %s", type(error).__name__)
        self.status.show_message(fallback, "error")

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._sync()

    def _sync(self) -> None:
        for widget in (
            self.region_button,
            self.monitor_button,
            self.monitors,
            self.all_button,
            self.wait,
            self.open_button,
        ):
            widget.setEnabled(not self._busy)
        self.result.setVisible(self.editor.image is not None)

    def shutdown(self) -> None:
        if self.task is not None:
            self.task.cancel()
        self._finish_capture()
        self.editor.clear()
        self._sync()


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    raise SystemExit(
        run_page(CapturePage, StandaloneContext("captura_tela"), title="Print com anotações")
    )
