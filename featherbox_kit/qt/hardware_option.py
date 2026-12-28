"""Opção "codificar na placa de vídeo": nasce desligada e só fica disponível depois do teste."""

from __future__ import annotations

import asyncio
from typing import Any

from PySide6.QtWidgets import QCheckBox, QVBoxLayout, QWidget

from .. import h264
from ..programs import find_program
from .widgets import muted


class HardwareOption(QWidget):
    """Caixa de seleção e, embaixo, a explicação: o aviso do tamanho ou por que não está disponível.

    Chame ``check`` quando a opção passar a fazer sentido na tela: o teste roda uma vez, fora da
    thread da janela. ``chosen`` só é verdadeiro se a pessoa marcou e a placa passou no teste.
    """

    def __init__(self, ctx: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.hardware = h264.Hardware()
        self._asked = False
        self._allowed = True
        self.box = QCheckBox(h264.LABEL)
        self.box.setAccessibleName(h264.LABEL)
        self.box.setEnabled(False)
        self.note = muted(h264.CHECKING)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        layout.addWidget(self.box)
        layout.addWidget(self.note)

    def check(self) -> None:
        """Começa o teste da placa, se ainda não foi feito e a janela já está em execução."""
        if self._asked:
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        self._asked = True
        failed = h264.Hardware()  # um defeito no teste vale como "não funcionou"
        self.ctx.run_async(
            asyncio.to_thread(self._detect), self._show, lambda _: self._show(failed)
        )

    @staticmethod
    def _detect() -> h264.Hardware | None:
        ffmpeg = find_program("ffmpeg")
        return h264.detect(ffmpeg) if ffmpeg else None

    def _show(self, hardware: h264.Hardware | None) -> None:
        self.hardware = hardware or h264.Hardware()
        self.note.setText(h264.NO_FFMPEG if hardware is None else self.hardware.description)
        if hardware is None:
            self._asked = False  # o ffmpeg pode ser instalado com o app aberto
        self._refresh()

    def allow(self, allowed: bool) -> None:
        """Desabilita enquanto a opção não se aplica (trabalho em andamento, outro modo)."""
        self._allowed = allowed
        self._refresh()

    def _refresh(self) -> None:
        self.box.setEnabled(self._allowed and bool(self.hardware))

    def chosen(self) -> bool:
        return bool(self.hardware) and self.box.isChecked()
