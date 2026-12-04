"""Execução de um comando já aprovado, com saída capturada. Sem Qt. Somente Windows.

Nada aqui decide executar: quem chama é a tela, depois da aprovação do usuário. O texto do
comando é o de ExecutionPlan.command, sem ajustes:
- PowerShell: argumento único de -Command;
- cmd, uma linha: entre as aspas do "/s /c" de um segundo cmd (ver abaixo);
- cmd, várias linhas: arquivo .cmd temporário em UTF-8 com esse conteúdo ("/c" ignoraria as
  demais linhas).

Antes dele vai só um preâmbulo fixo que põe em UTF-8 o console oculto do próprio processo filho
(a página de código do Windows não muda), para acentos não dependerem do idioma do sistema:
- PowerShell: _POWERSHELL_UTF8, na mesma linha (os números de linha dos erros não mudam). É
  omitido se o comando começa por "using" ou "param", que o PowerShell exige em primeiro lugar;
- cmd, várias linhas: "chcp.com 65001 &&", para o arquivo só ser lido se a troca der certo;
- cmd, uma linha: o cmd não relê a página de código no meio de uma linha, então um cmd externo
  faz a troca e abre o que roda o comando. O texto vai na variável de ambiente _CMD_VARIABLE,
  expandida com !…! (/v:on), depois da análise do cmd externo, que assim não o interpreta.
"""

from __future__ import annotations

import codecs
import ctypes
import os
import re
import subprocess
import threading
import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

from featherbox.tools.snippets import logic

_CMD_LINE_LIMIT = 8_191
_CMD_VARIABLE = "FEATHERBOX_CMD"
_POWERSHELL_FLAGS = ("-NoLogo", "-NoProfile", "-NonInteractive", "-Command")
_POWERSHELL_UTF8 = "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); "
# Instruções que só valem no começo do script (depois de comentários).
_POWERSHELL_MUST_BE_FIRST = re.compile(
    r"(?:\s|<#(?:[^#]|#(?!>))*#>|#[^\n]*(?:\n|\Z))*+(?:using\s|param\b|\[CmdletBinding\b)",
    re.IGNORECASE,
)
_MAX_BUFFER = 200_000
_FORCE_FLUSH_BYTES = 8_192
_IDLE_FLUSH_SECONDS = 0.4
_SCRIPT_NAME = "snippet.cmd"


def _system32(*parts: str) -> str:
    # Caminho completo: um executável homônimo na pasta atual ou no PATH não é usado.
    return os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", *parts)


@dataclass(frozen=True)
class ExecutionPlan:
    shell: str  # "powershell" | "cmd"
    command: str
    cwd: Path

    @property
    def executable(self) -> str:
        if self.shell == "powershell":
            return _system32("WindowsPowerShell", "v1.0", "powershell.exe")
        return _system32("cmd.exe")

    @property
    def uses_script_file(self) -> bool:
        return self.shell == "cmd" and "\n" in self.command

    @property
    def preamble(self) -> str:
        """Texto fixo que antecede o comando na chamada (ver o início do módulo)."""
        if self.shell == "powershell":
            return "" if _POWERSHELL_MUST_BE_FIRST.match(self.command) else _POWERSHELL_UTF8
        chcp = f'"{_system32("chcp.com")}" 65001>nul'
        return f"{chcp}&& " if self.uses_script_file else f"{chcp}& "

    def environment(self) -> dict[str, str] | None:
        """Ambiente do processo; None mantém o do aplicativo."""
        if self.shell == "cmd" and not self.uses_script_file:
            return {**os.environ, _CMD_VARIABLE: self.command}
        return None

    @property
    def invocation(self) -> str:
        """Como o comando será chamado, para mostrar ao usuário."""
        if self.shell == "powershell":
            flags = " ".join(_POWERSHELL_FLAGS)
            return f"{self.executable} {flags} {self.preamble}<comando acima>"
        if self.uses_script_file:
            return (
                f"{self.executable} /d /q /s /c {self.preamble}"
                "<arquivo .cmd temporário com o conteúdo acima> "
                "(valem as regras de arquivo em lote: em laços for use %%i)"
            )
        return (
            f'{self.executable} /d /v:on /s /c "{self.preamble}"{self.executable}" '
            f'/d /s /c "!{_CMD_VARIABLE}!"" (a variável contém o comando acima)'
        )

    def command_line(self, script: Path | None = None) -> list[str] | str:
        if self.shell == "powershell":
            return [self.executable, *_POWERSHELL_FLAGS, self.preamble + self.command]
        # String pronta (sem shell=True): o cmd não segue as regras de aspas de uma lista.
        if self.uses_script_file:
            if script is None:
                raise ValueError("comando de várias linhas exige o arquivo temporário")
            return f'"{self.executable}" /d /q /s /c "{self.preamble}"{script}""'
        inner = f'"{self.executable}" /d /s /c "!{_CMD_VARIABLE}!"'
        return f'"{self.executable}" /d /v:on /s /c "{self.preamble}{inner}"'

    def script_bytes(self) -> bytes:
        return (self.command.replace("\n", "\r\n") + "\r\n").encode("utf-8")


