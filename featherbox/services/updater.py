"""Atualização do app: procura, download, espera e entrega ao instalador. Sem Qt.

Nada que vem da rede é usado antes da conferência: o latest.json precisa da assinatura de uma chave
do programa e de uma versão maior que a atual, e o instalador, do tamanho e do SHA-256 assinados.
Endereços e chaves são constantes de ``core/update_source.py``. Toda falha deixa o app como está.
"""

from __future__ import annotations

import asyncio
import contextlib
import ctypes
import errno
import hashlib
import json
import os
import secrets
import shutil
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import IO, Any

from loguru import logger

from featherbox.core import update_manifest, update_source
from featherbox.core.threads import run_in_daemon
from featherbox.core.update_manifest import Release, UpdateError, parse_version
from featherbox_kit.events import Event
from featherbox_kit.programs import start_detached

FOLDER = "atualizacao"
EXPECTED = "versao-esperada.txt"
SPARE_SPACE = 200 * 1024 * 1024
MAX_REDIRECTS = 5
BUSY_INTERVAL = 3.0  # entre as consultas ao trabalho em andamento
_TICK = 0.2  # quanto demora para notar o cancelamento e o progresso
_GRACE = 2.0  # espera pela thread cancelada antes de deixá-la terminar sozinha
_LATEST_TIME = 90.0  # prazo total do latest.json, para uma resposta em gotas não durar para sempre

FAILED = (
    "Não foi possível baixar ou instalar a atualização. O app continua funcionando nesta versão; "
    "tente de novo mais tarde."
)
CHECK_FAILED = "Não foi possível procurar atualizações. Confira a internet e tente de novo."
NOT_PUBLISHED = "Nenhuma versão publicada foi encontrada."


class _Cancelled(Exception):
    pass


class _HttpError(Exception):
    def __init__(self, code: int) -> None:
        self.code = code


@dataclass(frozen=True)
class UpdateState:
    """``kind``: idle, checking, available, none, check_error, downloading, waiting, installing
    ou failed. ``manual`` diz se a última procura foi pedida pela pessoa: só então "nenhuma" e os
    erros dela são avisados. Em waiting, ``message`` é o trabalho em andamento."""

    kind: str = "idle"
    version: str = ""
    notes: str = ""
    percent: int = 0
    message: str = ""
    manual: bool = False


def installed_root() -> Path | None:
    """A pasta raiz, se este app veio do instalador; None em código-fonte e pasta portátil."""
    if not getattr(sys, "frozen", False):
        return None
    folder = Path(sys.executable).resolve().parent
    if folder.name.lower() != "app":
        return None
    try:
        with (folder.parent / "instalado.json").open("rb") as file:
            data = json.loads(file.read(4096).decode("utf-8-sig"))
        if data["format"] != 1:
            return None
        parse_version(data["version"])
    except (OSError, ValueError, TypeError, KeyError, RecursionError, UpdateError):
        return None
    return folder.parent


