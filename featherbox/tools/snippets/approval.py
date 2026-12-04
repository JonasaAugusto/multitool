"""Modal de aprovação: mostra o aviso do revisor e o comando exato antes de qualquer execução."""

from __future__ import annotations

from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QCheckBox, QDialog, QPlainTextEdit, QVBoxLayout

from featherbox.tools.snippets import logic
from featherbox.tools.snippets.runner import ExecutionPlan
from featherbox.ui.api import StatusLabel, button, heading, muted, row, subtitle

_RISK_LEVELS = {"baixo": "ok", "medio": "warn", "alto": "error"}


def read_only_text(text: str, monospace: bool = False) -> QPlainTextEdit:
    box = QPlainTextEdit()
    box.setReadOnly(True)
    if monospace:
        box.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
    box.setPlainText(text)
    return box


class ApprovalDialog(QDialog):
    """accept() só acontece pelo botão de aprovar. Enter, Esc e fechar a janela negam."""

    def __init__(
        self, title: str, plan: ExecutionPlan, outcome: logic.ReviewOutcome, parent=None
    ) -> None:
        super().__init__(parent)
        self.plan = plan
        self.setWindowTitle("Aprovar execução")
        self.setModal(True)
        self.resize(700, 600)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(8)
        layout.addWidget(heading(f"Executar “{title}”?" if title else "Executar comando?"))

        review = outcome.review
        self.banner = StatusLabel()
        layout.addWidget(self.banner)
        if review is None:
            self.banner.show_message(
                f"⚠ NÃO HOUVE REVISÃO deste comando. {outcome.failure}".strip(), "error"
            )
            self.details = None
        else:
            self.banner.show_message(
                f"{logic.RISK_LABELS[review.risk]} (avaliação da IA)", _RISK_LEVELS[review.risk]
            )
            text = review.summary
            if review.reasons:
                text += "\n\n" + "\n".join(f"• {reason}" for reason in review.reasons)
            self.details = read_only_text(text)
            self.details.setMaximumHeight(160)
            layout.addWidget(self.details)
            layout.addWidget(muted("O aviso é gerado por IA e pode errar. A decisão é sua."))

        layout.addWidget(subtitle("Comando exato que será executado"))
        lines = plan.command.count("\n") + 1
        layout.addWidget(
            muted(
                f"{logic.KIND_LABELS[plan.shell]} · {lines} linha(s) · "
                f"{len(plan.command)} caracteres (role para ver tudo)"
            )
        )
        self.command = read_only_text(plan.command, monospace=True)
        self.command.setMinimumHeight(140)
        layout.addWidget(self.command, 1)
        layout.addWidget(muted(f"Chamada: {plan.invocation}"))
        layout.addWidget(muted(f"Pasta de trabalho: {plan.cwd}"))

        needs_acknowledgement = review is None or review.risk == "alto"
        self.acknowledge = None
        if needs_acknowledgement:
            self.acknowledge = QCheckBox(
                "Li o comando e quero executar sem revisão"
                if review is None
                else "Li o comando e quero executar mesmo com risco alto"
            )
            layout.addWidget(self.acknowledge)

        self.deny = button("Negar")
        self.approve = button(
            "Aprovar e executar", "danger" if needs_acknowledgement else "primary"
        )
        self.approve.setAutoDefault(False)
        self.deny.setDefault(True)
        self.deny.clicked.connect(self.reject)
        self.approve.clicked.connect(self.accept)
        if self.acknowledge:
            self.approve.setEnabled(False)
            self.acknowledge.toggled.connect(self.approve.setEnabled)
        layout.addLayout(row(self.deny, self.approve))
        self.deny.setFocus()