def build_plan(shell: str, text: str, cwd: Path | None = None) -> ExecutionPlan:
    if shell not in logic.SHELLS:
        raise logic.SnippetError("Este snippet é só texto: escolha PowerShell ou cmd para rodar.")
    plan = ExecutionPlan(shell, logic.prepare_command(text), cwd or Path.home())
    single_line = shell == "cmd" and not plan.uses_script_file
    # O cmd externo expande a variável dentro da própria linha: o limite vale para a soma.
    if single_line and len(plan.command_line()) + len(plan.command) > _CMD_LINE_LIMIT:
        raise logic.SnippetError("Linha longa demais para o cmd.")
    return plan


# -- saída --------------------------------------------------------------------
_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def _decode_line(data: bytes) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("oem", "replace")


def decode_output(data: bytes) -> str:
    text = "".join(_decode_line(line) for line in data.splitlines(keepends=True))
    text = _ANSI.sub("", text).replace("\r\n", "\n").replace("\r", "\n")
    return _CONTROL.sub("", text)


def _incomplete_utf8_tail(data: bytes) -> int:
    """Quantos bytes finais são o começo de um caractere UTF-8 que ainda não chegou inteiro."""
    decoder = codecs.getincrementaldecoder("utf-8")()
    try:
        decoder.decode(data[data.rfind(b"\n") + 1 :])
    except UnicodeDecodeError:
        return 0  # não é UTF-8
    return len(decoder.getstate()[0])


# -- árvore de processos ------------------------------------------------------
class _BasicLimits(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BasicLimits),
        ("IoInfo", ctypes.c_uint64 * 6),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


_EXTENDED_LIMIT_CLASS = 9
_KILL_ON_CLOSE = 0x2000


class _Job:
    """Job Object: permite encerrar o comando junto com tudo que ele abriu.

    Enquanto o comando roda, fechar o app (mesmo por falha) mata a árvore. Quando ele termina
    sozinho, release() solta os processos que o usuário pediu para abrir (ex.: um editor).
    """

    def __init__(self, process_handle: int) -> None:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateJobObjectW.restype = wintypes.HANDLE
        kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel.SetInformationJobObject.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self._kernel = kernel
        self._handle = kernel.CreateJobObjectW(None, None)
        if not self._handle:
            raise ctypes.WinError(ctypes.get_last_error())
        if not (
            self._set_flags(_KILL_ON_CLOSE)
            and kernel.AssignProcessToJobObject(self._handle, process_handle)
        ):
            error = ctypes.WinError(ctypes.get_last_error())
            kernel.CloseHandle(self._handle)
            raise error

    def _set_flags(self, flags: int) -> bool:
        limits = _ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = flags
        return bool(
            self._kernel.SetInformationJobObject(
                self._handle, _EXTENDED_LIMIT_CLASS, ctypes.byref(limits), ctypes.sizeof(limits)
            )
        )

    def terminate(self) -> None:
        if self._handle:
            self._kernel.TerminateJobObject(self._handle, 1)

    def release(self) -> None:
        if self._handle:
            self._set_flags(0)
            self._kernel.CloseHandle(self._handle)
            self._handle = None


