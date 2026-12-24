"""Separação de voz e instrumental: lê a música, passa pelo modelo e grava as faixas (sem Qt).

O modelo é o de ``catalog.CHOSEN``, consultado a cada chamada. A música sem compressão fica na pasta
de trabalho: use a de ``workspace``, que é apagada ao terminar, falhar ou cancelar.

As funções bloqueiam: chame fora da thread da interface.
"""

from __future__ import annotations

import contextlib
import math
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from featherbox_kit.download import DownloadCancelled, ModelError
from featherbox_kit.files import (
    FileError,
    check_destination,
    exclusive,
    patiently,
    same_file,
    saving_to,
)
from featherbox_kit.inference import default_threads
from featherbox_kit.processes import ProcessCancelled, ProcessError, run_process

from . import audio, blocks, catalog, worker
from .engine import RATE, Layout

QUALITY_NOTE = (
    "Pode sobrar um pouco de voz no instrumental, ou de instrumento na voz. Coros, eco e vozes com "
    "efeito são os casos mais difíceis. Ouça um trecho antes."
)
NOT_CHOSEN = (
    "Esta versão ainda não separa músicas: o modelo de separação de voz não foi definido. Não há "
    "nada para baixar nem para configurar."
)
NOT_DOWNLOADED = "O modelo de separação de voz ainda não foi baixado. Baixe-o antes de separar."
_FOLDER = "separar_voz-"
# Tudo o que a ferramenta cria na pasta de trabalho, inclusive o parcial de ``files.saving_to``.
_OURS = re.compile(
    r"(musica|voz|instrumental)-[0-9a-f]{8}\.f32|ouvir-[0-9a-f]{8}\.wav|\.parcial-[0-9a-f]{16}\.wav"
)


class SeparationError(Exception):
    """Falha ao separar ou gravar. A mensagem pode ser mostrada ao usuário."""


class Cancelled(SeparationError):
    """Encerrado a pedido do usuário."""


@dataclass
class Status:
    """Andamento, escrito por quem trabalha e lido por quem mostra."""

    stage: str = ""
    fraction: float = 0.0  # da etapa
    remaining: float | None = None  # segundos até o fim da separação, quando já dá para estimar
    block: int = 0  # blocos prontos
    blocks: int = 0

    def start(self, stage: str) -> None:
        self.stage, self.fraction, self.remaining = stage, 0.0, None

    def advance(self, fraction: float) -> None:
        self.fraction = fraction


@dataclass(frozen=True)
class Separated:
    song: audio.Song
    vocals: Path  # voz crua, do tamanho da música
    seconds: float  # quanto demorou, da leitura ao fim
    block_seconds: float  # tempo médio de cada bloco, com o modelo já aberto
    layout: Layout


@contextlib.contextmanager
def _readable_errors() -> Iterator[None]:
    try:
        yield
    except (audio.Cancelled, ProcessCancelled, DownloadCancelled):
        raise Cancelled("Operação cancelada.") from None
    except (audio.AudioError, ProcessError, ModelError) as error:
        raise SeparationError(str(error)) from error


# -- pasta de trabalho --------------------------------------------------------
@contextlib.contextmanager
def workspace(parent: Path | None = None) -> Iterator[Path]:
    """Pasta temporária nova, apagada inteira na saída, com erro ou não.

    Se o programa morrer, a pasta fica: a próxima chamada apaga as que sobraram. Uma trava do
    sistema diz quais ainda estão em uso, e só saem os arquivos que esta ferramenta cria.
    """
    parent = Path(parent or tempfile.gettempdir()).resolve()
    _remove_leftovers(parent)
    folder = parent / f"{_FOLDER}{secrets.token_hex(8)}"
    with contextlib.ExitStack() as stack:
        try:
            stack.enter_context(exclusive(folder))
            folder.mkdir(mode=0o700)
        except (FileError, OSError) as error:
            raise SeparationError("Não foi possível criar a pasta temporária.") from error
        stack.callback(_discard, folder)  # antes de soltar a trava
        yield folder


def _discard(folder: Path) -> None:
    with contextlib.suppress(OSError):  # o que ficar sai na próxima vez
        patiently(lambda: shutil.rmtree(folder), folder)


