"""Localiza e executa programas externos (ffmpeg, nvidia-smi...), com cancelamento."""

from __future__ import annotations

import codecs
import collections
import contextlib
import ctypes
import functools
import os
import queue
import re
import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

NO_WINDOW: int = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_WINDOWS = os.name == "nt"
_CHUNK = 64 * 1024
_MESSAGES = 1024 * 1024  # do stderr, guarda só o último megabyte: é nele que está o erro final
_POLL = 0.05  # intervalo, em segundos, entre as verificações de cancelamento


class ProgramError(Exception):
    """O programa não existe, não abriu ou passou do tempo. Mensagem segura para mostrar."""


class ProgramCancelled(ProgramError):
    """Encerrado a pedido do usuário."""


@dataclass(frozen=True)
class ProgramResult:
    returncode: int
    stdout: bytes
    stderr: str


def find_program(name: str, env: Mapping[str, str] | None = None) -> str | None:
    """Procura no PATH e no atalho do winget (o PATH do app pode ser anterior à instalação).

    No Windows, prefere o .exe a um atalho .cmd ou .bat, que ``run_program`` não executa; o atalho
    só é devolvido quando não há outro.
    """
    env = os.environ if env is None else env
    found = _search(name, env)
    if found and is_script(found):
        return _search(f"{name}.exe", env) or found
    return found


def is_script(program: str) -> bool:
    """Se é um script de lote, que o Windows abriria pelo cmd.exe."""
    return program.rstrip(". ").lower().endswith((".bat", ".cmd"))


def _search(name: str, env: Mapping[str, str]) -> str | None:
    # No Windows, which(nome) também olha a pasta atual: aqui só valem entradas absolutas do PATH.
    for folder in env.get("PATH", "").split(os.pathsep):
        if Path(folder).is_absolute() and (found := shutil.which(os.path.join(folder, name))):
            return found
    local = env.get("LOCALAPPDATA")
    if local:
        link = Path(local) / "Microsoft" / "WinGet" / "Links" / f"{name.removesuffix('.exe')}.exe"
        if link.is_file():
            return str(link)
    return None


def run_program(
    args: Sequence[str],
    *,
    on_line: Callable[[str], None] | None = None,
    on_output: Callable[[bytes], None] | None = None,
    cancel: threading.Event | None = None,
    timeout: float | None = None,
    cwd: Path | None = None,
) -> ProgramResult:
    """Executa e espera terminar. Bloqueia: rode fora da thread da interface.

    ``on_line`` recebe cada linha não vazia do stderr durante a execução, na thread de quem
    chamou. Código de saída diferente de zero não é erro aqui: confira ``returncode``.
    ``on_output`` recebe cada bloco do stdout, na thread de leitura, e o ``stdout`` do resultado
    fica vazio: serve à saída grande, que guardada aqui ocuparia a memória duas vezes.
    Do stderr, o resultado traz só o final, cerca de 1 MB, a partir de um começo de linha: quem
    precisa de todas as mensagens as recebe em ``on_line``. Linha maior que isso perde o começo.
    Nomes de arquivo vindos do usuário devem ser caminhos absolutos, para que um nome iniciado
    por "-" não seja lido como opção.

    No Windows, o programa e o que ele abrir são encerrados junto com o processo que chamou, mesmo
    que este caia ou seja encerrado à força. Por isso, não use para abrir algo que deva continuar
    depois do app: para isso há ``start_detached``. Em outros sistemas, se o app cair, o programa
    segue até terminar.
    """
    if isinstance(args, str | bytes):
        raise TypeError("Passe uma lista de argumentos, não um texto único.")
    command = [os.fspath(arg) for arg in args]
    if not command:
        raise ValueError("Informe o programa a executar.")
    if cancel is not None and cancel.is_set():
        raise ProgramCancelled("Operação cancelada.")
    name = Path(command[0]).name
    command[0] = _resolve(command[0])

    try:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,  # as linhas de progresso chegam assim que são escritas
            cwd=cwd,
            creationflags=NO_WINDOW,
            start_new_session=not _WINDOWS,
        )
    except (OSError, ValueError) as error:
        raise ProgramError(f"Não foi possível abrir {name}.") from error
    end_with_app(process.pid)

    deadline = None if timeout is None else time.monotonic() + timeout
    stdout: list[bytes] = []
    stderr = _Tail()
    lines: queue.SimpleQueue[str] = queue.SimpleQueue()
    readers = [
        threading.Thread(
            target=_read, args=(process.stdout, on_output or stdout.append), daemon=True
        ),
        threading.Thread(target=_read_lines, args=(process.stderr, stderr, lines), daemon=True),
    ]
    for reader in readers:
        reader.start()

    try:
        while process.poll() is None or any(reader.is_alive() for reader in readers):
            if cancel is not None and cancel.is_set():
                raise ProgramCancelled("Operação cancelada.")
            if deadline is not None and time.monotonic() > deadline:
                raise ProgramError(f"{name} demorou demais e foi encerrado.")
            try:
                line = lines.get(timeout=_POLL)
            except queue.Empty:
                continue
            if not line:  # a saída fechou: espera só o programa sair, sem o intervalo inteiro
                with contextlib.suppress(subprocess.TimeoutExpired):
                    process.wait(_POLL)
            elif on_line:
                on_line(line)
        while on_line and not lines.empty():
            if line := lines.get():
                on_line(line)
    except BaseException:  # inclui erro em on_line e Ctrl+C: nada fica rodando
        _kill_tree(process)
        raise
    finally:
        for reader, stream in zip(readers, (process.stdout, process.stderr), strict=True):
            reader.join(timeout=1)
            if not reader.is_alive():  # fechar durante uma leitura poderia travar
                stream.close()
    return ProgramResult(process.returncode, b"".join(stdout), stderr.text())


