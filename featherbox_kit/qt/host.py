"""Contexto e janela para abrir a tela de uma ferramenta fora do Featherbox.

Uso mínimo::

    from featherbox_kit.qt.host import StandaloneContext, run_page

    run_page(Page, StandaloneContext("minha_ferramenta"), title="Minha ferramenta")

Nada do que o usuário salva na tela vai para o disco sem que o projeto peça. Para guardar entre
uma execução e outra, informe um arquivo (ele não é cifrado)::

    from featherbox_kit.data import JsonData

    context = StandaloneContext("minha_ferramenta", data=JsonData("dados.json"))

Se o projeto já tem janela própria e um laço asyncio em execução, crie a tela com
``Page(context)``, coloque-a onde quiser e, ao encerrar, chame ``page.shutdown()`` e
``context.close()``.
"""

from __future__ import annotations

import asyncio
import logging
import re
import shutil
import sys
import tempfile
import uuid
from collections.abc import Callable, Coroutine, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from PySide6.QtCore import QStandardPaths, Qt, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QApplication, QFrame, QScrollArea, QVBoxLayout, QWidget

from ..ai import AIClient, MissingKeyError
from ..data import DataStore, MemoryData
from ..events import Event
from ..files import FileError, saving_to
from ..handoff import KINDS, FileOffer, HandoffError, safe_name
from . import theme
from .widgets import StatusLabel

SIGNAL_LEVELS = ("ok", "warn", "error", "busy")
_TASKS_TIMEOUT = 10
_TOOL_ID = re.compile(r"[A-Za-z0-9_-]+")
_log = logging.getLogger(__name__)


def _local_data_dir() -> Path:
    """No Windows, %LOCALAPPDATA%; nos demais, o equivalente do sistema."""
    location = QStandardPaths.StandardLocation.GenericDataLocation
    return Path(QStandardPaths.writableLocation(location))


@dataclass(frozen=True)
class LocalFile:
    id: str
    name: str
    path: Path
    is_pending: bool = True


class LocalFiles:
    """Arquivos da ferramenta: em pasta temporária até o usuário salvar, ou direto no destino."""

    def __init__(self) -> None:
        self._temp: tempfile.TemporaryDirectory | None = None
        self._items: dict[str, LocalFile] = {}
        self._closed = False

    @property
    def folder(self) -> Path:
        """Pasta temporária desta execução, criada no primeiro uso."""
        if self._closed:
            raise FileError("A ferramenta já foi encerrada")
        if self._temp is None:
            # Se close() não for chamado, o próprio Python apaga a pasta ao sair.
            self._temp = tempfile.TemporaryDirectory(prefix="fbkit-", ignore_cleanup_errors=True)
        return Path(self._temp.name)

    def create(self, filename: str, data: bytes) -> LocalFile:
        with self.writing(filename) as path:
            path.write_bytes(data)
        return self.get(path.parent.name)

    @contextmanager
    def writing(self, filename: str) -> Iterator[Path]:
        """Entrega um caminho para gravar; o arquivo é registrado se o bloco terminar bem.

        O id do arquivo é o nome da pasta: ``ctx.files.get(caminho.parent.name)``.
        """
        item_id = uuid.uuid4().hex
        folder = self.folder / item_id
        folder.mkdir()
        path = folder / safe_name(filename)
        try:
            yield path
            if not path.is_file():
                raise FileError("A ferramenta não gerou o arquivo esperado")
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        self._items[item_id] = LocalFile(item_id, path.name, path)

    def adopt(self, source: Path, filename: str | None = None) -> LocalFile:
        """Move para cá um arquivo intermediário (ex.: saída de um subprocesso)."""
        source = Path(source)
        with self.writing(filename or source.name) as path:
            shutil.move(source, path)
        return self.get(path.parent.name)

    @contextmanager
    def temp_dir(self) -> Iterator[Path]:
        """Pasta para intermediários de processamento, apagada ao sair do bloco."""
        folder = Path(tempfile.mkdtemp(prefix="temp-", dir=self.folder))
        try:
            yield folder
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def get(self, item_id: str) -> LocalFile:
        try:
            return self._items[item_id]
        except KeyError:
            raise FileError("Arquivo não encontrado") from None

    def save_to(self, item_id: str, destination: Path | str) -> Path:
        """Copia para o destino escolhido e apaga a cópia temporária."""
        item = self.get(item_id)
        destination = Path(destination)
        if destination.resolve().is_relative_to(self.folder.resolve()):
            raise FileError("Escolha um destino fora da pasta temporária")
        if not item.path.is_file():
            raise FileError("O arquivo não existe mais")
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.resolve() != item.path.resolve():
            shutil.copy2(item.path, destination)
        if item.is_pending:
            self._items[item_id] = replace(item, path=destination, is_pending=False)
            shutil.rmtree(item.path.parent, ignore_errors=True)
        return destination

    def saving_to(
        self, destination: Path | str, *, replace: bool = False
    ) -> AbstractContextManager[Path]:
        """Grava direto no destino, sem cópia na pasta temporária.

        Use só depois que o usuário escolher o destino. Entrega um caminho parcial, na pasta do
        destino; o arquivo só recebe o nome final se o bloco terminar bem. Sem ``replace``, um
        destino que já existe levanta ``FileExistsError``.
        """
        destination = Path(destination)
        if destination.resolve().is_relative_to(self.folder.resolve()):
            raise FileError("Escolha um destino fora da pasta temporária")
        return saving_to(destination, replace=replace)

    def discard(self, item_id: str) -> None:
        """Apaga a cópia temporária. Nunca apaga um arquivo que o usuário já salvou."""
        item = self._items.pop(item_id, None)
        if item is not None and item.is_pending:
            shutil.rmtree(item.path.parent, ignore_errors=True)

    def close(self) -> None:
        self._closed = True
        self._items.clear()
        if self._temp is None:
            return
        temp, self._temp = self._temp, None
        temp.cleanup()
        if Path(temp.name).exists():
            _log.warning("Arquivo em uso; a pasta temporária não foi apagada por inteiro")