def _remove_leftovers(parent: Path) -> None:
    try:
        found = [path for path in parent.iterdir() if _is_workspace(path)]
    except OSError:
        return
    for folder in found:
        # FileError: a trava é de outra separação, em andamento. OSError: arquivo ainda aberto, ou
        # algo que não é nosso, e aí a pasta não está vazia para o rmdir.
        with contextlib.suppress(FileError, OSError), exclusive(folder, timeout=0):
            for file in folder.iterdir():
                if _OURS.fullmatch(file.name) and file.is_file() and not file.is_symlink():
                    file.unlink()
            folder.rmdir()


def _is_workspace(path: Path) -> bool:
    return (
        re.fullmatch(rf"{_FOLDER}[0-9a-f]{{16}}", path.name) is not None
        and path.is_dir()
        and not path.is_symlink()
        and not path.is_junction()
    )


# -- separação ----------------------------------------------------------------
def separate(
    source: Path,
    folder: Path,
    *,
    model: catalog.Model | None = None,
    models_dir: Path | None = None,
    track: int = 0,
    start: float = 0.0,
    seconds: float | None = None,
    threads: int | None = None,
    status: Status | None = None,
    cancel: threading.Event | None = None,
    target: Callable[..., None] = worker.run,
) -> Separated:
    """Lê ``source`` e separa a voz, em arquivos novos dentro de ``folder``.

    ``track`` conta a partir de 0. Com ``start`` ou ``seconds``, separa só o trecho. Nada é baixado.
    Em erro ou cancelamento, os arquivos desta chamada são apagados.
    """
    began = time.perf_counter()
    status = status or Status()
    model = model or catalog.CHOSEN
    if model is None:
        raise SeparationError(NOT_CHOSEN)
    path = catalog.locate(model, models_dir or default_models_dir())
    if path is None:
        raise SeparationError(NOT_DOWNLOADED)
    vocals = Path(folder).resolve() / f"voz-{secrets.token_hex(4)}.f32"
    song = None
    try:
        with _readable_errors():
            status.start("Lendo a música")
            song = audio.extract(
                source,
                folder,
                track=track,
                start=start,
                seconds=seconds,
                on_progress=status.advance,
                cancel=cancel,
            )
            status.start("Abrindo o modelo")
            task = {
                "model": model,
                "path": path,
                "source": song.path,
                "destination": vocals,
                "samples": song.samples,
                "threads": threads or default_threads(),
                "target": target,
            }
            follower = _Follower(status)
            run_process(
                _run,
                task,
                on_message=follower,
                cancel=cancel,
                name="separação de voz",
            )
    except BaseException:
        for file in (vocals, song and song.path):
            if file:
                with contextlib.suppress(OSError):  # o erro original vale mais que este
                    file.unlink(missing_ok=True)
        raise
    seconds = time.perf_counter() - began
    return Separated(song, vocals, seconds, follower.block_seconds, follower.layout)


def _run(messages: Any, task: dict[str, Any]) -> None:
    """No outro processo: executa ``target`` e conta também o tamanho dos blocos do motor.

    Só o motor aberto sabe esse tamanho, e ``estimate`` precisa dele.
    """
    model = task["model"]

    def load(path: Path) -> Any:
        engine = model.load(path)
        messages.put(("layout", engine.layout))
        return engine

    task["target"](messages, task | {"model": replace(model, load=load)})


class _Follower:
    """Recebe as mensagens do outro processo e mede o tempo dos blocos."""

    layout: Layout

    def __init__(self, status: Status) -> None:
        self.block_seconds = 0.0
        self._status, self._opened = status, 0.0

    def __call__(self, kind: str, value: Any) -> None:
        if kind == "layout":
            self.layout = value
            return
        status, (ready, total) = self._status, value
        now = time.perf_counter()
        if ready == 0:  # o modelo já está aberto
            status.start("Separando a voz")
            self._opened = now
        else:
            self.block_seconds = (now - self._opened) / ready
        status.block, status.blocks, status.fraction = ready, total, ready / total
        if ready >= 2:  # um bloco só ainda diz pouco
            status.remaining = self.block_seconds * (total - ready)