class Updater:
    """Use pela thread principal. ``changed`` entrega o novo ``UpdateState``.

    ``launch`` é chamado uma vez, sem argumentos, depois que o instalador abriu: é onde o app se
    fecha. ``busy`` devolve o trabalho em andamento, em texto, ou vazio.
    """

    def __init__(
        self,
        root: Path | None,
        current: str,
        installed: bool,
        launch: Callable[[], Any],
        busy: Callable[[], str | None],
    ) -> None:
        self._root = Path(os.path.abspath(root)) if root else None
        self._current = current
        self._installed = bool(installed and root)
        self._launch = launch
        self._busy = busy
        self._release: Release | None = None
        self._working = False
        self._cancel: threading.Event | None = None
        self.state = UpdateState()
        self.changed = Event()

    # -- procura -----------------------------------------------------------------
    async def check(self, manual: bool = False) -> None:
        if not self._installed or not update_source.PUBLIC_KEYS:
            return
        if self._working:
            if manual and self.state.kind == "checking":  # aproveita a que já está em curso
                self._set(replace(self.state, manual=True))
            return
        self._working = True
        self._set(UpdateState("checking", manual=manual))
        message = CHECK_FAILED
        try:
            release = await run_in_daemon(_find_release)
            newer = parse_version(release.version) > parse_version(self._current)
        except asyncio.CancelledError:
            self._show_known(self.state.manual)
            raise
        except Exception as error:
            _log_failure("Procura de atualização", error)
            if isinstance(error, UpdateError):
                message = str(error)
            elif isinstance(error, _HttpError) and error.code == 404:
                message = NOT_PUBLISHED
            if self._release and not self.state.manual:  # a versão já achada continua valendo
                self._show_known(False)
            else:
                self._set(UpdateState("check_error", message=message, manual=self.state.manual))
        else:
            self._release = release if newer else None
            if newer:
                self._show_known(self.state.manual)
            else:
                self._set(UpdateState("none", manual=self.state.manual))
        finally:
            self._working = False

    # -- instalação --------------------------------------------------------------
    async def install(self) -> None:
        release = self._release
        if self._working or not self._installed or release is None:
            return
        self._working = True
        cancel = self._cancel = threading.Event()
        package: _Package | None = None
        opened = False
        try:
            self._show("downloading")
            package = await self._download(release, cancel)
            await self._wait_for_work(cancel)
            self._open(package, release)
            opened = True
        except _Cancelled:
            self._show("available")
        except asyncio.CancelledError:
            self._show("available")
            raise
        except Exception as error:
            _log_failure("Atualização", error)
            self._show("failed", message=str(error) if isinstance(error, UpdateError) else FAILED)
        finally:
            cancel.set()  # uma thread que tenha ficado para trás para e apaga o que baixou
            self._cancel = None
            if package:
                package.close(remove=not opened)
            self._working = opened  # com o instalador aberto, nada mais começa
        if opened:
            self._show("installing")
            self._launch()

    def cancel(self) -> None:
        """Desiste do download ou da espera. Depois de o instalador abrir, não faz nada."""
        if self._cancel:
            self._cancel.set()

    def clean_leftovers(self) -> str | None:
        """Na abertura: apaga a pasta de downloads e devolve a versão que devia estar instalada."""
        if not self._installed:
            return None
        folder = self._root / FOLDER
        expected = None
        try:
            if _is_link(folder):
                _unlink(folder)
                return None
            with (folder / EXPECTED).open("rb") as file:
                text = file.read(64).decode("ascii")
            parse_version(text)
            expected = text
        except (OSError, ValueError, UpdateError):
            pass
        _remove(folder)
        return expected

    async def _download(self, release: Release, cancel: threading.Event) -> _Package:
        progress = _Progress(release.size)
        task = asyncio.ensure_future(
            run_in_daemon(_fetch_installer, self._root, release, cancel, progress)
        )
        try:
            while not task.done() and not cancel.is_set():
                await asyncio.wait({task}, timeout=_TICK)
                if progress.percent > self.state.percent and not cancel.is_set():
                    self._show("downloading", percent=progress.percent)
            if cancel.is_set():
                await asyncio.wait({task}, timeout=_GRACE)
                raise _Cancelled
            return task.result()
        except (asyncio.CancelledError, _Cancelled):
            cancel.set()
            task.add_done_callback(_discard)  # também roda se a tarefa já terminou
            raise

    async def _wait_for_work(self, cancel: threading.Event) -> None:
        while True:
            if cancel.is_set():
                raise _Cancelled
            work = self._busy()
            if not work:
                return
            if (self.state.kind, self.state.message) != ("waiting", work):
                self._show("waiting", message=work, percent=100)
            limit = time.monotonic() + BUSY_INTERVAL
            while (left := limit - time.monotonic()) > 0 and not cancel.is_set():
                await asyncio.sleep(min(_TICK, left))

    def _open(self, package: _Package, release: Release) -> None:
        # Daqui até o processo existir não há await: a consulta acima foi a última possível, e
        # nenhum trabalho novo começa na thread principal.
        expected = self._root / FOLDER / EXPECTED
        expected.write_text(release.version, "ascii")
        try:
            start_detached(
                package.path, ["/PASSIVO"], installer_environment(os.environ), package.path.parent
            )
        except BaseException:
            with contextlib.suppress(OSError):
                expected.unlink()
            raise

    # -- estado ------------------------------------------------------------------
    def _show(self, kind: str, **values: Any) -> None:
        release = self._release
        self._set(
            UpdateState(
                kind,
                release.version,
                update_manifest.summary(release.notes),
                manual=self.state.manual,
                **values,
            )
        )

    def _show_known(self, manual: bool) -> None:
        self.state = replace(self.state, manual=manual)
        if self._release:
            self._show("available")
        else:
            self._set(UpdateState(manual=manual))

    def _set(self, state: UpdateState) -> None:
        self.state = state
        self.changed.emit(state)


