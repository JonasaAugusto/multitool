"""Tela do painel de status. Requisições só acontecem quando o usuário clica em verificar."""

from __future__ import annotations

import logging
import time
from typing import Any

from PySide6.QtWidgets import QFormLayout, QLineEdit, QPlainTextEdit, QVBoxLayout, QWidget

from featherbox_kit.data import MemoryData
from featherbox_kit.files import FileError
from featherbox_kit.qt.widgets import (
    Card,
    EmptyState,
    StatusLabel,
    ToolPage,
    button,
    dialogs,
    muted,
    row,
)

from . import logic

_COLLECTION = "projetos"
_log = logging.getLogger(__name__)


class ProjectCard(Card):
    def __init__(self, project: logic.Project, results: dict[str, logic.CheckResult], busy: bool):
        super().__init__(project.name)
        self.summary = StatusLabel()
        level, text = logic.summarize([results.get(e.url) for e in project.endpoints])
        self.summary.show_message(text, level)
        self.body.addWidget(self.summary)
        self.lines: list[StatusLabel] = []
        for endpoint in project.endpoints:
            line = StatusLabel()
            line.show_message(*_describe(endpoint, results.get(endpoint.url)))
            self.body.addWidget(line)
            self.lines.append(line)
        self.check_button = button("Verificar", icon="refresh")
        self.check_button.setEnabled(not busy and bool(project.endpoints))
        self.edit_button = button("Editar")
        self.delete_button = button("Excluir", "danger")
        self.body.addLayout(row(self.check_button, self.edit_button, self.delete_button))


def _describe(endpoint: logic.Endpoint, result: logic.CheckResult | None) -> tuple[str, str]:
    name = f"{endpoint.label} — {endpoint.url}" if endpoint.label else endpoint.url
    if result is None:
        return f"{name}\n    não verificado", ""
    parts = [result.detail]
    if result.latency_ms is not None:
        parts.append(f"{result.latency_ms} ms")
    parts.append("às " + time.strftime("%H:%M:%S", time.localtime(result.at)))
    mark = "✓" if result.ok else "✗"
    return f"{name}\n    {mark} {' · '.join(parts)}", "ok" if result.ok else "error"