def estimate(result: Separated, total_seconds: float) -> float:
    """Quantos segundos levaria separar ``total_seconds`` de música, a partir de um trecho.

    Conta os blocos: num trecho curto, a sobreposição das pontas pesa mais que na música inteira. A
    leitura, a abertura do modelo e a gravação ficam de fora.
    """
    return result.block_seconds * blocks.count(math.ceil(total_seconds * RATE), result.layout)


def default_models_dir(env: Mapping[str, str] | None = None) -> Path:
    """Onde procurar e baixar o modelo fora do app. Não cria a pasta.

    A do Featherbox vem primeiro, para não baixar de novo o que ele já baixou.
    """
    env = os.environ if env is None else env
    local = env.get("LOCALAPPDATA") or env.get("XDG_DATA_HOME")
    base = Path(local) if local else Path.home() / ".local" / "share"
    app = base / "Featherbox" / "models" / "separar_voz"
    own = base / "separar_voz" / "modelos"  # a mesma que StandaloneContext usa
    if catalog.CHOSEN is not None:
        for folder in (app, own):
            if catalog.locate(catalog.CHOSEN, folder):
                return folder
    return app if app.is_dir() else own


# -- gravação -----------------------------------------------------------------
def check_outputs(source: Path, voice: Path, instrumental: Path, *, replace: bool = False) -> None:
    """Confere os dois destinos sem criar nada; ``save`` confere de novo.

    Um destino que já existe levanta ``FileExistsError``, para quem chama perguntar se troca.
    """
    if any(same_file(path, source) for path in (voice, instrumental)):
        raise SeparationError("O arquivo original nunca é alterado. Escolha outro destino.")
    if same_file(voice, instrumental):
        raise SeparationError("A voz e o instrumental precisam de nomes diferentes.")
    for path in (voice, instrumental):
        check_destination(path, replace=replace)


def save(
    result: Separated,
    voice: Path,
    instrumental: Path,
    *,
    format: str = "wav",
    replace: bool = False,
    excerpt: bool = False,
    status: Status | None = None,
    cancel: threading.Event | None = None,
) -> audio.Saved:
    """Grava as duas faixas nos caminhos finais, que só aparecem depois de prontas as duas.

    ``excerpt=True`` confirma que se quer gravar só um trecho. Os avisos do resultado juntam os da
    leitura e os da gravação.
    """
    voice, instrumental = Path(voice), Path(instrumental)
    status = status or Status()
    status.start("Gravando as duas faixas")
    published = False
    try:
        check_outputs(result.song.info.path, voice, instrumental, replace=replace)
        with saving_to(instrumental, replace=replace) as rest:
            with saving_to(voice, replace=replace) as partial, _readable_errors():
                notes = audio.save(
                    result.song,
                    result.vocals,
                    partial,
                    rest,
                    format,
                    excerpt=excerpt,
                    on_progress=status.advance,
                    cancel=cancel,
                )
                if cancel is not None and cancel.is_set():
                    raise Cancelled("Operação cancelada.")
            published = True
    except (FileError, OSError) as error:
        reason = _reason(error)
        if published:
            raise SeparationError(
                f"A voz foi salva em {voice.name}, mas o instrumental não: {reason}"
            ) from error
        raise SeparationError(f"Nenhuma faixa foi salva: {reason}") from error
    return audio.Saved(voice, instrumental, (*result.song.notes, *notes))


def _reason(error: Exception) -> str:
    if isinstance(error, FileExistsError):
        return f"{Path(error.filename).name} já existe e não foi trocado."
    if isinstance(error, FileNotFoundError):
        return "a pasta de destino não existe."
    if isinstance(error, PermissionError):
        return (
            "o sistema negou o acesso. Feche o programa que usa o arquivo ou escolha outra pasta."
        )
    if isinstance(error, OSError):  # sem o caminho do arquivo
        return f"{error.strerror or type(error).__name__}."
    return str(error)


def sample(result: Separated, which: str, *, start: float = 0.0, seconds: float = 15.0) -> Path:
    """Trecho de uma de ``audio.SOUNDS`` para ouvir, num arquivo novo da pasta de trabalho.

    Cada chamada usa outro nome: o anterior pode ainda estar aberto por quem o toca.
    """
    path = result.vocals.with_name(f"ouvir-{secrets.token_hex(4)}.wav")
    with _readable_errors():
        return audio.sample(result.song, result.vocals, which, path, start=start, seconds=seconds)