def installer_environment(env: Mapping[str, str]) -> dict[str, str]:
    """O ambiente sem as marcas do pacote: com elas, o app reaberto se acharia filho deste."""
    bundle = getattr(sys, "_MEIPASS", None)

    def inside(text: str) -> bool:
        if not bundle or not text:
            return False
        place, base = (os.path.normcase(os.path.normpath(item)) for item in (text, bundle))
        return place == base or place.startswith(base + os.sep)

    clean = {}
    for name, value in env.items():
        if name.upper().startswith(("_PYI_", "_MEIPASS")) or inside(value):
            continue
        if name.upper() == "PATH":
            value = os.pathsep.join(p for p in value.split(os.pathsep) if not inside(p.strip('"')))
        clean[name] = value
    clean["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return clean


def _log_failure(what: str, error: Exception) -> None:
    code = f" {error.code}" if isinstance(error, _HttpError) else ""
    logger.warning("{} falhou: {}{}", what, type(error).__name__, code)


# -- rede, em thread -----------------------------------------------------------
def _client() -> Any:
    from urllib.request import getproxies, proxy_bypass

    import httpx

    from featherbox.core.net import use_system_certificates

    use_system_certificates()
    host = httpx.URL(update_source.LATEST_URL).host
    proxy = None if proxy_bypass(host) else getproxies().get(update_source.SCHEME)
    # trust_env desligado: a confiança é a do Windows, e não a de um SSL_CERT_FILE do ambiente.
    return httpx.Client(
        proxy=proxy,
        trust_env=False,
        follow_redirects=False,
        timeout=httpx.Timeout(60, connect=30),
        headers={"User-Agent": "Featherbox", "Accept-Encoding": "identity"},
    )


def _allowed(url: Any) -> bool:
    """Só o esquema, os nomes e a porta do programa. Endereço IP da rede interna não passa."""
    import httpx

    def matches(rule: str) -> bool:
        return url.host.endswith(rule[1:]) if rule.startswith("*.") else url.host == rule

    return (
        url.scheme == update_source.SCHEME
        and url.port == httpx.URL(update_source.LATEST_URL).port
        and not url.userinfo
        and any(matches(rule) for rule in update_source.HOSTS)
    )


@contextlib.contextmanager
def _get(address: str) -> Iterator[Any]:
    """Resposta 200, com cada redirecionamento conferido antes do pedido seguinte."""
    import httpx

    with _client() as client:
        url = httpx.URL(address)
        for _ in range(MAX_REDIRECTS + 1):
            if not _allowed(url):
                raise UpdateError("O endereço da atualização não é o esperado e foi recusado.")
            with client.stream("GET", url) as response:
                client.cookies.clear()
                if response.status_code == 200:
                    yield response
                    return
                location = response.headers.get("location")
                if response.status_code not in (301, 302, 303, 307, 308) or not location:
                    raise _HttpError(response.status_code)
                url = url.join(location)
        raise UpdateError("O endereço da atualização redireciona demais e foi recusado.")


def _find_release() -> Release:
    limit = time.monotonic() + _LATEST_TIME
    raw = b""
    with _get(update_source.LATEST_URL) as response:
        for block in response.iter_raw(16 * 1024):
            raw += block
            if len(raw) > update_manifest.MAX_MANIFEST:
                break  # verify recusa pelo tamanho
            if time.monotonic() > limit:
                raise TimeoutError
    return update_manifest.verify(raw, update_source.PUBLIC_KEYS)


class _Progress:
    def __init__(self, total: int) -> None:
        self.total = total
        self.done = 0

    @property
    def percent(self) -> int:
        return min(100, self.done * 100 // self.total)


@dataclass
class _Package:
    """O instalador conferido. ``lock`` fica aberto: enquanto isso, ninguém o altera nem troca."""

    path: Path
    lock: IO[bytes]

    def close(self, remove: bool) -> None:
        self.lock.close()
        if remove:
            _remove(self.path.parent)


def _fetch_installer(
    root: Path, release: Release, cancel: threading.Event, progress: _Progress
) -> _Package:
    base = root / FOLDER
    base.mkdir(exist_ok=True)
    if _is_link(base):
        raise UpdateError(FAILED)
    _check_space(root, release.size + release.installed_size + SPARE_SPACE)
    folder = base / secrets.token_hex(16)
    folder.mkdir()
    lock = None
    try:
        # O nome .exe só aparece depois da conferência: uma queda aqui não deixa nada executável.
        partial = folder / "baixando.part"
        try:
            _receive(partial, release, cancel, progress)
        except OSError as error:
            if error.errno == errno.ENOSPC:
                raise UpdateError("O disco encheu durante o download da atualização.") from error
            raise
        path = folder / update_source.INSTALLER_NAME
        partial.rename(path)
        lock = _open_locked(path)
        _verify_file(lock, release)
        if cancel.is_set():
            raise _Cancelled
        return _Package(path, lock)
    except BaseException:
        if lock:
            lock.close()
        _remove(folder)
        raise


def _receive(partial: Path, release: Release, cancel: threading.Event, progress: _Progress) -> None:
    digest = hashlib.sha256()
    with _get(release.url) as response, partial.open("xb") as file:
        declared = response.headers.get("content-length")
        if declared is not None and declared.strip() != str(release.size):
            raise UpdateError(FAILED)
        for block in response.iter_raw(256 * 1024):
            if cancel.is_set():
                raise _Cancelled
            if progress.done + len(block) > release.size:
                raise UpdateError(FAILED)
            file.write(block)
            digest.update(block)
            progress.done += len(block)
        file.flush()
        os.fsync(file.fileno())
    if progress.done != release.size or digest.hexdigest() != release.sha256:
        raise UpdateError(FAILED)


def _verify_file(file: IO[bytes], release: Release) -> None:
    """Confere pelo próprio identificador que tranca o arquivo: é este que será executado."""
    digest = hashlib.sha256()
    size = 0
    while size <= release.size and (block := file.read(1024 * 1024)):
        size += len(block)
        digest.update(block)
    if size != release.size or digest.hexdigest() != release.sha256:
        raise UpdateError(FAILED)


def _open_locked(path: Path) -> IO[bytes]:
    """Abre compartilhando só leitura: o Windows recusa gravar, renomear e apagar enquanto isso."""
    if os.name != "nt":
        return path.open("rb")
    import msvcrt

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = ctypes.c_void_p
    kernel.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32]
    kernel.CreateFileW.argtypes += [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32]
    kernel.CreateFileW.argtypes += [ctypes.c_void_p]
    # GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT: um atalho no
    # lugar do arquivo é aberto como atalho, e não passa na conferência.
    handle = kernel.CreateFileW(str(path), 0x80000000, 0x1, None, 3, 0x00200000, None)
    if handle in (None, ctypes.c_void_p(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    return os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY), "rb")


def _check_space(root: Path, needed: int) -> None:
    missing = needed - shutil.disk_usage(root).free
    if missing > 0:
        megabytes = -(-missing // (1024 * 1024))
        raise UpdateError(
            f"Faltam {megabytes} MB livres no disco para atualizar. "
            "Libere espaço e tente de novo; o app continua funcionando nesta versão."
        )


# -- pasta de downloads --------------------------------------------------------
def _discard(task: asyncio.Future) -> None:
    if not task.cancelled() and task.exception() is None:
        task.result().close(remove=True)


def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _unlink(link: Path) -> None:
    """Remove só a ligação, nunca o destino."""
    try:
        link.unlink()
    except OSError:
        link.rmdir()


def _remove(folder: Path) -> None:
    """Apaga sem seguir junções. O que estiver em uso fica para a próxima abertura."""
    shutil.rmtree(folder, ignore_errors=True)
