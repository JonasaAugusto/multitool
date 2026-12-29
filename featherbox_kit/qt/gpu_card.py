"""Cartão do complemento da placa de vídeo: o aviso, a instalação e a opção de usar."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QCheckBox

from .. import gpu
from . import dialogs
from .model_card import ModelCard, ModelOffer, Words
from .widgets import muted


class GpuCard(ModelCard):
    """Acelera um modelo de imagem. ``gain`` diz, em uma frase, o que muda nesta ferramenta.

    Nada é baixado sem o clique e sem a resposta ao aviso de privacidade e licença. Depois de
    instalado, a opção de usar nasce marcada: a pessoa acabou de pedir. ``chosen`` devolve a pasta
    do complemento, ou None para usar o processador. O complemento é um só para todas as
    ferramentas: chame ``refresh`` quando a tela aparecer.
    """

    words = Words(
        download="Baixar complemento",
        remove="Remover complemento",
        ready="Instalado e testado na placa de vídeo deste computador.",
        busy="Instalando o complemento.",
        missing="Não instalado: o trabalho é feito no processador.",
        done="Complemento instalado. A placa de vídeo passou no teste.",
        failed="Não foi possível instalar o complemento. Confira o espaço em disco.",
        ask_remove="Apagar o complemento? O trabalho volta a ser feito no processador.",
        ask_remove_shared=" Ele é o mesmo para todas as ferramentas que usam a placa de vídeo.",
        locked="O complemento está em uso. Espere o trabalho terminar e tente de novo.",
    )

    def __init__(self, ctx: Any, gain: str) -> None:
        models_dir = ctx.models_dir
        self.box = QCheckBox(gpu.LABEL)
        self.box.setAccessibleName(gpu.LABEL)
        self.box.setChecked(True)
        super().__init__(
            ctx,
            ModelOffer(
                "Placa de vídeo (opcional)",
                gpu.WHEEL.size,
                "MIT e termos da Microsoft",
                "pypi.org/project/onnxruntime-directml",
                shared=True,
            ),
            is_ready=lambda: gpu.locate(models_dir) is not None,
            partial_bytes=lambda: gpu.bytes_on_disk(models_dir),
            download=lambda progress, cancel: gpu.install(models_dir, progress, cancel),
            remove=lambda: gpu.remove(models_dir),
        )
        self.details.setText(
            f"{gain} Serve para placas NVIDIA, AMD e Intel com DirectX 12. O complemento é da "
            "Microsoft e pode enviar a ela dados sobre o uso; o aviso completo aparece antes de "
            "baixar. Suas imagens não são enviadas."
        )
        self.body.insertWidget(self.body.indexOf(self.details) + 1, self.box)
        self.problem = muted(gpu.unsupported())
        self.body.insertWidget(self.body.indexOf(self.details) + 1, self.problem)
        self.problem.setVisible(bool(self.problem.text()))
        self.download_button.setEnabled(not self.problem.text())
        self.refresh()

    def refresh(self) -> None:
        super().refresh()
        if self.box.parent() is not None:  # ainda sem lugar, abriria uma janela própria
            self.box.setVisible(self.ready)

    def start(self) -> None:
        if self._downloading or self._closed or gpu.unsupported():
            return
        title = "Baixar o complemento da placa de vídeo?"
        if dialogs.confirm(self, title, gpu.NOTICE, "Aceitar e baixar", "Agora não"):
            super().start()

    def allow(self, allowed: bool) -> None:
        """Desabilita enquanto um trabalho usa o complemento."""
        self.box.setEnabled(allowed)
        self.remove_button.setEnabled(allowed)

    def chosen(self) -> Path | None:
        return gpu.locate(self.ctx.models_dir) if self.box.isChecked() else None
