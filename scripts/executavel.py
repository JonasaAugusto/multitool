"""Abre o executável longe da tela do usuário e vigia o que ele faz. Só Windows, sem dependências.

    python scripts/executavel.py provar Featherbox.exe --saida PASTA [--modelos PASTA]

O programa roda em outra área de trabalho do Windows, criada aqui e nunca mostrada, com pastas de
dados novas e sem as chaves do ambiente. Ele e tudo o que abrir ficam presos a um grupo de
processos que termina junto com este script: nenhum outro processo do computador é encerrado.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from ctypes import wintypes
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

INTERVAL = 0.02  # segundos entre as amostras do vigia
GRACE = 10.0  # segundos para os processos filhos saírem depois do principal

_REMOVED = re.compile(
    r"^(PYTHON.*|VIRTUAL_ENV.*|FEATHERBOX_.*|DEEPSEEK_.*|GOOGLE_.*|QT_.*|HF_.*"
    r"|.*(KEY|TOKEN|SECRET|PASSW|SENHA|CREDENTIAL).*)$"
)
_CONSOLES = {"ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS"}  # clássico e Terminal
# Indicador de teclado que o Windows põe em quem tem janela numa área de trabalho sem barra.
_INDICATORS = {"UAC_InputIndicatorOverlayWnd", "UAC Input Indicator"}
_DIALOG = "#32770"  # caixa do próprio Windows: é como o executável mostra um erro fatal


class RunError(Exception):
    """O programa não foi aberto, ou precisou ser encerrado na hora."""


# -- pastas e ambiente ---------------------------------------------------------
def real_data_dirs() -> list[Path]:
    """Onde podem estar os dados do usuário. Só monta os caminhos; não olha o que há neles."""
    found = [Path.home() / "AppData" / "Local" / "Featherbox"]
    if os.environ.get("LOCALAPPDATA"):
        found.append(Path(os.environ["LOCALAPPDATA"]) / "Featherbox")
    if os.environ.get("FEATHERBOX_DATA_DIR"):
        found.append(Path(os.environ["FEATHERBOX_DATA_DIR"]))
    if sys.platform == "win32":  # vale mesmo que LOCALAPPDATA já esteja desviado
        buffer = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 0x1C, None, 0, buffer) == 0:
            found.append(Path(buffer.value) / "Featherbox")
    return [path.resolve() for path in found]


def refuse_real_data(folder: Path) -> None:
    folder = folder.resolve()
    for real in real_data_dirs():
        if folder.is_relative_to(real) or real.is_relative_to(folder):
            raise RunError(f"A pasta {folder} alcança os dados do usuário. Nada foi aberto.")


def refuse_env_file(command: Sequence[str]) -> None:
    for item in command:
        if Path(item).is_file() and (Path(item).parent / ".env").exists():
            raise RunError(f"Há um .env ao lado de {Path(item).name}. Nada foi aberto.")


def isolated_environment(folder: Path, extra: Mapping[str, str] | None = None) -> dict[str, str]:
    """O ambiente atual sem chaves e com todas as pastas de dados dentro de ``folder``."""
    env = {name: value for name, value in os.environ.items() if not _REMOVED.match(name.upper())}
    places = {
        "FEATHERBOX_DATA_DIR": "dados",
        "LOCALAPPDATA": "local",
        "APPDATA": "roaming",
        "TEMP": "temp",
        "TMP": "temp",
        "HF_HOME": "hf",
    }
    for name, place in places.items():
        path = folder / place
        refuse_real_data(path)
        path.mkdir(parents=True, exist_ok=True)
        env[name] = str(path)
    return env | dict(extra or {})


# -- Windows -------------------------------------------------------------------
class _Startup(ctypes.Structure):  # STARTUPINFOW
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("reserved", wintypes.LPWSTR),
        ("desktop", wintypes.LPWSTR),
        ("title", wintypes.LPWSTR),
        *((name, wintypes.DWORD) for name in ("x", "y", "width", "height", "columns", "lines")),
        ("fill", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("show", wintypes.WORD),
        ("reserved_size", wintypes.WORD),
        ("reserved_data", ctypes.c_void_p),
        *((name, wintypes.HANDLE) for name in ("stdin", "stdout", "stderr")),
    ]


class _Process(ctypes.Structure):  # PROCESS_INFORMATION
    _fields_ = [
        ("process", wintypes.HANDLE),
        ("thread", wintypes.HANDLE),
        ("pid", wintypes.DWORD),
        ("tid", wintypes.DWORD),
    ]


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


class _JobCount(ctypes.Structure):  # JOBOBJECT_BASIC_ACCOUNTING_INFORMATION
    _fields_ = [
        ("times", ctypes.c_int64 * 4),
        *((name, wintypes.DWORD) for name in ("faults", "total", "active", "terminated")),
    ]


class _JobList(ctypes.Structure):  # JOBOBJECT_BASIC_PROCESS_ID_LIST
    _fields_ = [
        ("assigned", wintypes.DWORD),
        ("listed", wintypes.DWORD),
        ("pids", ctypes.c_size_t * 1024),
    ]


if sys.platform == "win32":
    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _user = ctypes.WinDLL("user32", use_last_error=True)
    _EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    _H, _D, _P, _B = wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.BOOL
    _S = wintypes.LPCWSTR
    for _library, _name, _result, *_arguments in (
        (_kernel, "CreateProcessW", _B, _S, _P, _P, _P, _B, _D, _P, _S, _P, _P),
        (_kernel, "CreateJobObjectW", _H, _P, _S),
        (_kernel, "SetInformationJobObject", _B, _H, ctypes.c_int, _P, _D),
        (_kernel, "QueryInformationJobObject", _B, _H, ctypes.c_int, _P, _D, _P),
        (_kernel, "AssignProcessToJobObject", _B, _H, _H),
        (_kernel, "TerminateJobObject", _B, _H, wintypes.UINT),
        (_kernel, "TerminateProcess", _B, _H, wintypes.UINT),
        (_kernel, "ResumeThread", _D, _H),
        (_kernel, "WaitForSingleObject", _D, _H, _D),
        (_kernel, "GetExitCodeProcess", _B, _H, _P),
        (_kernel, "OpenProcess", _H, _D, _B, _D),
        (_kernel, "QueryFullProcessImageNameW", _B, _H, _D, _P, _P),
        (_kernel, "CloseHandle", _B, _H),
        (_kernel, "GetCurrentThreadId", _D),
        (_user, "CreateDesktopW", _H, _S, _P, _P, _D, _D, _P),
        (_user, "CloseDesktop", _B, _H),
        (_user, "GetThreadDesktop", _H, _D),
        (_user, "GetProcessWindowStation", _H),
        (_user, "GetUserObjectInformationW", _B, _H, ctypes.c_int, _P, _D, _P),
        (_user, "EnumDesktopWindows", _B, _H, _EnumProc, wintypes.LPARAM),
        (_user, "IsWindowVisible", _B, wintypes.HWND),
        (_user, "GetWindowThreadProcessId", _D, wintypes.HWND, _P),
        (_user, "GetClassNameW", ctypes.c_int, wintypes.HWND, _P, ctypes.c_int),
        (_user, "InternalGetWindowText", ctypes.c_int, wintypes.HWND, _P, ctypes.c_int),
    ):
        _function = getattr(_library, _name)
        _function.restype, _function.argtypes = _result, _arguments


def _check(result: Any, action: str) -> Any:
    if not result:
        raise RunError(f"O Windows não deixou {action} (erro {ctypes.get_last_error()}).")
    return result


def _station_name() -> str:
    buffer = ctypes.create_unicode_buffer(256)
    station = _user.GetProcessWindowStation()
    _check(
        _user.GetUserObjectInformationW(station, 2, buffer, ctypes.sizeof(buffer), None),
        "ler a estação de janelas",
    )
    return buffer.value


def current_desktop() -> Any:
    """A área de trabalho deste script: quando ele roda na sessão do usuário, é a tela dele."""
    return _user.GetThreadDesktop(_kernel.GetCurrentThreadId())


def visible_windows(desktop: Any) -> list[tuple[int, int]]:
    """(janela, processo) de cada janela visível de primeiro nível da área de trabalho."""
    found: list[tuple[int, int]] = []

    @_EnumProc
    def add(window: int, _: int) -> bool:
        if _user.IsWindowVisible(window):
            pid = wintypes.DWORD()
            _user.GetWindowThreadProcessId(window, ctypes.byref(pid))
            found.append((window, pid.value))
        return True

    _user.EnumDesktopWindows(desktop, add, 0)
    return found


def _window_text(function: str, window: int) -> str:
    buffer = ctypes.create_unicode_buffer(256)
    getattr(_user, function)(window, buffer, len(buffer))
    return buffer.value


def _process_name(pid: int) -> str:
    handle = _kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return "?"
    try:
        buffer, size = ctypes.create_unicode_buffer(32768), wintypes.DWORD(32768)
        found = _kernel.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size))
        return Path(buffer.value).name if found else "?"
    finally:
        _kernel.CloseHandle(handle)


def _new_job() -> Any:
    job = _check(_kernel.CreateJobObjectW(None, None), "criar o grupo de processos")
    # KILL_ON_JOB_CLOSE, sem permissão de saída do grupo.
    limits = _JobLimits(flags=0x2000)
    # Sem ler nem gravar a área de transferência, que é comum a todas as áreas de trabalho, sem
    # trocar de área, mudar o vídeo ou os ajustes do sistema, nem encerrar a sessão.
    screen = wintypes.DWORD(0x2 | 0x4 | 0x8 | 0x10 | 0x40 | 0x80)
    for kind, value in ((9, limits), (4, screen)):
        if not _kernel.SetInformationJobObject(
            job, kind, ctypes.byref(value), ctypes.sizeof(value)
        ):
            error = ctypes.get_last_error()
            _kernel.CloseHandle(job)
            raise RunError(f"O Windows não deixou limitar o grupo de processos (erro {error}).")
    return job


@dataclass
class Running:
    """O programa aberto. ``desktop`` é a área de trabalho criada só para ele."""

    pid: int
    process: Any
    job: Any
    desktop: Any
    started: float

    def alive(self) -> bool:
        return _kernel.WaitForSingleObject(self.process, 0) != 0

    def exit_code(self) -> int | None:
        code = wintypes.DWORD()
        _kernel.GetExitCodeProcess(self.process, ctypes.byref(code))
        return None if self.alive() else ctypes.c_int32(code.value).value

    def pids(self) -> list[int]:
        data = _JobList()
        _kernel.QueryInformationJobObject(
            self.job, 3, ctypes.byref(data), ctypes.sizeof(data), None
        )
        return list(data.pids[: data.listed])

    def total(self) -> int:
        """Quantos processos já existiram, inclusive os que o vigia não chegou a ver."""
        data = _JobCount()
        _kernel.QueryInformationJobObject(
            self.job, 1, ctypes.byref(data), ctypes.sizeof(data), None
        )
        return data.total

    def end(self) -> None:
        """Encerra o que ainda estiver no grupo, e só isso."""
        _kernel.TerminateJobObject(self.job, 1)
        deadline = time.monotonic() + 5
        while self.pids() and time.monotonic() < deadline:
            time.sleep(INTERVAL)
        _kernel.WaitForSingleObject(self.process, 5000)  # sai da lista pouco antes de acabar


@contextmanager
def opened(command: Sequence[str], env: Mapping[str, str], cwd: Path) -> Iterator[Running]:
    """Abre o programa em outra área de trabalho; na saída, encerra o que ele deixou."""
    if sys.platform != "win32":
        raise RunError("Só funciona no Windows.")
    data = env.get("FEATHERBOX_DATA_DIR")
    if not data:
        raise RunError("Falta a pasta de dados de teste. Nada foi aberto.")
    refuse_real_data(Path(data))
    refuse_env_file(command)

    name = f"featherbox-{uuid.uuid4().hex[:12]}"
    desktop = _check(
        _user.CreateDesktopW(name, None, None, 0, 0x10000000, None),  # GENERIC_ALL
        "criar a área de trabalho separada",
    )
    job = info = None
    try:
        job = _new_job()
        startup = _Startup(cb=ctypes.sizeof(_Startup), desktop=f"{_station_name()}\\{name}")
        startup.flags = 0x80  # STARTF_FORCEOFFFEEDBACK: não mexe no cursor do usuário
        block = "".join(f"{key}={env[key]}\0" for key in sorted(env, key=str.upper)) + "\0"
        started = time.perf_counter()
        info = _Process()
        # Um programa que quebre não pode abrir a caixa de erro do Windows; os filhos herdam isto.
        previous = _kernel.SetErrorMode(0x1 | 0x2)
        try:
            created = _kernel.CreateProcessW(
                str(command[0]),
                ctypes.create_unicode_buffer(subprocess.list2cmdline([str(c) for c in command])),
                None,
                None,
                False,
                0x4 | 0x400 | 0x8000000,  # suspenso, ambiente em Unicode, sem console
                ctypes.create_unicode_buffer(block),
                str(cwd),
                ctypes.byref(startup),
                ctypes.byref(info),
            )
            error = ctypes.get_last_error()
        finally:
            _kernel.SetErrorMode(previous)
        if not created:
            raise RunError(f"O Windows não abriu {Path(command[0]).name} (erro {error}).")
        if not _kernel.AssignProcessToJobObject(job, info.process):
            error = ctypes.get_last_error()
            _kernel.TerminateProcess(info.process, 1)  # ainda suspenso: não chegou a rodar
            raise RunError(f"O Windows não deixou prender o programa ao grupo (erro {error}).")
        running = Running(info.pid, info.process, job, desktop, started)
        try:
            _kernel.ResumeThread(info.thread)
            yield running
        finally:
            running.end()
    finally:
        for handle in (info and info.thread, info and info.process, job):
            if handle:
                _kernel.CloseHandle(handle)
        _user.CloseDesktop(desktop)


# -- vigia ---------------------------------------------------------------------
@dataclass(frozen=True)
class Window:
    pid: int
    process: str
    kind: str  # classe da janela no Windows
    title: str
    seconds: float  # desde a abertura do programa
    on_user_desktop: bool = False


class Watcher:
    """Anota as janelas e os processos do programa enquanto ele roda."""

    def __init__(self, running: Running) -> None:
        self.running = running
        self.windows: dict[tuple[int, int], Window] = {}
        self.names: dict[int, str] = {}
        self.most = self.total = 0
        self.leftovers: list[dict[str, Any]] = []
        self.timed_out = False
        self._current = current_desktop()
        self._seen = {window for window, _ in visible_windows(self._current)}

    def sample(self) -> None:
        pids = self.running.pids()
        self.most = max(self.most, len(pids))
        self.total = self.running.total()
        for pid in pids:
            if self.names.get(pid, "?") == "?":
                self.names[pid] = _process_name(pid)
        for window, pid in visible_windows(self._current):
            if pid in pids:
                self._note(window, pid, on_user_desktop=True)
                self.running.end()
                return
            if window not in self._seen:
                self._seen.add(window)
                # Um console aberto por um filho pode ir parar no Terminal, que é outro processo e
                # usa a tela do usuário. Das outras janelas dele, nada é lido.
                if _window_text("GetClassNameW", window) in _CONSOLES:
                    self._note(window, pid, on_user_desktop=True)
        for window, pid in visible_windows(self.running.desktop):
            self._note(window, pid, on_user_desktop=False)

    def _note(self, window: int, pid: int, *, on_user_desktop: bool) -> None:
        if (window, pid) in self.windows:
            return
        kind = _window_text("GetClassNameW", window)
        if kind in _INDICATORS:
            return
        self.windows[window, pid] = Window(
            pid,
            self.names.get(pid) or _process_name(pid),
            kind,
            "" if on_user_desktop else _window_text("InternalGetWindowText", window),
            round(time.perf_counter() - self.running.started, 3),
            on_user_desktop,
        )

    def watch(self, seconds: float, until: Callable[[], bool] = lambda: False) -> bool:
        """Vigia até ``until``, o fim do programa ou o prazo. Devolve se ``until`` aconteceu."""
        end = time.monotonic() + seconds
        while True:
            alive = self.running.alive()
            self.sample()
            if until():
                return True
            if not alive or time.monotonic() >= end:
                return False
            time.sleep(INTERVAL)

    def follow(self, limit: float, grace: float = GRACE) -> None:
        """Vigia até o programa terminar e mais ``grace`` segundos para os filhos dele saírem."""
        self.watch(limit)
        if self.running.alive():
            self.timed_out = True
            self.running.end()
            return
        end = time.monotonic() + grace
        while self.running.pids() and time.monotonic() < end:
            self.sample()
            time.sleep(INTERVAL)
        self.leftovers = [
            {"pid": pid, "processo": self.names.get(pid) or _process_name(pid)}
            for pid in self.running.pids()
        ]

    def problems(self) -> list[str]:
        found = []
        for window in self.windows.values():
            who = f"{window.process} ({window.pid})"
            if window.on_user_desktop and window.pid in self.names:
                found.append(f"{who} abriu uma janela na tela do usuário e foi encerrado.")
            elif window.on_user_desktop:
                found.append(f"Surgiu um terminal na tela do usuário durante a prova: {who}.")
            elif window.kind in _CONSOLES:
                found.append(f"Janela de console aberta por {who}.")
            elif window.kind == _DIALOG:
                found.append(f"Caixa de aviso do Windows aberta por {who}: {window.title!r}.")
            elif window.pid != self.running.pid:
                found.append(f"Janela {window.title!r} aberta por outro processo: {who}.")
        found += [
            f"Processo vivo depois do fim: {item['processo']} ({item['pid']})."
            for item in self.leftovers
        ]
        if self.timed_out:
            found.append("O programa não terminou no prazo e foi encerrado.")
        return found

    def report(self) -> dict[str, Any]:
        names = {"pid": "pid", "process": "processo", "kind": "classe", "title": "titulo"}
        names |= {"seconds": "segundos", "on_user_desktop": "na_tela_do_usuario"}
        return {
            "principal": self.running.pid,
            "janelas": [
                {names[key]: value for key, value in asdict(window).items()}
                for window in self.windows.values()
            ],
            "processos": {
                "maximo_ao_mesmo_tempo": self.most,
                "total": self.total,
                "vistos": [{"pid": pid, "processo": name} for pid, name in self.names.items()],
                "restantes": self.leftovers,
            },
            "problemas": self.problems(),
        }


# -- provar --------------------------------------------------------------------
_MODELS = "FEATHERBOX_TESTE_MODELOS"
_WHISPER = "FEATHERBOX_TEST_WHISPER_MODEL"
_AUDIO = "FEATHERBOX_TEST_WHISPER_AUDIO"


def _command(program: Path) -> list[str]:
    if not program.is_file():
        raise RunError(f"{program} não existe.")
    return [str(program.resolve())]


def _model_variables(models: Path | None, audio: Path | None) -> dict[str, str]:
    """As opções valem mais que o ambiente. Só caminhos: nada é baixado."""
    found = {name: os.environ[name] for name in (_MODELS, _WHISPER, _AUDIO) if os.environ.get(name)}
    if models:
        if not models.is_dir():
            raise RunError(f"A pasta de modelos {models} não existe.")
        found[_MODELS] = str(models.resolve())
        whisper = models.resolve() / "transcricao" / "large-v3"
        if (whisper / "model.bin").is_file():
            found[_WHISPER] = str(whisper)
    if audio:
        if not audio.is_file():
            raise RunError(f"O áudio {audio} não existe.")
        found[_AUDIO] = str(audio.resolve())
    for path in found.values():
        refuse_real_data(Path(path))
    return found


def _read_report(file: Path) -> tuple[dict[str, Any] | None, list[str]]:
    try:
        report = json.loads(file.read_text("utf-8"))
    except FileNotFoundError:
        return None, ["O autoteste não gravou o relatorio.json."]
    except (OSError, ValueError):
        return None, ["O relatorio.json do autoteste está ilegível."]
    if not isinstance(report, dict):
        return None, ["O relatorio.json do autoteste está ilegível."]
    if report.get("ok") is True:
        return report, []
    steps = report.get("etapas") or {}
    failed = [name for name, step in steps.items() if not step.get("ok")]
    return report, [f"O autoteste reprovou: {', '.join(failed) or report.get('erro', '?')}."]


def prove(
    program: Path,
    output: Path,
    models: Path | None = None,
    audio: Path | None = None,
    limit: float = 900,
    grace: float = GRACE,
) -> dict[str, Any]:
    """Roda o autoteste do executável sob vigia e grava prova.json em ``output``."""
    command = _command(program)
    variables = _model_variables(models, audio)
    refuse_real_data(output)
    results = output.resolve() / "autoteste"
    results.mkdir(parents=True, exist_ok=True)
    (results / "relatorio.json").unlink(missing_ok=True)  # o de uma prova anterior não vale
    with tempfile.TemporaryDirectory(prefix="fb-exe-", ignore_cleanup_errors=True) as folder:
        env = isolated_environment(Path(folder), variables)
        with opened([*command, "--autoteste", str(results)], env, Path(folder)) as running:
            watcher = Watcher(running)
            watcher.follow(limit, grace)
            seconds = time.perf_counter() - running.started
            code = running.exit_code()
    seen = watcher.report()
    report, problems = _read_report(results / "relatorio.json")
    problems += seen.pop("problemas")
    if code != 0 and not problems:
        problems.append(f"O autoteste saiu com o código {code}.")
    proof = {
        "aprovado": not problems,
        "problemas": problems,
        "executavel": str(program.resolve()),
        "segundos": round(seconds, 1),
        "codigo_de_saida": code,
        **seen,
        "autoteste": report,
    }
    _write_json(output / "prova.json", proof)
    return proof


def _write_json(file: Path, data: dict[str, Any]) -> None:
    file.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", "utf-8")


# -- linha de comando ----------------------------------------------------------
def _positive(text: str) -> float:
    value = float(text)
    if not 0 < value < float("inf"):
        raise argparse.ArgumentTypeError("use um número maior que zero")
    return value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Prova o executável fora da tela do usuário, com dados novos.",
        epilog="Sai com 0 se tudo passou, 1 se algo reprovou e 2 se nada pôde ser aberto.",
    )
    commands = parser.add_subparsers(dest="action", required=True)
    proving = commands.add_parser("provar", help="roda o autoteste e vigia janelas e processos")
    proving.add_argument("programa", type=Path, help="o Featherbox.exe a provar")
    proving.add_argument("--saida", type=Path, required=True, help="pasta do prova.json")
    proving.add_argument("--modelos", type=Path, help="uma pasta por ferramenta; nada é baixado")
    proving.add_argument("--audio", type=Path, help="fala em WAV, para as provas de transcrição")
    proving.add_argument("--limite", type=_positive, default=900, help="segundos (padrão: 900)")
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    options = _parser().parse_args(argv)
    try:
        result = prove(
            options.programa, options.saida, options.modelos, options.audio, options.limite
        )
        print(f"{'Aprovado' if result['aprovado'] else 'Reprovado'} em {result['segundos']} s.")
        file = options.saida / "prova.json"
    except (RunError, OSError) as error:
        print(error, file=sys.stderr)
        return 2
    for problem in result["problemas"]:
        print(f"- {problem}")
    print(f"Detalhes: {file.resolve()}")
    return 1 if result["problemas"] else 0


if __name__ == "__main__":
    sys.exit(main())