class CommandRun:
    """Um processo em andamento. A tela consulta drain() e done periodicamente."""

    def __init__(
        self, plan: ExecutionPlan, temp_dir: Callable[[], AbstractContextManager[Path]]
    ) -> None:
        self.plan = plan
        self.exit_code: int | None = None
        self.stopped = False
        self._temp_factory = temp_dir
        self._temp: AbstractContextManager[Path] | None = None
        self._process: subprocess.Popen | None = None
        self._job: _Job | None = None
        self._lock = threading.Lock()
        self._pending = b""
        self._pending_since = 0.0
        self._output = ""
        self._closed = False
        self._done = threading.Event()

    @property
    def done(self) -> bool:
        return self._done.is_set()

    def start(self) -> None:
        """Levanta OSError se o processo não puder ser criado."""
        try:
            script = None
            if self.plan.uses_script_file:
                self._temp = self._temp_factory()
                script = self._temp.__enter__() / _SCRIPT_NAME
                script.write_bytes(self.plan.script_bytes())
            self._process = subprocess.Popen(
                self.plan.command_line(script),
                executable=self.plan.executable,
                cwd=self.plan.cwd,
                env=self.plan.environment(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                bufsize=0,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except BaseException:
            self._remove_temp()
            raise
        try:
            self._job = _Job(int(self._process._handle))
        except OSError:
            self._job = None
        reader = threading.Thread(target=self._read, daemon=True)
        reader.start()
        threading.Thread(target=self._wait, args=(reader,), daemon=True).start()

    def _read(self) -> None:
        stream = self._process.stdout
        try:
            while chunk := stream.read(65536):
                self._feed(chunk)
        except (OSError, ValueError):
            pass
        stream.close()

    def _wait(self, reader: threading.Thread) -> None:
        code = self._process.wait()
        # Um programa aberto pelo comando pode herdar a saída e mantê-la aberta: não espere.
        reader.join(timeout=1.0)
        with self._lock:
            self._flush_pending()
            self._closed = True
            self.exit_code = code
            if self._job:
                self._job.release()
        self._remove_temp()
        self._done.set()

    def _feed(self, chunk: bytes) -> None:
        with self._lock:
            if self._closed:
                return
            self._pending += chunk
            cut = max(
                self._pending.rfind(b"\n"), self._pending.rfind(b"\r", 0, len(self._pending) - 1)
            )
            if cut >= 0:
                complete, self._pending = self._pending[: cut + 1], self._pending[cut + 1 :]
                self._append(decode_output(complete))
            if len(self._pending) > _FORCE_FLUSH_BYTES:
                self._flush_pending(keep_partial=True)
            self._pending_since = time.monotonic()

    def _flush_pending(self, keep_partial: bool = False) -> None:
        keep = _incomplete_utf8_tail(self._pending) if keep_partial else 0
        cut = len(self._pending) - keep
        if cut:
            self._append(decode_output(self._pending[:cut]))
            self._pending = self._pending[cut:]

    def _append(self, text: str) -> None:
        self._output += text
        if len(self._output) > _MAX_BUFFER:
            self._output = "[… saída omitida …]\n" + self._output[-_MAX_BUFFER:]

    def drain(self) -> str:
        """Saída nova desde a última chamada."""
        with self._lock:
            if self._pending and time.monotonic() - self._pending_since > _IDLE_FLUSH_SECONDS:
                self._flush_pending(keep_partial=True)
            text, self._output = self._output, ""
        return text

    def wait(self, timeout: float | None = None) -> bool:
        return self._done.wait(timeout)

    def stop(self) -> None:
        """Encerra o comando e os processos que ele criou."""
        with self._lock:
            if self._process is None or self._closed:
                return
            self.stopped = True
            if self._job:
                self._job.terminate()
            else:
                subprocess.run(
                    [_system32("taskkill.exe"), "/T", "/F", "/PID", str(self._process.pid)],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                    timeout=15,
                    check=False,
                )

    def _remove_temp(self) -> None:
        temp, self._temp = self._temp, None
        if temp is not None:
            temp.__exit__(None, None, None)
