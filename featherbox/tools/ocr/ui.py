"""Tela do extrator de texto."""

from __future__ import annotations

import asyncio
import threading
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QTimer
from PySide6.QtGui import QGuiApplication, QImage
from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QPlainTextEdit, QProgressBar

from featherbox_kit.qt.dialogs import confirm
from featherbox_kit.qt.widgets import (
    Card,
    FileDropArea,
    StatusLabel,
    ToolPage,
    button,
    muted,
    row,
)

from . import improve, logic
from .improve_ui import ImproveCard, SaveOnDemand

_LAYOUTS = (("linhas", "Manter as linhas da imagem"), ("paragrafos", "Unir em parágrafos"))
_FORMATS = (("txt", "Texto (.txt)"), ("json", "JSON com posições (.json)"))


def _combo(options) -> QComboBox:
    combo = QComboBox()
    for value, label in options:
        combo.addItem(label, value)
    return combo


class OcrPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.sources: list[Path] = []
        self.pasted: QImage | None = None
        self.documents: list[logic.Document] = []
        self.stem = "texto"
        self.edited = False  # mudou depois do último arquivo preparado
        self._recognized = ""  # o texto do OCR, como a caixa o devolve
        self._layout_index = 0
        self.task: asyncio.Task | None = None
        self._cancel = threading.Event()
        self._status = logic.Status()

        entry = Card("Imagem")
        self.drop = FileDropArea(
            "Arraste imagens aqui ou clique para escolher", logic.EXTENSIONS, multiple=True
        )
        self.drop.files_selected.connect(self.set_sources)
        entry.body.addWidget(self.drop)
        self.paste_button = button("Colar imagem copiada")
        self.paste_button.clicked.connect(self.paste)
        entry.body.addLayout(row(self.paste_button))
        self.source_label = muted("Nenhuma imagem escolhida.")
        entry.body.addWidget(self.source_label)
        form = QFormLayout()
        self.layout_mode = _combo(_LAYOUTS)
        self.format = _combo(_FORMATS)
        self.rotate = QCheckBox("Corrigir imagens deitadas ou de cabeça para baixo")
        self.rotate.setChecked(True)
        form.addRow("Disposição", self.layout_mode)
        form.addRow("Arquivo", self.format)
        form.addRow("", self.rotate)
        entry.body.addLayout(form)
        self.layout_mode.currentIndexChanged.connect(self._layout_changed)
        self.format.currentIndexChanged.connect(lambda _: self._publish())
        self.run_button = button("Extrair texto", "primary", "text")
        self.run_button.clicked.connect(self.start)
        self.cancel_button = button("Cancelar", icon="stop")
        self.cancel_button.clicked.connect(self.cancel)
        entry.body.addLayout(row(self.run_button, self.cancel_button))
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.hide()
        entry.body.addWidget(self.bar)
        self.status = StatusLabel()
        entry.body.addWidget(self.status)
        self.body.addWidget(entry)

        output = Card("Texto")
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("O texto reconhecido aparece aqui e pode ser corrigido.")
        self.text.setMinimumHeight(260)
        self.text.textChanged.connect(self._text_edited)
        output.body.addWidget(self.text)
        self.copy_button = button("Copiar texto")
        self.copy_button.clicked.connect(self.copy)
        self.original_button = button("Voltar ao texto reconhecido")
        self.original_button.clicked.connect(self.restore_original)
        self.save_button = SaveOnDemand(ctx, self._apply_edits)
        self.save_button.saved.connect(self._saved)
        output.body.addLayout(row(self.copy_button, self.save_button, self.original_button))
        output.body.addWidget(muted(ctx.unsaved_note))
        self.body.addWidget(output)
        self.improve = ImproveCard(ctx, self.text, lambda: self.stem)
        self.improve.applied.connect(self._replace_text)
        self.body.addWidget(self.improve)
        self.body.addStretch(1)

        self._timer = QTimer(self)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self._poll)
        self._update_buttons()

    def apply_params(self, params: dict[str, Any]) -> None:
        for key, combo in (("formato", self.format), ("disposicao", self.layout_mode)):
            index = combo.findData(params.get(key))
            if index >= 0:
                combo.setCurrentIndex(index)

    # -- entrada ------------------------------------------------------------
    def set_sources(self, paths: list[Path]) -> None:
        if self._busy():
            return
        self.improve.ai.withdraw()
        self.sources, self.pasted = [Path(p) for p in paths], None
        names = ", ".join(s.name for s in self.sources[:6])
        if len(self.sources) > 6:
            names += f" e mais {len(self.sources) - 6}"
        self.source_label.setText(names or "Nenhuma imagem escolhida.")
        self.status.clear()
        self._update_buttons()

    def paste(self) -> None:
        if self._busy():
            return
        image = QGuiApplication.clipboard().image()
        if image.isNull():
            self.status.show_message("Não há imagem na área de transferência.", "warn")
            return
        self.improve.ai.withdraw()
        self.sources, self.pasted = [], image
        self.source_label.setText(f"Imagem colada ({image.width()} x {image.height()} px)")
        self.status.clear()
        self._update_buttons()

    # -- execução -------------------------------------------------------------
    def _busy(self) -> bool:
        return self.task is not None and not self.task.done()

    def _update_buttons(self) -> None:
        busy = self._busy()
        self.run_button.setEnabled(bool(self.sources or self.pasted) and not busy)
        self.cancel_button.setVisible(busy)
        self.copy_button.setEnabled(bool(self.text.toPlainText()))
        self.original_button.setEnabled(self.corrected)
        for widget in (self.drop, self.paste_button, self.rotate):
            widget.setEnabled(not busy)

    def start(self) -> None:
        if self._busy():
            return
        if not (self.sources or self.pasted):
            self.status.show_message("Escolha ou cole uma imagem.", "warn")
            return
        if self.sources:
            try:
                logic.validate(self.sources)
            except (logic.OcrError, OSError) as error:
                self.status.show_message(str(error), "error")
                return
        if not self._may_discard("Extrair de novo"):
            return
        self._apply_edits()  # o texto anterior fica guardado como foi corrigido
        self.stem = (
            self.sources[0].stem if self.sources else f"colado-{time.strftime('%Y%m%d-%H%M%S')}"
        )
        self._cancel = threading.Event()
        self._status = logic.Status("Preparando…")
        # O resultado anterior não salvo continua na Lixeira.
        self.save_button.set_artifact(None)
        self.documents = []
        self._recognized = ""
        self.improve.reset()
        self._set_text("")
        self.bar.setValue(0)
        self.bar.show()
        self.status.show_message("Preparando…", "busy")
        self.ctx.set_signal("busy", "Lendo imagens")
        self.task = self.ctx.run_async(
            self._extract(
                list(self.sources),
                None if self.sources else self.pasted,
                self.rotate.isChecked(),
                self._status,
                self._cancel,
            ),
            self._done,
            self._failed,
        )
        self._timer.start()
        self._update_buttons()

    async def _extract(self, sources, pasted, rotate, status, cancel):
        with self.ctx.files.temp_dir() as folder:
            if pasted is not None:
                image = folder / "imagem-colada.png"
                if not pasted.save(str(image), "PNG"):
                    raise logic.OcrError("Não foi possível ler a imagem copiada.")
                sources = [image]
            return await asyncio.to_thread(
                logic.extract, sources, auto_rotate=rotate, status=status, cancel=cancel
            )

    def cancel(self) -> None:
        self._cancel.set()
        self.status.show_message("Cancelando…", "busy")

    def _poll(self) -> None:
        if not self._busy():
            self._timer.stop()
            return
        if not self._cancel.is_set():
            self.bar.setValue(int(self._status.fraction * 1000))
            self.status.show_message(self._status.stage, "busy")

    def _end(self) -> None:
        self.task = None
        self._timer.stop()
        self.bar.hide()
        self.ctx.clear_signal()
        self._update_buttons()

    def _failed(self, error: Exception) -> None:
        self._end()
        if isinstance(error, logic.Cancelled):
            self.status.show_message("Cancelado.")
        else:
            self.status.show_message(str(error), "error")

    def _done(self, documents: list[logic.Document]) -> None:
        self._end()
        self.documents = documents
        found, doubtful = logic.statistics(documents)
        failures = sum(bool(d.error) for d in documents)
        if not found:
            problem = documents[0].error if failures == len(documents) else ""
            self.documents = []
            self.status.show_message(problem or "Nenhum texto foi encontrado.", "warn")
            return
        self._rebuild()
        parts = [f"{found} trecho(s) reconhecido(s)."]
        if doubtful:
            parts.append(f"{doubtful} com baixa confiança: revise.")
        if failures:
            parts.append(f"{failures} arquivo(s) não puderam ser lidos.")
        turned = sorted({p.rotation for d in documents for p in d.pages if p.rotation})
        if turned:
            parts.append(f"Imagem girada em {', '.join(map(str, turned))}° para leitura.")
        parts.append("Ainda não salvo.")
        self.status.show_message(" ".join(parts), "warn" if failures else "ok")

    # -- resultado ---------------------------------------------------------------
    @property
    def corrected(self) -> bool:
        """Se o texto na tela já não é o que o OCR leu."""
        return bool(self.documents) and self.text.toPlainText() != self._recognized

    def _may_discard(self, action: str) -> bool:
        kept = not self.corrected or confirm(
            self,
            "Descartar as correções?",
            "O texto foi corrigido na tela, e isto o troca pelo texto lido da imagem. Para guardar "
            "as correções, cancele e salve ou copie o texto antes.",
            action,
        )
        return kept and self.improve.may_forget()

    def _saved(self, path: Path) -> None:
        self.improve.text_saved()
        self.status.show_message(f"Salvo em {path}", "ok")

    def _set_text(self, value: str) -> None:
        self.text.blockSignals(True)
        self.text.setPlainText(value)
        self.text.blockSignals(False)
        self.edited = False
        self._text_changed()

    def _text_edited(self) -> None:
        self.edited = True
        self._text_changed()

    def _replace_text(self, value: str) -> None:
        """Mudanças aceitas pelo usuário: contam como correção feita na tela."""
        self.text.setPlainText(value)

    def _text_changed(self) -> None:
        self.copy_button.setEnabled(bool(self.text.toPlainText()))
        self.original_button.setEnabled(self.corrected)

    def _layout_changed(self, index: int) -> None:
        if not self._may_discard("Trocar a disposição"):
            self.layout_mode.blockSignals(True)
            self.layout_mode.setCurrentIndex(self._layout_index)
            self.layout_mode.blockSignals(False)
            return
        self._layout_index = index
        self._rebuild()

    def restore_original(self) -> None:
        if self._may_discard("Voltar ao texto reconhecido"):
            self._rebuild()

    def _rebuild(self) -> None:
        """Refaz o texto a partir do reconhecimento (descarta correções manuais)."""
        if not self.documents:
            return
        self.improve.reset()
        self._set_text(logic.to_text(self.documents, self.layout_mode.currentData()))
        self._recognized = self.text.toPlainText()
        self.original_button.setEnabled(False)
        self._publish()

    def _publish(self) -> None:
        if not self.documents:
            return
        fmt = self.format.currentData()
        note, content = self._partial_note(), self.text.toPlainText()
        if fmt == "json":
            recognized = logic.to_json(self.documents)
            if self.corrected:
                content = improve.corrected_json(recognized, content, note)
            else:
                content = recognized
        elif note:
            content = f"{note}\n\n{content}"
        self.save_button.discard_pending()
        stem = f"{self.stem}-parcial" if note else self.stem
        artifact = self.ctx.files.create(f"{stem}.{fmt}", content.encode("utf-8"))
        self.save_button.set_artifact(artifact)
        self.edited = False

    def _apply_edits(self) -> None:
        if self.edited and self.documents:
            self._publish()

    def copy(self) -> None:
        text = self.text.toPlainText()
        if note := self._partial_note():
            QGuiApplication.clipboard().setText(f"{note}\n\n{text}")
            self.status.show_message(
                "Texto copiado, com o aviso de que a correção está incompleta.", "warn"
            )
            return
        QGuiApplication.clipboard().setText(text)
        self.status.show_message("Texto copiado.", "ok")

    def _partial_note(self) -> str:
        """Aviso que acompanha o texto se a correção aplicada nele não cobriu tudo."""
        return self.improve.note if self.corrected else ""

    def on_show(self) -> None:
        self._update_buttons()

    def shutdown(self) -> None:
        self._cancel.set()
        self._timer.stop()
        self.improve.shutdown()


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    from .cli import deepseek_client

    context = StandaloneContext("ocr", ai=deepseek_client())
    raise SystemExit(run_page(OcrPage, context, title="Extrator de texto (OCR)"))
