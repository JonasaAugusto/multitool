"""Tela do conversor de dados."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from PySide6.QtGui import QFontDatabase, QGuiApplication, QTextCursor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QPlainTextEdit,
    QVBoxLayout,
)

from featherbox_kit.files import FileError, same_file
from featherbox_kit.processes import ProcessError
from featherbox_kit.qt import dialogs
from featherbox_kit.qt.widgets import (
    Card,
    FileDropArea,
    SaveButton,
    StatusLabel,
    ToolPage,
    button,
    muted,
    row,
)

from . import logic, worker

MAX_SHOWN = 1_000_000  # caracteres em cada caixa; além disso, o Qt demora a desenhar
_DELIMITERS = ((",", "Vírgula"), (";", "Ponto e vírgula"), ("tab", "Tabulação"), ("|", "Barra |"))
_CSV_HINT = (
    "O CSV é uma tabela: só linhas e colunas. Serve uma lista em que cada item vira uma linha: "
    '[{"nome": "Ana"}, {"nome": "Bia"}]. Já {"loja": {"nome": "Sol"}, "abertos": [1, 2]} '
    "não tem linhas que se repetem, e por isso não vira tabela."
)


def _combo(items: Iterable[tuple[Any, str]]) -> QComboBox:
    combo = QComboBox()
    for value, label in items:
        combo.addItem(label, value)
    return combo


def _editor(name: str, placeholder: str) -> QPlainTextEdit:
    editor = QPlainTextEdit()
    editor.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
    editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
    editor.setAccessibleName(name)
    editor.setPlaceholderText(placeholder)
    editor.setMinimumHeight(260)
    editor.setAcceptDrops(False)  # soltar um arquivo aqui escreveria só o endereço dele
    return editor


class _SaveButton(SaveButton):
    """Só cria a cópia temporária depois do destino escolhido: o arquivo pode ter senhas."""

    def __init__(self, page: DataPage) -> None:
        super().__init__(page.ctx)
        self.page = page

    def save(self) -> Path | None:
        page = self.page
        if not page.is_ready:
            return None
        name = f"{page.path.stem if page.path else 'dados'}.{page.result.target}"
        chosen = dialogs.ask_save_path(self, name)
        if not chosen or not page.is_ready:
            return None
        if page.path is not None and same_file(Path(chosen), page.path):
            message = "Esse é o arquivo original, que nunca é alterado."
            dialogs.error(self, "Escolha outro nome", message)
            return None
        artifact = None
        try:
            # Em bytes: o "\r\n" do CSV não muda.
            artifact = self.ctx.files.create(Path(chosen).name, page.result.text.encode())
            destination = self.ctx.files.save_to(artifact.id, chosen)
        except (OSError, FileError) as error:
            if artifact is not None:
                self.ctx.files.discard(artifact.id)
            dialogs.error(self, "Não foi possível salvar", str(error))
            return None
        self.saved.emit(destination)
        return destination


class DataPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.task: asyncio.Task | None = None
        self.result: logic.Conversion | None = None
        self._job: threading.Event | None = None  # a conversão em andamento; acionar cancela
        self._data: bytes | None = None  # o arquivo aberto, enquanto o texto não é editado
        self.path: Path | None = None

        self._build_input()
        self._build_changes()
        self.body.addStretch(1)
        self._sync_options()

    # -- montagem -----------------------------------------------------------
    def _build_input(self) -> None:
        card = Card("Converter")
        self.drop = FileDropArea("Arraste um arquivo aqui, clique para escolher ou cole o texto")
        self.drop.files_selected.connect(lambda paths: self.load(paths[0]))
        card.body.addWidget(self.drop)

        formats = [(fmt, fmt.upper()) for fmt in logic.FORMATS]
        self.source = _combo([(None, "Detectar"), *formats])
        self.target = _combo(formats)
        self.target.setCurrentIndex(self.target.findData("yaml"))
        self.source.setAccessibleName("Formato de origem")
        self.target.setAccessibleName("Formato de destino")
        card.body.addLayout(row(muted("De"), self.source, muted("Para"), self.target))
        self.csv_hint = muted(_CSV_HINT)
        card.body.addWidget(self.csv_hint)
        self._build_options(card)

        self.input = _editor("Entrada", "Cole aqui o conteúdo a converter")
        self.output = _editor("Resultado", "O resultado aparece aqui")
        self.output.setReadOnly(True)
        self.input_note, self.output_note = muted("Entrada"), muted("Resultado")
        sides = QHBoxLayout()
        for note, editor in ((self.input_note, self.input), (self.output_note, self.output)):
            column = QVBoxLayout()
            column.addWidget(note)
            column.addWidget(editor)
            sides.addLayout(column, 1)
        card.body.addLayout(sides)

        self.convert_button = button("Converter", "primary")
        self.convert_button.clicked.connect(self.convert)
        self.cancel_button = button("Cancelar")
        self.cancel_button.clicked.connect(self.cancel)
        self.cancel_button.setEnabled(False)
        card.body.addLayout(row(self.convert_button, self.cancel_button))
        self.status = StatusLabel()
        card.body.addWidget(self.status)
        self.body.addWidget(card)

        self.input.textChanged.connect(self._edited)
        for combo in (self.source, self.target):
            combo.currentIndexChanged.connect(self._sync_options)

    def _build_options(self, card: Card) -> None:
        self.duplicates = _combo(
            [("recusar", "Recusar o arquivo"), ("ultima", "Ficar com o último valor")]
        )
        self.types = QCheckBox("Reconhecer números e verdadeiro/falso")
        self.types.setToolTip("Desligado, tudo fica como texto, exatamente como está no arquivo.")
        self.read_delimiter = _combo([("auto", "Detectar"), *_DELIMITERS])
        self.write_delimiter = _combo(_DELIMITERS)
        self.nulls = _combo([("omitir", "Deixar de fora"), ("vazio", "Virar texto vazio")])
        self.options = QFormLayout()
        for label, widget in (
            ("Chave repetida", self.duplicates),
            ("Tipos", self.types),
            ("Separador da entrada", self.read_delimiter),
            ("Separador do resultado", self.write_delimiter),
            ("Campos sem valor (nulos)", self.nulls),
        ):
            self.options.addRow(label, widget)
            changed = widget.toggled if widget is self.types else widget.currentIndexChanged
            changed.connect(self._invalidate)
        card.body.addLayout(self.options)

    def _build_changes(self) -> None:
        self.changes = Card("O que muda")
        self.summary = StatusLabel()
        self.losses = StatusLabel()
        self.loss_note = muted(
            "Perda é informação que deixa de existir: converter de volta não a recupera."
        )
        self.warnings = StatusLabel()
        self.warning_note = muted("Aviso é mudança só na forma: o dado continua no resultado.")
        self.accept = QCheckBox("Aceito perder essas informações")
        self.accept.toggled.connect(self._sync_ready)
        self.save_button = _SaveButton(self)
        self.save_button.saved.connect(
            lambda path: self.status.show_message(f"Salvo em {path}", "ok")
        )
        self.copy_button = button("Copiar resultado")
        self.copy_button.clicked.connect(self.copy)
        self.place_note = muted("Em listas, a contagem começa em zero: [0] é o primeiro item.")
        for widget in (
            self.summary,
            self.losses,
            self.loss_note,
            self.accept,
            self.warnings,
            self.warning_note,
            self.place_note,
        ):
            self.changes.body.addWidget(widget)
        self.changes.body.addLayout(row(self.save_button, self.copy_button))
        self.body.addWidget(self.changes)
        self._sync_changes()

    def _sync_changes(self) -> None:
        """Mostra o que mudou no resultado atual. O aceite anterior nunca vale para ele."""
        result = self.result
        self.changes.setVisible(result is not None)
        self.accept.setChecked(False)
        notices = result.notices if result else ()
        losses = [logic.describe(notice) for notice in notices if notice.loss]
        others = [logic.describe(notice) for notice in notices if not notice.loss]
        if losses:
            self.summary.show_message("Parte da informação se perde nesta conversão.", "error")
        else:
            self.summary.show_message("Nenhuma perda encontrada.", "ok")
        self.losses.show_message("\n".join(losses), "error")
        self.warnings.show_message("\n".join(others), "warn")
        for widget in (self.loss_note, self.accept):
            widget.setVisible(bool(losses))
        self.warning_note.setVisible(bool(others))
        self.place_note.setVisible(any("[" in notice.path for notice in notices))
        self._sync_ready()

    @property
    def is_ready(self) -> bool:
        """Se o resultado pode sair daqui: sem perda, ou com a perda aceita."""
        result = self.result
        return result is not None and (not result.has_loss or self.accept.isChecked())

    def _sync_ready(self, *_: Any) -> None:
        for widget in (self.save_button, self.copy_button):
            widget.setEnabled(self.is_ready)

    def _sync_options(self, *_: Any) -> None:
        """Mostra só as opções que valem para os formatos escolhidos."""
        source, target = self.source.currentData(), self.target.currentData()
        for widget, visible in (
            (self.duplicates, source in (None, "json", "yaml")),
            (self.types, source in (None, "csv", "xml")),
            (self.read_delimiter, source == "csv"),
            (self.write_delimiter, target == "csv"),
            (self.nulls, target == "toml"),
        ):
            self.options.setRowVisible(widget, visible)
        self.csv_hint.setVisible(target == "csv")
        self._invalidate()

    def apply_params(self, params: dict[str, Any]) -> None:
        for combo, name in ((self.source, "de"), (self.target, "para")):
            if params.get(name) in logic.FORMATS:
                combo.setCurrentIndex(combo.findData(params[name]))

    # -- entrada ------------------------------------------------------------
    def load(self, path: Path) -> None:
        """Abre o arquivo. A conversão usa os bytes dele, e não o texto mostrado."""
        try:
            data = logic.read_file(path)
        except logic.DataError as error:
            self.status.show_message(str(error), "error")
            return
        except OSError as error:
            message = f"Não foi possível abrir o arquivo: {error.strerror or type(error).__name__}."
            self.status.show_message(message, "error")
            return
        is_utf16 = data.startswith((b"\xff\xfe", b"\xfe\xff"))
        encoding = "utf-16" if is_utf16 else "utf-8-sig"
        try:
            text, exact = data.decode(encoding), True
        except UnicodeDecodeError:  # outra codificação: a lógica lê, ou explica por que não
            text, exact = data.decode(encoding, errors="replace"), False
        self.path = path
        self.input.setPlainText(text[:MAX_SHOWN])
        self._data = data  # depois do setPlainText, que conta como edição
        # Editar só é possível se a caixa tiver exatamente o conteúdo do arquivo.
        same = exact and self._text() == text.replace("\r\n", "\n")
        self.input.setReadOnly(not same)
        note = f"Entrada: {path.name}"
        if len(text) > MAX_SHOWN:
            note += " (só o começo é mostrado; a conversão usa o arquivo inteiro)"
        elif not same:
            note += " (só leitura: a caixa não mostra este arquivo com exatidão)"
        self.input_note.setText(note)
        self.source.setCurrentIndex(max(0, self.source.findData(logic.guess_format(path.name))))
        self.status.clear()

    def _text(self) -> str:
        # toPlainText() trocaria o espaço não separável por um espaço comum.
        return self.input.document().toRawText().replace("\u2029", "\n")

    def _edited(self) -> None:
        self._data = None
        self._invalidate()

    # -- conversão ----------------------------------------------------------
    def convert(self) -> None:
        self._invalidate()
        data = self._text() if self._data is None else self._data
        if not data.strip():
            self.status.show_message("Abra um arquivo ou cole o conteúdo a converter.", "error")
            return
        task = worker.Task(
            data,
            self.source.currentData(),
            self.target.currentData(),
            logic.ReadOptions(
                self.duplicates.currentData(),
                self.types.isChecked(),
                self.read_delimiter.currentData(),
            ),
            logic.WriteOptions(
                delimiter=self.write_delimiter.currentData(), nulls=self.nulls.currentData()
            ),
        )
        job = self._job = threading.Event()
        self._set_busy(True)
        self.status.show_message("Convertendo e conferindo o resultado…", "busy")

        def done(result: logic.Conversion) -> None:
            if self._job is job:
                self._finish()
                self._show(result)

        def failed(error: Exception) -> None:
            if self._job is job:
                self._finish()
                self._show_error(error)

        self.task = self.ctx.run_async(asyncio.to_thread(worker.convert, task, job), done, failed)

    def cancel(self) -> None:
        if self._job is not None:
            self._invalidate()
            self.status.show_message("Conversão cancelada.")

    def _set_busy(self, busy: bool) -> None:
        self.convert_button.setEnabled(not busy)
        self.cancel_button.setEnabled(busy)

    def _finish(self) -> None:
        self._job = None
        self._set_busy(False)

    def _invalidate(self, *_: Any) -> None:
        """A entrada ou uma opção mudou: o resultado anterior não vale mais."""
        if self._job is not None:
            self._job.set()
            self._finish()
        elif self.result is None:
            return
        self.result = None
        self.output.clear()
        self.output_note.setText("Resultado")
        self.status.clear()
        self._sync_changes()

    def _show(self, result: logic.Conversion) -> None:
        self.result = result
        self.output.setPlainText(result.text[:MAX_SHOWN])
        note = f"Resultado: {result.target.upper()}, a partir de {result.source.upper()}"
        if len(result.text) > MAX_SHOWN:
            note += " (só o começo é mostrado; o arquivo salvo é completo)"
        self.output_note.setText(note)
        self._sync_changes()
        if result.has_loss:
            self.status.show_message("Convertido, mas com perda. Veja abaixo o que muda.", "warn")
        else:
            self.status.show_message("Convertido e conferido.", "ok")

    def copy(self) -> None:
        if self.is_ready:
            QGuiApplication.clipboard().setText(self.result.text)
            self.status.show_message("Resultado copiado.", "ok")

    def _show_error(self, error: Exception) -> None:
        if isinstance(error, logic.DataError):
            message = str(error)
            self._select_line(error.line)
        elif isinstance(error, ProcessError):
            message = str(error)
        else:
            message = f"Não foi possível converter ({type(error).__name__})."
        self.status.show_message(message, "error")

    def _select_line(self, line: int | None) -> None:
        block = self.input.document().findBlockByNumber((line or 0) - 1)
        if line is None or not block.isValid():  # sem posição, ou além do trecho mostrado
            return
        cursor = QTextCursor(block)
        cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
        self.input.setTextCursor(cursor)
        self.input.centerCursor()
        self.input.setFocus()

    def shutdown(self) -> None:
        if self._job is not None:
            self._job.set()
        if self.task is not None:
            self.task.cancel()


if __name__ == "__main__":  # python -m conversor_dados.ui, na pasta exportada
    from featherbox_kit.qt.host import StandaloneContext, run_page

    raise SystemExit(
        run_page(DataPage, StandaloneContext("conversor_dados"), title="Conversor de dados")
    )