class PainelStatusPage(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.results: dict[str, logic.CheckResult] = {}
        self.transport = None  # substituído nos testes
        self.editing: str | None = None
        self.cards: dict[str, ProjectCard] = {}
        self._task: Any = None
        self._busy = False

        control = Card()
        self.overview = StatusLabel()
        control.body.addWidget(self.overview)
        self.check_button = button("Verificar tudo", "primary", "refresh")
        self.check_button.clicked.connect(lambda: self.check())
        control.body.addLayout(row(self.check_button))
        notice = "As requisições só saem quando você clica em verificar."
        if not isinstance(ctx.data, MemoryData):  # só o Featherbox tem as outras ferramentas
            notice += " Para manter um serviço acordado de tempos em tempos, "
            notice += "use a ferramenta Ping / Uptime."
        control.body.addWidget(muted(notice))
        self.body.addWidget(control)

        holder = QWidget()
        self.projects_layout = QVBoxLayout(holder)
        self.projects_layout.setContentsMargins(0, 0, 0, 0)
        self.projects_layout.setSpacing(12)
        self.body.addWidget(holder)
        self.empty = EmptyState(
            "eye", "Nenhum projeto cadastrado", "Cadastre o primeiro no formulário abaixo."
        )
        self.body.addWidget(self.empty)

        self.form_card = Card("Projeto")
        form = QFormLayout()
        self.name = QLineEdit()
        self.name.setMaxLength(logic.MAX_NAME)
        self.name.setPlaceholderText("Nome do projeto")
        self.endpoints = QPlainTextEdit()
        self.endpoints.setPlaceholderText(
            "Um endereço por linha, com rótulo opcional:\n"
            "API | https://api.exemplo.com/saude\nhttps://exemplo.com"
        )
        self.endpoints.setTabChangesFocus(True)
        self.endpoints.setFixedHeight(100)
        form.addRow("Nome", self.name)
        form.addRow("Endereços", self.endpoints)
        self.form_card.body.addLayout(form)
        self.save_button = button("Adicionar projeto", "primary", "save")
        self.save_button.clicked.connect(self.save_project)
        self.cancel_button = button("Cancelar edição")
        self.cancel_button.clicked.connect(self.reset_form)
        self.form_card.body.addLayout(row(self.save_button, self.cancel_button))
        self.status = StatusLabel()
        self.form_card.body.addWidget(self.status)
        self.body.addWidget(self.form_card)
        self.body.addStretch(1)

        self.reset_form()
        self.refresh()

    def on_show(self) -> None:
        self.refresh()

    def shutdown(self) -> None:
        if self._task is not None:
            self._task.cancel()

    # -- cadastro -----------------------------------------------------------
    def projects(self) -> list[tuple[str, logic.Project]]:
        loaded = (
            (item_id, logic.project_from_dict(value))
            for item_id, value in self.ctx.data.items(_COLLECTION)
        )
        return [(item_id, project) for item_id, project in loaded if project is not None]

    def save_project(self) -> None:
        try:
            project = logic.make_project(self.name.text(), self.endpoints.toPlainText())
        except logic.ProjectError as error:
            self.status.show_message(str(error), "error")
            return
        try:
            if self.editing is None:
                self.ctx.data.add(_COLLECTION, project.to_dict())
            else:
                self.ctx.data.put(_COLLECTION, self.editing, project.to_dict())
        except FileError as error:  # só com o arquivo de --dados; mantém o que foi digitado
            self.status.show_message(str(error), "error")
            return
        self.ctx.confirm_change()
        self.reset_form()
        self.status.show_message("Projeto salvo.", "ok")
        self.refresh()

    def _project(self, item_id: str) -> logic.Project | None:
        try:
            return logic.project_from_dict(self.ctx.data.item(_COLLECTION, item_id))
        except FileError as error:
            self.status.show_message(str(error), "error")
            return None

    def edit(self, item_id: str) -> None:
        project = self._project(item_id)
        if project is None:
            return
        self.editing = item_id
        self.name.setText(project.name)
        self.endpoints.setPlainText(logic.format_endpoints(project))
        self.save_button.setText("Salvar alterações")
        self.cancel_button.show()
        self.status.show_message(f"Editando “{project.name}”.")
        self.name.setFocus()

    def reset_form(self) -> None:
        self.editing = None
        self.name.clear()
        self.endpoints.clear()
        self.save_button.setText("Adicionar projeto")
        self.cancel_button.hide()
        self.status.clear()

    def delete(self, item_id: str) -> None:
        project = self._project(item_id)
        if project is None or not dialogs.confirm(
            self, "Excluir projeto", f"Excluir “{project.name}” do painel?", "Excluir"
        ):
            return
        try:
            self.ctx.data.remove(_COLLECTION, item_id)
        except FileError as error:
            self.status.show_message(str(error), "error")
            return
        self.ctx.confirm_change()
        if self.editing == item_id:
            self.reset_form()
        self.refresh()

    # -- verificação --------------------------------------------------------
    def check(self, item_id: str | None = None) -> None:
        if self._busy:
            return
        try:
            projects = self.projects()
        except FileError as error:
            self.overview.show_message(str(error), "error")
            return
        urls = [
            endpoint.url
            for current, project in projects
            if item_id in (None, current)
            for endpoint in project.endpoints
        ]
        if not urls:
            self.overview.show_message("Cadastre um projeto primeiro.", "warn")
            return
        self._busy = True
        self.refresh()
        self._task = self.ctx.run_async(
            logic.check_all(urls, transport=self.transport), self._checked, self._failed
        )

    def _checked(self, results: dict[str, logic.CheckResult]) -> None:
        self._busy = False
        self._task = None
        self.results.update(results)
        self.refresh()

    def _failed(self, error: Exception) -> None:
        self._busy = False
        self._task = None
        _log.error("Falha ao verificar projetos: %s", type(error).__name__)
        self.refresh()
        self.overview.show_message("Falha inesperada ao verificar.", "error")

    def refresh(self) -> None:
        try:
            projects = self.projects()
        except FileError as error:  # mantém os cartões já mostrados
            self.check_button.setEnabled(bool(self.cards) and not self._busy)
            self.overview.show_message(str(error), "error")
            return
        for card in self.cards.values():
            self.projects_layout.removeWidget(card)
            card.hide()
            card.deleteLater()
        self.cards = {}
        for item_id, project in projects:
            card = ProjectCard(project, self.results, self._busy)
            card.check_button.clicked.connect(lambda _=False, i=item_id: self.check(i))
            card.edit_button.clicked.connect(lambda _=False, i=item_id: self.edit(i))
            card.delete_button.clicked.connect(lambda _=False, i=item_id: self.delete(i))
            self.projects_layout.addWidget(card)
            self.cards[item_id] = card
        self.empty.setVisible(not projects)
        self.check_button.setEnabled(bool(projects) and not self._busy)
        self._update_overview([p for _, p in projects])

    def _update_overview(self, projects: list[logic.Project]) -> None:
        if self._busy:
            self.overview.show_message("Verificando… serviços adormecidos podem demorar.", "busy")
            return
        if not projects:
            self.overview.clear()
            return
        levels = [
            logic.summarize([self.results.get(e.url) for e in p.endpoints])[0] for p in projects
        ]
        up = levels.count("ok")
        trouble = sum(level in ("error", "warn") for level in levels)
        pending = len(levels) - up - trouble
        text = f"{len(projects)} projeto(s): {up} no ar, {trouble} com problema"
        if pending:
            text += f", {pending} sem verificação completa"
        self.overview.show_message(text, "error" if trouble else "ok" if up == len(levels) else "")


if __name__ == "__main__":
    import argparse

    from featherbox_kit.data import JsonData
    from featherbox_kit.qt.host import StandaloneContext, run_page

    parser = argparse.ArgumentParser(description="Abre o painel de status em uma janela própria.")
    parser.add_argument(
        "--dados",
        metavar="ARQUIVO.json",
        help="guarda os projetos neste arquivo, que NÃO é cifrado; sem ele, somem ao fechar",
    )
    path = parser.parse_args().dados
    context = StandaloneContext("painel_status", data=JsonData(path) if path else None)
    raise SystemExit(run_page(PainelStatusPage, context, title="Painel de status"))
