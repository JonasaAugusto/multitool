"""Terminal embutido: mostra a saída do comando aprovado. Não aceita digitação."""

from __future__ import annotations

from functools import partial

from PySide6.QtCore import QTimer, Signal
from PySide6.QtGui import QFontDatabase, QTextCursor
from PySide6.QtWidgets import QPlainTextEdit

from featherbox.core.staging import StagingError
from featherbox.tools.snippets.runner import CommandRun, ExecutionPlan
from featherbox.ui.api import Card, StatusLabel, button, muted, row

_POLL_MS = 100
_MAX_LINES = 5_000


def _abandon(ctx, live: set[CommandRun], *_: object) -> None:
    """A tela foi descartada (ex.: backup restaurado): não deixa comando órfão."""
    if live:
        for run in live:
            run.stop()
        live.clear()
        ctx.clear_signal()


class TerminalPanel(Card):
    running_changed = Signal(bool)

    def __init__(self, ctx, parent=None) -> None:
        super().__init__("Terminal", parent)
        self.ctx = ctx
        self.run: CommandRun | None = None
        self._live: set[CommandRun] = set()
        self.destroyed.connect(partial(_abandon, ctx, self._live))
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setMaximumBlockCount(_MAX_LINES)
        self.output.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.output.setMinimumHeight(220)
        self.body.addWidget(self.output)
        self.status = StatusLabel()
        self.body.addWidget(self.status)
        self.stop_button = button("Parar", "danger", "stop")
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self.stop)
        clear = button("Limpar")
        clear.clicked.connect(self.output.clear)
        self.body.addLayout(row(self.stop_button, clear))
        self.body.addWidget(
            muted(
                "O comando roda sem entrada de teclado: use opções que dispensem perguntas. "
                "Não há elevação de administrador. A saída não é salva."
            )
        )
        self.timer = QTimer(self)
        self.timer.setInterval(_POLL_MS)
        self.timer.timeout.connect(self.poll)

    @property
    def running(self) -> bool:
        return self.run is not None

    def start(self, plan: ExecutionPlan) -> bool:
        """Chame somente depois da aprovação do usuário."""
        if self.running:
            return False
        prompt = "PS>" if plan.shell == "powershell" else "cmd>"
        self._write(f"{prompt} {plan.command}\n")
        run = CommandRun(plan, self.ctx.files.temp_dir)
        try:
            run.start()
        except (OSError, StagingError) as error:
            self.status.show_message(f"Não foi possível iniciar: {error}", "error")
            return False
        self.run = run
        self._live.add(run)
        self.status.show_message("Executando…", "busy")
        self.stop_button.setEnabled(True)
        self.ctx.set_signal("busy", "Snippets: comando em execução")
        self.timer.start()
        self.running_changed.emit(True)
        return True

    def poll(self) -> None:
        if self.run is None:
            return
        finished = self.run.done  # antes do drain, para não perder o final da saída
        self._write(self.run.drain())
        if not finished:
            return
        if self.run.stopped:
            self.status.show_message("Interrompido.", "warn")
        elif self.run.exit_code == 0:
            self.status.show_message("Concluído (código 0).", "ok")
        else:
            self.status.show_message(f"Terminou com código {self.run.exit_code}.", "error")
        self._write("\n")
        self._release()

    def stop(self) -> None:
        if self.run is not None:
            self.run.stop()

    def shutdown(self) -> None:
        if self.run is not None:
            self.run.stop()
            self.run.wait(5)
            self._release()

    def _release(self) -> None:
        self.run = None
        self._live.clear()
        self.timer.stop()
        self.stop_button.setEnabled(False)
        self.ctx.clear_signal()
        self.running_changed.emit(False)

    def _write(self, text: str) -> None:
        if not text:
            return
        cursor = self.output.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(text)
        bar = self.output.verticalScrollBar()
        bar.setValue(bar.maximum())