def start_detached(
    program: str | os.PathLike[str],
    arguments: Sequence[str] = (),
    env: Mapping[str, str] | None = None,
    cwd: str | os.PathLike[str] | None = None,
) -> int:
    """Abre um programa que continua depois do app (um instalador) e devolve o PID, sem esperar.

    Só caminho absoluto de um .exe, sem shell e sem console. Ele fica fora do grupo que o Windows
    encerra junto com o app, e não herda arquivos abertos.
    """
    if isinstance(arguments, str | bytes):
        raise TypeError("Passe uma lista de argumentos, não um texto único.")
    path = Path(program)
    if not path.is_absolute() or path.suffix.lower() != ".exe":
        raise ProgramError("Só é possível abrir um .exe pelo caminho completo.")
    options: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
        "env": None if env is None else dict(env),
        "cwd": cwd,
        "start_new_session": not _WINDOWS,
    }
    command = [str(path), *arguments]
    try:
        with _default_dll_folder():
            process = _open_apart(command, options)
    except (OSError, ValueError) as error:
        raise ProgramError(f"Não foi possível abrir {path.name}.") from error
    process.returncode = 0  # ninguém vai esperar por ele: evita o aviso de processo esquecido
    return process.pid


def _open_apart(command: list[str], options: dict[str, Any]) -> subprocess.Popen:
    if not _WINDOWS:
        return subprocess.Popen(command, **options)
    flags = NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        flags_apart = flags | subprocess.CREATE_BREAKAWAY_FROM_JOB
        return subprocess.Popen(command, creationflags=flags_apart, **options)
    except PermissionError:  # quem abriu o app o prendeu num grupo do qual não se sai
        return subprocess.Popen(command, creationflags=flags, **options)


@contextlib.contextmanager
def _default_dll_folder() -> Iterator[None]:
    """O PyInstaller muda a pasta de DLLs do processo, e o programa aberto a herdaria."""
    if not _WINDOWS:
        yield
        return
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetDllDirectoryW.argtypes = [ctypes.c_uint32, ctypes.c_wchar_p]
    kernel.SetDllDirectoryW.argtypes = [ctypes.c_wchar_p]
    size = kernel.GetDllDirectoryW(0, None)
    before = ctypes.create_unicode_buffer(size + 1)
    kernel.GetDllDirectoryW(size + 1, before)
    kernel.SetDllDirectoryW(None)
    try:
        yield
    finally:
        if before.value:
            kernel.SetDllDirectoryW(before.value)


def _resolve(program: str) -> str:
    """Caminho do programa, sem deixar o Windows procurar na pasta atual."""
    if os.path.dirname(program):
        found = program
    else:
        found = find_program(program)
        if not found:
            raise ProgramError(f"{program} não foi encontrado neste computador.")
    # O Windows abre .bat e .cmd pelo cmd.exe, que interpretaria os argumentos como comandos.
    if _WINDOWS and is_script(found):
        raise ProgramError(f"{Path(found).name} é um script de lote e não pode ser executado.")
    return found