@dataclass(frozen=True)
class PageInfo:
    """Título e descrição que a tela mostra no topo."""

    name: str
    description: str = ""


class StandaloneContext:
    """O que uma tela de ferramenta usa, sem banco, Lixeira nem bandeja.

    ai é qualquer objeto com o método ``chat`` de ``featherbox_kit.ai.AIClient``. O kit não guarda
    chave: quem cria o cliente cuida dela.

    data guarda o que o usuário salva na tela; por padrão, só na memória (``featherbox_kit.data``).
    settings são as preferências que no Featherbox vêm das configurações do app. A tela deve ler
    com ``getattr(ctx.settings, "nome", padrão)``, porque aqui elas podem faltar.
    data_restored avisa a tela que os dados foram trocados por fora dela. Se o projeto restaurar
    uma cópia, chame ``context.data_restored.emit()`` depois da troca.
    on_file recebe o arquivo que a tela enviar (``featherbox_kit.handoff.FileOffer``). Sem ele, a
    tela sabe por ``can_send`` que não há quem receba.
    """

    def __init__(
        self,
        tool_id: str,
        *,
        ai: AIClient | None = None,
        ai_model: str | None = None,
        models_dir: Path | None = None,
        data: DataStore | None = None,
        settings: Mapping[str, Any] | None = None,
    ) -> None:
        if not _TOOL_ID.fullmatch(tool_id):
            raise ValueError("tool_id aceita só letras sem acento, números, hífen e sublinhado")
        self.tool_id = tool_id
        self.manifest = PageInfo(tool_id)
        self.files = LocalFiles()
        self.data: DataStore = MemoryData() if data is None else data
        self.settings = SimpleNamespace(**(settings or {}))
        self.data_restored = Event()  # emit()
        # O que acontece com o arquivo que o usuário não salvar; no Featherbox, o texto é outro.
        self.unsaved_note = "Se não salvar, o arquivo é apagado ao fechar a janela."
        self.ai_model = ai_model
        self.signal: tuple[str, str] | None = None
        self.on_notify: Callable[[str, str], None] | None = None
        self.on_file: Callable[[FileOffer], None] | None = None
        self._ai = ai
        self._models_dir = Path(models_dir) if models_dir else None
        self._tasks: set[asyncio.Task] = set()

    @property
    def ai(self) -> AIClient:
        if self._ai is None:
            raise MissingKeyError(
                "Nenhuma IA configurada. Informe um cliente ao abrir a tela: "
                "StandaloneContext(..., ai=cliente)."
            )
        return self._ai

    @property
    def models_dir(self) -> Path:
        folder = self._models_dir or _local_data_dir() / self.tool_id / "modelos"
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def service(self) -> None:
        """Só o Featherbox mantém serviços. Aqui a tela cria e encerra o próprio serviço."""
        return None

    def confirm_change(self) -> None:
        """No Featherbox, dispara o backup. Aqui não há o que fazer."""

    def set_signal(self, level: str, text: str) -> None:
        """Guarda o último estado em ``signal``. level: ok | warn | error | busy."""
        if level not in SIGNAL_LEVELS:
            raise ValueError(f"nível de sinal inválido: {level}")
        self.signal = (level, text)

    def clear_signal(self) -> None:
        self.signal = None

    def notify(self, title: str, message: str) -> None:
        """Mostra o aviso na janela de run_page ou entrega a ``on_notify``, se definido."""
        if self.on_notify:
            self.on_notify(title, message)

    def can_send(self, kind: str) -> bool:
        """Se há quem receba este tipo de arquivo. Fora do Featherbox, só com ``on_file``."""
        return self.on_file is not None and kind in KINDS

    def send_file(self, kind: str, path: Path, name: str) -> None:
        """Entrega o arquivo a ``on_file``. HandoffError se ninguém receber ou se for recusado."""
        if self.on_file is None:
            raise HandoffError("Não há outra tela para receber o arquivo.")
        self.on_file(FileOffer(kind, path, name))

    def run_async(
        self,
        coroutine: Coroutine[Any, Any, Any],
        on_done: Callable[[Any], None] | None = None,
        on_error: Callable[[Exception], None] | None = None,
    ) -> asyncio.Task:
        task = asyncio.get_event_loop().create_task(coroutine)
        self._tasks.add(task)

        def finished(done: asyncio.Task) -> None:
            self._tasks.discard(done)
            if done.cancelled():
                return
            error = done.exception()
            if error is None:
                if on_done:
                    on_done(done.result())
            elif on_error:
                on_error(error)
            else:
                _log.error("Tarefa em segundo plano falhou", exc_info=error)

        task.add_done_callback(finished)
        return task

    async def cancel_tasks(self, timeout: float = _TASKS_TIMEOUT) -> None:
        """Cancela e espera a limpeza das tarefas (ex.: encerrar um programa externo)."""
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            _, running = await asyncio.wait(tasks, timeout=timeout)
            if running:
                _log.warning("%d tarefa(s) não encerraram a tempo", len(running))

    def close(self) -> None:
        """Cancela o que estiver rodando e apaga os arquivos temporários."""
        for task in list(self._tasks):
            if not task.get_loop().is_closed():
                task.cancel()
        self.files.close()


