"""Modal de aprovação: mostra o aviso do revisor e o comando exato antes de qualquer execução."""

from __future__ import annotations

from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QCheckBox, QDialog, QPlainTextEdit, QVBoxLayout

from featherbox_kit.qt.widgets import StatusLabel, button, heading, muted, row, subtitle

from . import logic
from .runner import ExecutionPlan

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
        self.resize(700, 660)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(8)
        layout.addWidget(heading(f"Executar “{title}”?" if title else "Executar comando?"))

        review = outcome.review
        # O texto avaliado é o mesmo que será executado.
        assessment = logic.assess(plan.shell, plan.command, outcome)
        self.banner = StatusLabel()
        layout.addWidget(self.banner)
        level = "error" if review is None else _RISK_LEVELS[assessment.risk]
        if level == "ok" and assessment.needs_confirmation:
            level = "warn"
        self.banner.show_message(f"⚠ {logic.risk_headline(outcome, assessment)}", level)

        layout.addWidget(subtitle("Verificação local"))
        self.local_check = read_only_text("\n".join(logic.local_check_lines(assessment)))
        self.local_check.setMaximumHeight(90)
        layout.addWidget(self.local_check)

        self.details = None
        if review is not None:
            layout.addWidget(subtitle(f"Avaliação da IA: {logic.RISK_LABELS[review.risk].lower()}"))
            text = review.summary
            if review.reasons:
                text += "\n\n" + "\n".join(f"• {reason}" for reason in review.reasons)
            self.details = read_only_text(text)
            self.details.setMaximumHeight(130)
            layout.addWidget(self.details)
        if outcome.withheld:
            hidden = "; ".join(outcome.withheld)
            layout.addWidget(muted(f"A IA não viu estes trechos do comando: {hidden}."))
        layout.addWidget(
            muted(
                "A verificação local e a IA podem errar e não garantem que o comando é seguro. "
                "A decisão é sua."
            )
        )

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

        self.acknowledge = None
        if assessment.needs_confirmation:
            if review is None:
                confirmation = "Li o comando e quero executar sem revisão"
            elif assessment.risk == "alto":
                confirmation = "Li o comando e quero executar mesmo com risco alto"
            else:
                confirmation = "Li o comando e quero executar mesmo sem avaliação completa"
            self.acknowledge = QCheckBox(confirmation)
            layout.addWidget(self.acknowledge)

        self.deny = button("Negar")
        self.approve = button(
            "Aprovar e executar", "danger" if assessment.needs_confirmation else "primary"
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

    def showEvent(self, event) -> None:
        # Os avisos quebram linha: sem isto, a caixa do comando ficaria coberta pelo texto abaixo.
        needed = self.layout().minimumHeightForWidth(self.width())
        self.resize(self.width(), max(self.height(), needed))
        super().showEvent(event)
