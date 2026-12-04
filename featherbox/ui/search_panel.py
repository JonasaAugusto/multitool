"""Parte da Home que age sobre a busca: abrir, perguntar à DeepSeek, planejar e cuidar do modelo.

Nada vai para a rede sem ação do usuário: a frase só é enviada por Enter, "Buscar" ou
"Planejar ferramenta", e o modelo local só é baixado pelo botão dele.
"""

from __future__ import annotations

import asyncio
from typing import Any

import shiboken6
from loguru import logger
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QPlainTextEdit, QVBoxLayout, QWidget

from featherbox.core.context import AppServices
from featherbox.core.search_model import DownloadCancelled, ModelError
from featherbox.core.smart_search import Analysis, Target
from featherbox.core.threads import run_in_daemon
from featherbox.ui import dialogs
from featherbox.ui.api import Card, StatusLabel, button, muted, row

_NO_KEY = "Sem chave da DeepSeek (veja Configurações)."


def _alive(widget: QWidget) -> bool:
    """A tela pode ter sido recriada (tema, backup) enquanto uma tarefa rodava."""
    return shiboken6.isValid(widget)


class SearchPanel(QWidget):
    open_requested = Signal(str, object)  # (id da ferramenta, parâmetros)

    def __init__(self, services: AppServices, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.app = services
        self.query = ""
        self._token = 0
        self._task: asyncio.Task | None = None
        self._again: tuple[str, str, dict[str, Any]] | None = None  # Enter repetido
        self._nothing_local = False
        self._no_tool = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.status = StatusLabel()
        layout.addWidget(self.status)
        self.plan_button = button("Planejar ferramenta", icon="sparkles")
        self.plan_button.setToolTip(
            "Gera uma mini-especificação para copiar. Com a chave da DeepSeek configurada, "
            "a frase é enviada à DeepSeek."
        )
        self.plan_button.clicked.connect(self.make_plan)
        self.cancel_button = button("Cancelar envio")
        self.cancel_button.clicked.connect(self.cancel_by_user)
        layout.addLayout(row(self.plan_button, self.cancel_button))
        self.plan_card = Card("Mini-spec da ferramenta")
        self.plan_text = QPlainTextEdit()
        self.plan_text.setAccessibleName("Mini-spec da ferramenta")
        self.plan_text.setMinimumHeight(220)
        self.plan_card.body.addWidget(self.plan_text)
        self.copy_button = button("Copiar", "primary")
        self.copy_button.clicked.connect(self.copy_plan)
        self.plan_card.body.addLayout(row(self.copy_button))
        layout.addWidget(self.plan_card)
        self.plan_card.hide()
        self._update_buttons()

    @property
    def busy(self) -> bool:
        return self._task is not None and not self._task.done()

    def _update_buttons(self) -> None:
        self.cancel_button.setVisible(self.busy)
        self.plan_button.setVisible(
            bool(self.query) and not self.busy and (self._nothing_local or self._no_tool)
        )

    def set_query(self, query: str) -> None:
        """A frase mudou: nada do que era sobre a frase anterior continua valendo."""
        if query == self.query:
            return
        self.cancel()
        self.query = query
        self._again = None
        self._no_tool = False
        self.status.clear()
        self.plan_card.hide()
        self.plan_text.clear()
        self._update_buttons()

    def set_nothing_local(self, nothing: bool) -> None:
        self._nothing_local = nothing
        self._update_buttons()

    def cancel(self) -> bool:
        self._token += 1
        task, self._task = self._task, None
        if task is None or task.done():
            return False
        task.cancel()
        self.status.clear()
        self._update_buttons()
        return True

    def cancel_by_user(self) -> None:
        if self.cancel():
            self.status.show_message("Envio cancelado.")

    def hideEvent(self, event) -> None:
        # Trocar de tela, sair da sessão ou ocultar a janela cancela o pedido pendente:
        # uma resposta atrasada não pode tirar o usuário de onde ele está.
        if not event.spontaneous():
            self.cancel()
        super().hideEvent(event)

    # -- Enter / Buscar -----------------------------------------------------
    def decide(self, analysis: Analysis) -> None:
        if self.busy or not analysis.query:
            return
        query = analysis.query
        if self._again and self._again[0] == query:
            self._open(self._again[1], self._again[2])
            return
        if analysis.target and not analysis.wants_config:
            self.status.clear()
            self._open(analysis.target.tool_id, analysis.target.params)
            return
        client = self._client()
        if client is None:
            self._offer_local(analysis, _NO_KEY, "warn")
        else:
            self._ask(analysis, client)

    def _client(self):
        """Cliente da DeepSeek se houver chave; None caso contrário."""
        from featherbox.services.deepseek import DeepSeekError

        try:
            client = self.app.deepseek
            return client if client.has_key else None
        except DeepSeekError as error:
            logger.warning("DeepSeek indisponível: {}", error)
            return None

    def _open(self, tool_id: str, params: dict[str, Any]) -> None:
        self.open_requested.emit(tool_id, dict(params) or None)

    def _offer_local(self, analysis: Analysis, reason: str, level: str) -> None:
        first = analysis.target
        if first is None and analysis.tools:
            name = self.app.registry.get(analysis.tools[0]).name
            first = Target(analysis.tools[0], {}, name)
        if first is None and analysis.snippets:
            hit = analysis.snippets[0]
            first = Target("snippets", {"busca": hit.title}, f"snippet “{hit.title}”")
        # Sem certeza local, planejar uma ferramenta nova também é uma saída.
        self._no_tool = analysis.target is None
        if first is None:
            self.status.show_message(f"{reason} Nada no computador combina com a frase.", level)
        else:
            self._again = (analysis.query, first.tool_id, first.params)
            extra = " Sem a IA, os campos não são preenchidos." if analysis.wants_config else ""
            self.status.show_message(
                f"{reason}{extra} Veja as sugestões abaixo; Enter de novo abre {first.label}.",
                level,
            )
        self._update_buttons()

    # -- DeepSeek -----------------------------------------------------------
    def _start(self, coroutine, done, failed, message: str) -> None:
        self._token += 1
        token = self._token

        def finish(callback, value) -> None:
            if not _alive(self) or token != self._token:
                return
            self._task = None
            callback(value)
            self._update_buttons()

        self.status.show_message(message, "busy")
        self._task = self.app.run_async(
            coroutine,
            lambda result: finish(done, result),
            lambda error: finish(failed, error),
        )
        self._update_buttons()

    def _ask(self, analysis: Analysis, client) -> None:
        from featherbox.services import search_ai

        query = analysis.query

        def done(route) -> None:
            if route.tool_id is None:
                self._no_tool = True
                reason = f" {route.reason}" if route.reason else ""
                self.status.show_message(
                    f"Nenhuma ferramenta do Featherbox faz isso.{reason}", "warn"
                )
                return
            name = self.app.registry.get(route.tool_id).name
            text = f"A DeepSeek indicou: {name}."
            if route.params:
                text += f" Campos preenchidos: {', '.join(route.params)}."
            if route.rejected:
                text += f" Ignorados por não serem válidos: {', '.join(route.rejected)}."
            self.status.show_message(text, "ok")
            self._again = (query, route.tool_id, route.params)
            self._open(route.tool_id, route.params)

        def failed(error: Exception) -> None:
            self._offer_local(analysis, self._describe(error), "error")

        self._start(
            search_ai.route(client, self.app.registry.manifests, query),
            done,
            failed,
            "Enviando a frase à DeepSeek para escolher a ferramenta…",
        )

    @staticmethod
    def _describe(error: Exception) -> str:
        from featherbox.services.deepseek import DeepSeekError

        if isinstance(error, DeepSeekError):
            return str(error)
        logger.error("Falha na busca com IA: {}", type(error).__name__)
        return "A busca com IA falhou."

    # -- planejar -----------------------------------------------------------
    def make_plan(self) -> None:
        if self.busy or not self.query:
            return
        from featherbox.services import search_ai

        query = self.query
        client = self._client()
        if client is None:
            self._show_plan(search_ai.local_plan(query))
            self.status.show_message(
                f"{_NO_KEY} Gerei um esqueleto local; complete antes de usar.", "warn"
            )
            return

        def done(plan) -> None:
            self._show_plan(plan)
            self.status.show_message("Mini-spec pronta. Revise e copie.", "ok")

        def failed(error: Exception) -> None:
            self._show_plan(search_ai.local_plan(query))
            self.status.show_message(
                f"{self._describe(error)} Gerei um esqueleto local no lugar.", "error"
            )

        self._start(
            search_ai.plan(client, query),
            done,
            failed,
            "Enviando a frase à DeepSeek para planejar a ferramenta…",
        )

    def _show_plan(self, plan) -> None:
        self.plan_text.setPlainText(plan.markdown())
        self.plan_card.show()

    def copy_plan(self) -> None:
        QGuiApplication.clipboard().setText(self.plan_text.toPlainText())
        self.status.show_message("Mini-spec copiada.", "ok")


class ModelBar(QWidget):
    """Modelo local de busca: baixar (só por clique), acompanhar e remover."""

    changed = Signal()  # o modelo foi instalado ou removido

    def __init__(self, services: AppServices, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.app = services
        self.search = services.search
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.label = muted("")
        self.download_button = button("Baixar modelo de busca")
        self.download_button.clicked.connect(self.download)
        self.cancel_button = button("Cancelar download")
        self.cancel_button.clicked.connect(self.search.cancel_download)
        self.remove_button = button("Remover modelo")
        self.remove_button.clicked.connect(self.remove)
        layout.addWidget(self.label)
        layout.addLayout(row(self.download_button, self.cancel_button, self.remove_button))
        self.status = StatusLabel()
        layout.addWidget(self.status)
        self.timer = QTimer(self)
        self.timer.setInterval(300)
        self.timer.timeout.connect(self.refresh)
        self._starting = False  # a thread do download ainda pode não ter começado
        self.refresh()

    def refresh(self) -> None:
        search = self.search
        size = f"{search.spec.size / 1_000_000:.0f} MB"
        missing = search.missing_modules()
        downloading = search.downloading
        installed = search.model_installed
        if missing:
            text = (
                f"Busca por significado indisponível: faltam {', '.join(missing)}. "
                "A busca textual continua funcionando."
            )
        elif downloading:
            text = f"Baixando o modelo de busca ({size}): {search.progress.percent}%"
        elif installed:
            text = "Busca local por significado ativa (modelo no seu computador)."
        else:
            text = (
                f"Para entender frases sem custo, baixe o modelo local ({size}, uma vez só, "
                "do Hugging Face; nada seu é enviado). Sem ele, a busca é textual."
            )
        self.label.setText(text)
        self.label.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.download_button.setVisible(not missing and not installed and not downloading)
        self.cancel_button.setVisible(downloading)
        self.remove_button.setVisible(installed and not downloading)
        if downloading and not self.timer.isActive():
            self.timer.start()
        elif not downloading and not self._starting and self.timer.isActive():
            self.timer.stop()
            self.changed.emit()

    def download(self) -> asyncio.Task | None:
        if self.search.downloading or self.search.model_installed:
            return None
        self.status.clear()
        self.download_button.setEnabled(False)
        self._starting = True
        task = self.app.run_async(self._download(), self._downloaded, self._download_failed)
        self.timer.start()
        return task

    async def _download(self) -> None:
        await run_in_daemon(self.search.download)
        if _alive(self):
            self._starting = False
            self.timer.stop()
            self.refresh()
            self.status.show_message("Modelo baixado. Preparando o índice…", "busy")
        # Indexa já, para a primeira busca não esperar.
        await run_in_daemon(self.search.index)

    def _downloaded(self, _) -> None:
        if not _alive(self):
            return
        self.download_button.setEnabled(True)
        self.status.show_message("Modelo pronto.", "ok")
        self.refresh()
        self.changed.emit()

    def _download_failed(self, error: Exception) -> None:
        if not _alive(self):
            return
        self._starting = False
        self.timer.stop()
        self.download_button.setEnabled(True)
        if isinstance(error, DownloadCancelled):
            self.status.show_message("Download cancelado.")
        elif isinstance(error, ModelError):
            self.status.show_message(str(error), "error")
        else:
            logger.error("Falha no modelo de busca: {}", type(error).__name__)
            self.status.show_message(
                "O modelo não pôde ser preparado. Remova e tente novamente.", "error"
            )
        self.refresh()

    def remove(self) -> None:
        if not dialogs.confirm(
            self,
            "Remover modelo",
            "Apagar o modelo de busca deste computador? A busca volta a ser só textual.",
            "Remover",
        ):
            return
        try:
            self.search.remove_model()
        except OSError:
            self.status.show_message("Não foi possível apagar os arquivos do modelo.", "error")
        else:
            self.status.show_message("Modelo removido.", "ok")
        self.refresh()
        self.changed.emit()