class _Window(QWidget):
    closed = Signal()

    def __init__(self, page: QWidget, title: str) -> None:
        super().__init__()
        self.setObjectName("page")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setWindowTitle(title)
        self.resize(900, 680)
        self._notice = StatusLabel()
        self._notice.setContentsMargins(28, 8, 28, 12)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setWidget(page)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(area, 1)
        layout.addWidget(self._notice)

    def show_notice(self, title: str, message: str) -> None:
        self._notice.show_message(f"{title}: {message}" if title else message)

    def closeEvent(self, event: QCloseEvent) -> None:
        super().closeEvent(event)
        self.closed.emit()


def run_page(page_class: type, context: StandaloneContext, *, title: str = "") -> int:
    """Abre a tela em uma janela e só retorna quando ela fecha. Encerra o contexto ao sair.

    Reaproveita a QApplication existente, desde que o laço de eventos dela não esteja rodando, e
    devolve a folha de estilo que ela tinha.
    """
    try:
        import qasync

        app = QApplication.instance() or QApplication(sys.argv[:1])
        dark = app.styleHints().colorScheme() == Qt.ColorScheme.Dark
        style_sheet = app.styleSheet()
        # "fluent" dispensa o qt_material e não usa a pasta de cache.
        theme.apply_theme(app, "fluent", "dark" if dark else "light", Path())
        if title:
            context.manifest = replace(context.manifest, name=title)
        quit_on_close = app.quitOnLastWindowClosed()
        app.setQuitOnLastWindowClosed(False)
        loop = qasync.QEventLoop(app)
        asyncio.set_event_loop(loop)
        try:
            with loop:
                _show(page_class, context, loop)
        finally:
            asyncio.set_event_loop(None)
            app.setQuitOnLastWindowClosed(quit_on_close)
            # Vazia antes de devolver: depois da troca de tema, o Qt guarda ponteiros para widgets
            # já destruídos, e ir direto de uma folha para outra os acessa e derruba o processo.
            app.setStyleSheet("")
            app.setStyleSheet(style_sheet)
    finally:
        context.close()
    return 0


def _show(page_class: type, context: StandaloneContext, loop: Any) -> None:
    page = None
    try:
        page = page_class(context)
        window = _Window(page, context.manifest.name)
        window.closed.connect(loop.stop)
        context.on_notify = window.show_notice
        window.show()
        # Termina com a janela fechada ou com o encerramento do aplicativo pelo sistema.
        loop.run_forever()
        window.hide()
    finally:
        context.on_notify = None
        try:
            if page is not None:
                page.shutdown()
        finally:
            loop.run_until_complete(context.cancel_tasks())
