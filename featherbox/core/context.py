"""Composição do núcleo e contexto entregue a cada ferramenta."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable, Coroutine, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Any
from weakref import WeakSet

from loguru import logger

from featherbox.core.credentials import SERVICES, CredentialStore, migrate
from featherbox.core.crypto import (
    Cipher,
    CryptoError,
    DpapiProtector,
    KeyProtector,
    KeyUnavailableError,
    load_or_create_data_key,
)
from featherbox.core.db import Database
from featherbox.core.events import Event
from featherbox.core.login import Login
from featherbox.core.manifest import ToolManifest
from featherbox.core.paths import AppPaths, default_data_dir, install_dir
from featherbox.core.registry import ToolRegistry
from featherbox.core.settings import AppSettings, SettingsService
from featherbox.core.staging import Artifact, StagingError, TrashService
from featherbox.core.tool import ToolService
from featherbox.core.tooldata import ToolData
from featherbox_kit.files import saving_to
from featherbox_kit.handoff import FileOffer, HandoffError

if TYPE_CHECKING:
    from featherbox.core.env import EnvConfig
    from featherbox.core.smart_search import SmartSearch
    from featherbox.services.deepseek import DeepSeekClient
    from featherbox_kit.ai import AIClient

TOOL_TASK = "ferramenta: "  # começo do nome das tarefas de ferramentas
SIGNAL_LEVELS = ("ok", "warn", "error", "busy")
_RELEASE_GRACE = 5.0  # segundos para a tarefa encerrar sozinha e apagar os temporários


@dataclass(frozen=True)
class ToolSignal:
    tool_id: str
    level: str
    text: str


class Hub:
    """Canal entre ferramentas e a casca do app (sidebar, bandeja, backup)."""

    def __init__(self) -> None:
        self.signals: dict[str, ToolSignal] = {}
        self.signals_changed = Event()  # emit()
        self.notification = Event()  # emit(titulo, mensagem)
        self.config_confirmed = Event()  # emit() -> dispara backup
        self.data_restored = Event()  # emit(), com dados e configurações já trocados

    def set_signal(self, signal: ToolSignal) -> None:
        if self.signals.get(signal.tool_id) != signal:
            self.signals[signal.tool_id] = signal
            self.signals_changed.emit()

    def clear_signal(self, tool_id: str) -> None:
        if self.signals.pop(tool_id, None) is not None:
            self.signals_changed.emit()


class ToolFiles:
    """Arquivos de uma ferramenta: no staging até o usuário salvar, ou direto no destino."""

    def __init__(self, trash: TrashService, tool_id: str) -> None:
        self._trash = trash
        self.tool_id = tool_id

    def create(self, filename: str, data: bytes) -> Artifact:
        return self._trash.create(self.tool_id, filename, data)

    def writing(self, filename: str) -> AbstractContextManager[Path]:
        return self._trash.writing(self.tool_id, filename)

    def adopt(self, source: Path, filename: str | None = None) -> Artifact:
        return self._trash.adopt(self.tool_id, source, filename)

    def temp_dir(self) -> AbstractContextManager[Path]:
        return self._trash.temp_dir(self.tool_id)

    def get(self, artifact_id: str) -> Artifact:
        return self._trash.get(artifact_id)

    def pending(self) -> list[Artifact]:
        return self._trash.list_pending(self.tool_id)

    def save_to(self, artifact_id: str, destination: Path | str) -> Path:
        return self._trash.save_to(artifact_id, destination)

    def saving_to(
        self, destination: Path | str, *, replace: bool = False
    ) -> AbstractContextManager[Path]:
        """Grava direto no destino, sem passar pela Lixeira nem deixar registro.

        Use só depois que o usuário escolher o destino, e quando não puder sobrar cópia no app
        (ex.: arquivo decifrado). Nos demais casos, use ``create`` ou ``writing``.

        Entrega um caminho parcial, na pasta do destino; o arquivo só recebe o nome final se o
        bloco terminar bem. Sem ``replace``, um destino que já existe levanta ``FileExistsError``.
        """
        destination = Path(destination)
        target = destination.resolve()
        for folder in (self._trash.staging_dir, self._trash.temp_root):
            if target.is_relative_to(folder.resolve()):
                raise StagingError("Escolha um destino fora da área temporária do app")
        return saving_to(destination, replace=replace)

    def discard(self, artifact_id: str) -> None:
        self._trash.discard(artifact_id)


class ToolContext:
    """Tudo que uma ferramenta pode usar. Não importe outras partes do núcleo ou da UI."""

    def __init__(self, services: AppServices, manifest: ToolManifest) -> None:
        self.app = services
        self.manifest = manifest
        self.tool_id = manifest.id
        self.data = ToolData(services.db, services.cipher, manifest.id)
        self.files = ToolFiles(services.trash, manifest.id)
        self._coroutines: WeakSet[Coroutine] = WeakSet()  # quais tarefas do app são daqui
        self._released = False

    @property
    def settings(self) -> AppSettings:
        return self.app.settings.values

    @property
    def models_dir(self) -> Path:
        folder = self.app.paths.models / self.tool_id
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    @property
    def ai(self) -> AIClient:
        """IA configurada no app. Envie dados somente em resposta a uma ação do usuário."""
        return self.app.deepseek

    @property
    def ai_model(self) -> str:
        """Modelo definido pelo campo ai_model do manifesto (padrão: flash)."""
        from featherbox.services.deepseek import DeepSeekModel

        return DeepSeekModel.PRO if self.manifest.ai_model == "pro" else DeepSeekModel.FLASH

    @property
    def unsaved_note(self) -> str:
        """O que a tela diz sobre o arquivo que o usuário não salvar."""
        return "Se não salvar, o arquivo fica na Lixeira até expirar."

    @property
    def data_restored(self) -> Event:
        """Avisa, sem argumentos, que um backup trocou os dados e as configurações.

        ``subscribe`` devolve a função que cancela a inscrição: a tela a chama no ``shutdown()``.
        """
        return self.app.hub.data_restored

    def service(self) -> ToolService | None:
        return self.app.service(self.tool_id)

    def set_signal(self, level: str, text: str) -> None:
        """Indicador persistente na sidebar e na bandeja. level: ok | warn | error | busy."""
        if level not in SIGNAL_LEVELS:
            raise ValueError(f"nível de sinal inválido: {level}")
        self.app.hub.set_signal(ToolSignal(self.tool_id, level, text))

    def clear_signal(self) -> None:
        self.app.hub.clear_signal(self.tool_id)

    def notify(self, title: str, message: str) -> None:
        self.app.hub.notification.emit(title, message)

    def confirm_change(self) -> None:
        """Chame depois que o usuário confirmar uma mudança de configuração (gera backup)."""
        self.app.hub.config_confirmed.emit()

    def can_send(self, kind: str) -> bool:
        """Se outra ferramenta recebe este tipo de arquivo. Não importa nenhuma delas."""
        return not self._released and self.app.file_receiver(kind, self.tool_id) is not None

    def send_file(self, kind: str, path: Path, name: str) -> None:
        """Abre a ferramenta que recebe este tipo de arquivo e o entrega a ela.

        Chame só em resposta a um clique. HandoffError, com a mensagem pronta para mostrar, se
        ninguém receber ou se for recusado; a tela de origem continua à vista. Depois que a tela
        de origem é descartada, não faz nada.
        """
        if self._released:
            return
        receiver = self.app.file_receiver(kind, self.tool_id)
        if receiver is None:
            raise HandoffError("Nenhuma ferramenta disponível recebe este tipo de arquivo.")
        self.app.deliver_file(receiver, FileOffer(kind, path, name))

    def run_async(
        self,
        coroutine: Coroutine[Any, Any, Any],
        on_done: Callable[[Any], None] | None = None,
        on_error: Callable[[Exception], None] | None = None,
    ) -> asyncio.Task:
        self._coroutines.add(coroutine)
        task = self.app.run_async(
            coroutine, self._unless_released(on_done), self._unless_released(on_error)
        )
        task.set_name(f"{TOOL_TASK}{self.manifest.name}")
        return task

    def _unless_released(self, callback: Callable[[Any], None] | None):
        if callback is None:
            return None

        def deliver(value: Any) -> None:
            if not self._released:
                callback(value)

        return deliver

    def release(self) -> None:
        """O app chama ao descartar a tela, depois do ``shutdown()`` dela.

        Nenhuma tarefa chama mais a tela. As que ignorarem o ``shutdown()`` são canceladas após
        uma tolerância, para dar tempo de um trabalho em thread soltar os arquivos temporários.
        """
        self._released = True
        for task in self.app.running_tasks():
            if task.get_coro() in self._coroutines:
                task.get_loop().call_later(_RELEASE_GRACE, task.cancel)
        if self.app.loaded_service(self.tool_id) is None:
            self.clear_signal()  # quem apagaria o sinal era o retorno que não será chamado


class AppServices:
    def __init__(
        self,
        paths: AppPaths,
        env: EnvConfig | None,
        cipher: Cipher,
        db: Database,
        registry: ToolRegistry,
        credentials: CredentialStore,
        env_files: Sequence[Path] = (),
    ) -> None:
        self.paths = paths
        self._env = env  # None: lido dos arquivos .env em warm_up()
        self._warm = False
        self.tolerant_env = False  # com a janela já aberta, um .env ilegível é só ignorado
        self.cipher = cipher
        self.db = db
        self.registry = registry
        self.credentials = credentials
        self.env_files = env_files  # do que vale mais para o que vale menos
        self.settings = SettingsService(db, cipher, credentials)
        self.login = Login(self.settings, cipher)
        self.trash = TrashService(db, cipher, paths.staging, paths.temp)
        self.hub = Hub()
        self._contexts: dict[str, ToolContext] = {}
        self._services: dict[str, ToolService] = {}
        self._tasks: set[asyncio.Task] = set()
        self._deliver: Callable[[str, FileOffer], None] | None = None
        self.settings.changed.subscribe(self._on_settings_changed)

    @property
    def env(self) -> EnvConfig:
        self.warm_up()
        return self._env

    def warm_up(self) -> None:
        """Certificados do sistema e variáveis do .env: o que a rede e as chaves precisam.

        ``create_services`` já chama. O app abre com ``warm=False`` e chama logo depois de mostrar
        a janela: as duas bibliotecas que isto carrega custavam cerca de 0,1 s da abertura. Quem
        chegar antes (uma ferramenta, uma tarefa, uma chave) passa por aqui também.
        """
        if self._warm:
            return
        from featherbox.core.net import use_system_certificates

        use_system_certificates()
        if self._env is None:
            from featherbox.core.env import EnvConfig, load_env

            try:
                self._env = load_env(self.paths)
            except Exception as error:
                if not self.tolerant_env:
                    raise
                # Só o tipo: a mensagem pode trazer um pedaço do arquivo.
                logger.warning("Arquivo .env ilegível, ignorado ({})", type(error).__name__)
                self._env = EnvConfig(_env_file=None)
        self._warm = True

    @cached_property
    def deepseek(self) -> DeepSeekClient:
        from featherbox.services.deepseek import DeepSeekClient

        return DeepSeekClient(
            lambda: self.resolve("deepseek_api_key")[0],
            base_url=self.env.deepseek_base_url,
            missing_key="Informe sua chave da DeepSeek em Configurações "
            "(ou DEEPSEEK_API_KEY no .env).",
        )

    def resolve(self, id: str) -> tuple[str, str]:
        """Valor em uso e de onde vem: "app", "ambiente", ".env" ou "" se não houver.

        Vale a guardada no app, depois a variável de ambiente e, por último, os arquivos .env.
        """
        if stored := self.settings.get_secret(id):
            return stored, "app"
        name = next((service.env for service in SERVICES if service.id == id), "")
        if not name:
            return "", ""
        variable = os.environ.get(name, "")
        if id in type(self.env).model_fields:  # já lido na abertura, com a mesma prioridade
            value = getattr(self.env, id)
            value = value if isinstance(value, str) else value.get_secret_value()
            if not value:
                return "", ""
            return value, "ambiente" if value == variable else ".env"
        if variable:
            return variable, "ambiente"
        for file in self.env_files:
            if value := _dotenv(file).get(name.lower()):
                return value, ".env"
        return "", ""

    @cached_property
    def search(self) -> SmartSearch:
        """Busca da Home. Criar não carrega modelo nem bibliotecas pesadas."""
        from featherbox.core.smart_search import SmartSearch

        return SmartSearch(self.db, self.cipher, self.registry, self.paths.models)

    def tool_context(self, tool_id: str) -> ToolContext:
        self.warm_up()
        if tool_id not in self._contexts:
            self._contexts[tool_id] = ToolContext(self, self.registry.get(tool_id))
        return self._contexts[tool_id]

    def page_context(self, tool_id: str) -> ToolContext:
        """Contexto só de uma tela: ``release()`` não afeta o serviço nem outras telas."""
        self.warm_up()
        return ToolContext(self, self.registry.get(tool_id))

    def service(self, tool_id: str) -> ToolService | None:
        if tool_id not in self._services:
            if not self.registry.get(tool_id).service:
                return None
            service_class = self.registry.service_class(tool_id)
            self._services[tool_id] = service_class(self.tool_context(tool_id))
        return self._services[tool_id]

    def loaded_service(self, tool_id: str) -> ToolService | None:
        return self._services.get(tool_id)

    def set_file_delivery(self, deliver: Callable[[str, FileOffer], None]) -> Callable[[], None]:
        """A janela informa como entregar um arquivo a uma tela. Devolve a função que desfaz."""
        self._deliver = deliver

        def remove() -> None:
            if self._deliver is deliver:  # outra janela pode ter assumido
                self._deliver = None

        return remove

    def file_receiver(self, kind: str, origin: str) -> str | None:
        """Ferramenta que recebe o arquivo, só pelos manifestos: a primeira na ordem do app."""
        if self._deliver is None:
            return None
        manifests = self.registry.manifests.values()
        return next((m.id for m in manifests if kind in m.accepts and m.id != origin), None)

    def deliver_file(self, tool_id: str, offer: FileOffer) -> None:
        if self._deliver is None:
            raise HandoffError("A janela do app não está aberta.")
        self._deliver(tool_id, offer)

    def run_async(
        self,
        coroutine: Coroutine[Any, Any, Any],
        on_done: Callable[[Any], None] | None = None,
        on_error: Callable[[Exception], None] | None = None,
    ) -> asyncio.Task:
        self.warm_up()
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
                logger.opt(exception=error).error("Tarefa em segundo plano falhou")

        task.add_done_callback(finished)
        return task

    def running_tasks(self) -> list[asyncio.Task]:
        return list(self._tasks)

    def _on_settings_changed(self, keys: set[str]) -> None:
        for service in list(self._services.values()):
            try:
                service.on_settings_changed(keys)
            except Exception:
                logger.exception("Serviço não aplicou as novas configurações")

    def shutdown(self) -> None:
        for service in list(self._services.values()):
            try:
                service.shutdown()
            except Exception:
                logger.exception("Falha ao encerrar um serviço")
        self._services.clear()
        for task in list(self._tasks):
            task.cancel()
        if "search" in self.__dict__:
            self.search.close()
        self.credentials.close()
        self.db.close()


_ENCRYPTED = """SELECT payload FROM tool_data
    UNION ALL SELECT details FROM artifacts
    UNION ALL SELECT value FROM config WHERE key LIKE 'secret.%'"""


_WRONG_KEY = "A chave guardada na pasta de dados não abre estes dados."


def _dotenv(file: Path) -> dict[str, str | None]:
    from dotenv import dotenv_values

    try:
        return {name.lower(): value for name, value in dotenv_values(file).items()}
    except (OSError, ValueError):
        logger.warning("Não foi possível ler um arquivo .env")
        return {}


def _check_key(db: Database, cipher: Cipher, opens_credentials: bool | None) -> None:
    """Recusa a chave que não abre nada do que está gravado: o app trataria tudo como perdido."""
    if opens_credentials:
        return
    for limit in (" LIMIT 1", ""):  # quase sempre o primeiro basta
        tokens = db.execute(_ENCRYPTED + limit)
        if not tokens:
            if opens_credentials is None:
                return
            raise CredentialsUnreadableError(_WRONG_KEY)
        for (token,) in tokens:
            try:
                cipher.decrypt(token)
            except (CryptoError, ValueError):
                continue
            return
    raise KeyUnavailableError(_WRONG_KEY)


class CredentialsUnreadableError(KeyUnavailableError):
    """A chave não abre as credenciais, e não há mais nada cifrado: dá para recomeçar só elas."""


def start_over_credentials(data_dir: Path, protector: KeyProtector | None = None) -> Path:
    """Guarda chaves.sqlite3 com outro nome e cria um vazio. Só depois de a pessoa escolher."""
    paths = AppPaths(data_dir)
    if not paths.key_file.exists():  # criar uma chave aqui esconderia a falta da original
        raise KeyUnavailableError(f"Falta o arquivo {paths.key_file.name} na pasta de dados.")
    cipher = Cipher(load_or_create_data_key(paths.key_file, protector or DpapiProtector()))
    store = CredentialStore(paths.credentials, cipher)
    try:
        return store.start_over()
    finally:
        store.close()


def _migrate_secrets(db: Database, cipher: Cipher, credentials: CredentialStore) -> None:
    try:
        migrate(db, cipher, credentials)
    except Exception as error:
        # O app abre mesmo assim: o que não foi levado continua no banco e é lido de lá.
        logger.warning("Credenciais antigas ainda não migradas ({})", type(error).__name__)


def create_services(
    data_dir: Path | None = None,
    *,
    protector: KeyProtector | None = None,
    env: EnvConfig | None = None,
    registry: ToolRegistry | None = None,
    warm: bool = True,
) -> AppServices:
    """Abre os dados. Com ``warm=False``, quem chama garante ``warm_up()`` antes de usar a rede."""
    paths = AppPaths(Path(data_dir) if data_dir else default_data_dir()).ensure()
    has_data = paths.database.exists() or paths.credentials.exists()
    if has_data and not paths.key_file.exists():
        # Uma chave nova não abriria estes dados, e a original pode ainda ser devolvida.
        raise KeyUnavailableError(f"Falta o arquivo {paths.key_file.name} na pasta de dados.")
    cipher = Cipher(load_or_create_data_key(paths.key_file, protector or DpapiProtector()))
    credentials = CredentialStore(paths.credentials, cipher)
    db = None
    try:
        opens_credentials = credentials.opens()
        if opens_credentials is False and not paths.database.exists():
            # Antes de criar um banco com a chave errada.
            raise CredentialsUnreadableError(_WRONG_KEY)
        db = Database(paths.database, extensions_dir=paths.extensions)
        _check_key(db, cipher, opens_credentials)
        _migrate_secrets(db, cipher, credentials)
        services = AppServices(
            paths,
            env,
            cipher,
            db,
            registry or ToolRegistry(),
            credentials,
            (paths.root / ".env", install_dir() / ".env") if env is None else (),
        )
        services.tolerant_env = not warm
        if warm:
            services.warm_up()
        return services
    except BaseException:
        credentials.close()
        if db is not None:
            db.close()
        raise