def _read(stream, add: Callable[[bytes], None]) -> None:
    while block := stream.read(_CHUNK):
        add(block)


class _Tail:
    """O final de uma saída: um programa que não para de avisar não enche a memória."""

    def __init__(self) -> None:
        self._blocks: collections.deque[bytes] = collections.deque()
        self._size = 0
        self._cut = False

    def add(self, block: bytes) -> None:
        self._blocks.append(block)
        self._size += len(block)
        while self._size - len(self._blocks[0]) >= _MESSAGES:
            self._size -= len(self._blocks.popleft())
            self._cut = True

    def text(self) -> str:
        text = b"".join(self._blocks).decode("utf-8", "replace").replace("\r\n", "\n")
        if self._cut:  # o corte cai no meio de uma linha, que só fica se for a única
            whole = re.split(r"[\r\n]", text, maxsplit=1)[-1]
            text = whole if whole.strip() else text
        return text


def _read_lines(stream, tail: _Tail, lines: queue.SimpleQueue[str]) -> None:
    """Separa por quebra de linha e por retorno de carro (progresso do ffmpeg)."""
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    rest = ""

    def split(block: bytes) -> None:
        nonlocal rest
        tail.add(block)
        *complete, rest = re.split(r"[\r\n]", rest + decoder.decode(block))
        rest = rest[-_MESSAGES:]
        for line in filter(str.strip, complete):
            lines.put(line)

    _read(stream, split)
    rest += decoder.decode(b"", final=True)
    if rest.strip():
        lines.put(rest)
    lines.put("")  # fim da saída


def _kill_tree(process: subprocess.Popen) -> None:
    """Encerra o programa e tudo que ele abriu."""
    if _WINDOWS:
        if process.poll() is None:
            system = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
            try:
                subprocess.run(
                    [str(system / "taskkill.exe"), "/PID", str(process.pid), "/T", "/F"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=NO_WINDOW,
                    timeout=10,
                )
            except (OSError, subprocess.SubprocessError):
                pass  # o kill abaixo encerra ao menos o programa principal
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    process.kill()  # não faz nada se já terminou
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


# -- queda do app, no Windows -------------------------------------------------
class _JobLimits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    _fields_ = [
        ("times", ctypes.c_int64 * 2),
        ("flags", ctypes.c_uint32),
        ("working_set", ctypes.c_size_t * 2),
        ("active", ctypes.c_uint32),
        ("affinity", ctypes.c_size_t),
        ("priority", ctypes.c_uint32 * 2),
        ("counters", ctypes.c_uint64 * 6),
        ("memory", ctypes.c_size_t * 4),
    ]


@functools.cache
def _kernel() -> Any:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    handle, number, pointer = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p
    signatures = {
        "CreateJobObjectW": (handle, pointer, ctypes.c_wchar_p),
        "SetInformationJobObject": (ctypes.c_int, handle, ctypes.c_int, pointer, number),
        "OpenProcess": (handle, number, ctypes.c_int, number),
        "AssignProcessToJobObject": (ctypes.c_int, handle, handle),
        "CloseHandle": (ctypes.c_int, handle),
    }
    for name, (result, *arguments) in signatures.items():
        function = getattr(kernel, name)
        function.restype, function.argtypes = result, arguments
    return kernel


@functools.cache
def _job() -> int | None:
    """Grupo que o Windows encerra quando este processo termina, porque só ele o mantém aberto."""
    kernel = _kernel()
    job = kernel.CreateJobObjectW(None, None)
    # KILL_ON_JOB_CLOSE e BREAKAWAY_OK: um programa que peça para sair do grupo continua podendo.
    limits = _JobLimits(flags=0x2000 | 0x800)
    if job and kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
        return job
    return None


def end_with_app(pid: int) -> None:
    """Liga a vida de um processo recém-aberto, e do que ele abrir depois, à do processo atual.

    Se o sistema recusar, ou se ele já tiver terminado, o trabalho segue sem essa proteção. Fora do
    Windows, não faz nada.
    """
    if not _WINDOWS:
        return
    kernel, job = _kernel(), _job()
    process = kernel.OpenProcess(0x101, 0, pid)  # PROCESS_SET_QUOTA | PROCESS_TERMINATE
    if process:
        if job:
            kernel.AssignProcessToJobObject(job, process)
        kernel.CloseHandle(process)
