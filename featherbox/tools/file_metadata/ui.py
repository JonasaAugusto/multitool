"""Tela do extrator de metadados."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QHeaderView,
    QLineEdit,
    QTreeWidget,
    QTreeWidgetItem,
)

from featherbox_kit.qt.widgets import (
    Card,
    FileDropArea,
    SaveButton,
    StatusLabel,
    ToolPage,
    button,
    muted,
    plain_tip,
    row,
)

from . import logic

MAX_FILES = 200


def _read(paths: list[Path], password: str) -> tuple[list[logic.Report], list[str]]:
    reports: list[logic.Report] = []
    errors: list[str] = []
    for path in paths:
        try:
            reports.append(logic.extract(path, password))
        except logic.MetadataError as error:
            errors.append(f"{path.name}: {error}")
    return reports, errors


class MetadataPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.task: asyncio.Task | None = None
        self.paths: list[Path] = []
        self.reports: list[logic.Report] = []

        source = Card("Arquivos")
        self.drop = FileDropArea(
            "Arraste fotos, PDFs ou áudios aqui, ou clique para escolher",
            extensions=logic.SUPPORTED_TYPES,
            multiple=True,
        )
        self.drop.files_selected.connect(self.load)
        source.body.addWidget(self.drop)
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("Senha (só para PDF protegido)")
        self.password.returnPressed.connect(lambda: self.load(self.paths))
        self.reload = button("Ler novamente", icon="refresh")
        self.reload.setEnabled(False)
        self.reload.clicked.connect(lambda: self.load(self.paths))
        source.body.addLayout(row(self.password, self.reload, stretch=False))
        self.status = StatusLabel()
        source.body.addWidget(self.status)
        self.warning = StatusLabel()
        source.body.addWidget(self.warning)
        self.body.addWidget(source)

        result = Card("Metadados")
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Campo", "Valor"])
        self.tree.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        self.tree.setColumnWidth(0, 320)
        self.tree.setMinimumHeight(380)
        result.body.addWidget(self.tree)
        self.copy = button("Copiar como texto")
        self.copy.clicked.connect(self.copy_text)
        self.export = button("Gerar JSON")
        self.export.clicked.connect(self.export_json)
        self.save = SaveButton(ctx)
        self.save.saved.connect(lambda path: self.status.show_message(f"Salvo em {path}", "ok"))
        result.body.addLayout(row(self.copy, self.export, self.save))
        result.body.addWidget(muted("Os arquivos originais nunca são alterados."))
        self.body.addWidget(result, 1)
        self._set_reports([])

    def load(self, paths: list[Path]) -> None:
        if not paths:
            return
        if len(paths) > MAX_FILES:
            self.status.show_message(f"Escolha no máximo {MAX_FILES} arquivos por vez.", "error")
            return
        self.paths = [Path(p) for p in paths]
        password = self.password.text()
        self._set_reports([])
        self.warning.clear()
        self.drop.setEnabled(False)
        self.reload.setEnabled(False)
        self.status.show_message("Lendo…", "busy")
        self.task = self.ctx.run_async(
            asyncio.to_thread(_read, self.paths, password), self._done, self._failed
        )

    def _done(self, result: tuple[list[logic.Report], list[str]]) -> None:
        reports, errors = result
        self.drop.setEnabled(True)
        self.reload.setEnabled(True)
        self._set_reports(reports)
        if errors:
            self.status.show_message("\n".join(errors[:10]), "error")
        else:
            self.status.show_message(f"{len(reports)} arquivo(s) lido(s).", "ok")
        notes = [f"{r.name}: {warning}" for r in reports for warning in r.warnings]
        if notes:
            self.warning.show_message("\n".join(notes[:10]), "warn")

    def _failed(self, error: Exception) -> None:
        self.drop.setEnabled(True)
        self.reload.setEnabled(True)
        self.status.show_message("Falha ao ler os arquivos.", "error")

    def _set_reports(self, reports: list[logic.Report]) -> None:
        self.reports = reports
        self.tree.clear()
        for report in reports:
            top = QTreeWidgetItem([report.name, ""])
            self.tree.addTopLevelItem(top)
            top.setExpanded(True)
            for section in report.sections:
                group = QTreeWidgetItem([section.title, ""])
                top.addChild(group)
                group.setExpanded(True)
                for name, value in section.items:
                    item = QTreeWidgetItem([name, value.replace("\n", " ")])
                    item.setToolTip(1, plain_tip(value))
                    group.addChild(item)
        self.copy.setEnabled(bool(reports))
        self.export.setEnabled(bool(reports))
        self.save.set_artifact(None)

    def copy_text(self) -> None:
        QApplication.clipboard().setText(logic.as_text(self.reports))
        self.status.show_message("Copiado para a área de transferência.", "ok")

    def export_json(self) -> None:
        if not self.reports:
            return
        name = f"metadados-{time.strftime('%Y%m%d-%H%M%S')}.json"
        self.save.set_artifact(self.ctx.files.create(name, logic.export_json(self.reports)))
        self.status.show_message("JSON gerado (ainda não salvo).")


if __name__ == "__main__":
    from featherbox_kit.qt.host import StandaloneContext, run_page

    raise SystemExit(
        run_page(MetadataPage, StandaloneContext("file_metadata"), title="Extrator de metadados")
    )
