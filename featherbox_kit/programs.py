"""Localiza e executa programas externos (ffmpeg, nvidia-smi...), com cancelamento."""

from __future__ import annotations

import codecs
import os
import queue
import re
import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

NO_WINDOW: int = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_WINDOWS = os.name == "nt"
_CHUNK = 64 * 1024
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
    cancel: threading.Event | None = None,
    timeout: float | None = None,
    cwd: Path | None = None,
) -> ProgramResult:
    """Executa e espera terminar. Bloqueia: rode fora da thread da interface.

    ``on_line`` recebe cada linha não vazia do stderr durante a execução, na thread de quem
    chamou. Código de saída diferente de zero não é erro aqui: confira ``returncode``.
    Nomes de arquivo vindos do usuário devem ser caminhos absolutos, para que um nome iniciado
    por "-" não seja lido como opção.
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

    deadline = None if timeout is None else time.monotonic() + timeout
    stdout: list[bytes] = []
    stderr: list[bytes] = []
    lines: queue.SimpleQueue[str] = queue.SimpleQueue()
    readers = [
        threading.Thread(target=_read, args=(process.stdout, stdout.append), daemon=True),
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
            if on_line:
                on_line(line)
        while on_line and not lines.empty():
            on_line(lines.get())
    except BaseException:  # inclui erro em on_line e Ctrl+C: nada fica rodando
        _kill_tree(process)
        raise
    finally:
        for reader, stream in zip(readers, (process.stdout, process.stderr), strict=True):
            reader.join(timeout=1)
            if not reader.is_alive():  # fechar durante uma leitura poderia travar
                stream.close()
    text = b"".join(stderr).decode("utf-8", "replace").replace("\r\n", "\n")
    return ProgramResult(process.returncode, b"".join(stdout), text)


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


def _read_lines(stream, blocks: list[bytes], lines: queue.SimpleQueue[str]) -> None:
    """Separa por quebra de linha e por retorno de carro (progresso do ffmpeg)."""
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    rest = ""

    def split(block: bytes) -> None:
        nonlocal rest
        blocks.append(block)
        *complete, rest = re.split(r"[\r\n]", rest + decoder.decode(block))
        for line in filter(str.strip, complete):
            lines.put(line)

    _read(stream, split)
    rest += decoder.decode(b"", final=True)
    if rest.strip():
        lines.put(rest)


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
