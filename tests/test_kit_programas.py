"""Execução de programas externos pelo kit. O próprio Python faz o papel do programa."""

from __future__ import annotations

import ctypes
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from featherbox.core.staging import StagingError
from featherbox_kit import programs
from featherbox_kit.files import FileError
from featherbox_kit.programs import (
    ProgramCancelled,
    ProgramError,
    find_program,
    run_program,
    start_detached,
)


def python(code: str, *args: str) -> list[str]:
    return [sys.executable, "-c", code, *args]


# Pai que abre um neto, avisa o PID do neto e fica parado junto com ele.
FAMILY = """
import subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
print(child.pid, file=sys.stderr, flush=True)
time.sleep(60)
"""


def is_running(pid: int) -> bool:
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        return True
    listing = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"], capture_output=True
    ).stdout
    return f'"{pid}"'.encode() in listing


def wait_gone(pid: int) -> bool:
    limit = time.monotonic() + 3
    while time.monotonic() < limit:
        if not is_running(pid):
            return True
        time.sleep(0.1)
    return False


@pytest.mark.parametrize("command", ["ffmpeg -version", b"ffmpeg"])
def test_refuses_single_string(command):
    with pytest.raises(TypeError):
        run_program(command)


def test_arguments_are_literal_and_nonzero_exit_is_returned():
    tricky = 'a b & echo "x" | %PATH% $(id) ção'
    code = "import sys; sys.stdout.buffer.write(sys.argv[1].encode()); sys.exit(3)"
    result = run_program(python(code, tricky))
    assert result.returncode == 3
    assert result.stdout.decode() == tricky


def test_large_outputs_do_not_block():
    code = (
        "import sys\n"
        "for _ in range(64):\n"
        "    sys.stdout.buffer.write(bytes(range(256)) * 256)\n"
        "    sys.stderr.write(('x' * 99 + '\\n') * 640)\n"
    )
    result = run_program(python(code), timeout=60)
    assert result.returncode == 0
    assert result.stdout == bytes(range(256)) * 256 * 64
    # Das mensagens, fica o final, com linhas inteiras.
    assert 1024 * 1024 - 100 <= len(result.stderr) < 1024 * 1024 + 2 * 64 * 1024
    assert set(result.stderr.splitlines()) == {"x" * 99}


def test_endless_messages_keep_the_end_and_every_line_is_delivered():
    code = (
        "import sys\n"
        "for number in range(60_000):\n"
        "    sys.stderr.write(f'aviso {number:06} ' + 'é' * 40 + '\\n')\n"
        "sys.stderr.write('No space left on device\\n'); sys.exit(1)\n"
    )
    program = [sys.executable, "-X", "utf8", "-c", code]
    seen = []
    result = run_program(program, on_line=seen.append, timeout=60)
    lines = result.stderr.splitlines()
    assert result.returncode == 1 and lines[-1] == "No space left on device"
    assert len(result.stderr.encode()) < 1024 * 1024 + 2 * 64 * 1024
    assert len(seen) == 60_001 and lines == seen[-len(lines) :]


@pytest.mark.parametrize("end", ["", "\n"])
def test_a_single_huge_line_does_not_grow_forever_nor_get_lost(end):
    code = f"import sys; sys.stderr.write('x' * 3_000_000 + 'fim' + {end!r})"
    seen = []
    result = run_program(python(code), on_line=seen.append, timeout=60)
    assert result.stderr.strip().endswith("xfim")
    assert len(result.stderr) < 1024 * 1024 + 2 * 64 * 1024
    assert len(seen) == 1 and seen[0].endswith("xfim") and len(seen[0]) <= 1024 * 1024 + 64 * 1024


def test_large_output_can_be_handed_over_instead_of_kept():
    code = "import sys; sys.stdout.buffer.write(b'x' * 3_000_000); sys.exit(4)"
    blocks: list[bytes] = []
    result = run_program(python(code), on_output=blocks.append)
    assert (result.returncode, result.stdout) == (4, b"")
    assert b"".join(blocks) == b"x" * 3_000_000


def test_lines_arrive_during_execution():
    code = (
        "import sys, time\n"
        "out = sys.stderr.buffer\n"
        "for part in (b'tempo=1\\r', b'tempo=2\\r', 'ação\\r\\n'.encode(), b'fim'):\n"
        "    out.write(part); out.flush(); time.sleep(0.4)\n"
    )
    seen = []
    result = run_program(python(code), on_line=lambda line: seen.append((line, time.monotonic())))
    assert [line for line, _ in seen] == ["tempo=1", "tempo=2", "ação", "fim"]
    assert seen[-2][1] - seen[0][1] > 0.4
    assert "ação" in result.stderr


def test_program_that_closes_the_messages_early_is_still_awaited():
    """O fim das mensagens não é o fim do programa, e não chega a quem recebe as linhas."""
    code = (
        "import os, sys, time\n"
        "sys.stderr.write('única'); sys.stderr.flush(); os.close(2)\n"
        "time.sleep(0.5); sys.stdout.write('depois'); sys.stdout.flush(); os._exit(4)\n"
    )
    seen = []
    result = run_program(python(code), on_line=seen.append)
    assert (result.returncode, result.stdout, len(seen)) == (4, b"depois", 1)
    assert run_program(python(code)).stdout == b"depois"


def test_cancel_ends_whole_tree():
    cancel = threading.Event()
    pids, moment = [], []

    def on_line(line):
        pids.append(int(line))
        moment.append(time.monotonic())
        cancel.set()

    with pytest.raises(ProgramCancelled):
        run_program(python(FAMILY), on_line=on_line, cancel=cancel)
    assert time.monotonic() - moment[0] < 3
    assert wait_gone(pids[0])


def test_cancel_before_start():
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(ProgramCancelled):
        run_program(["programa-que-nao-existe"], cancel=cancel)


def test_timeout_ends_whole_tree():
    pids = []
    with pytest.raises(ProgramError, match="demorou") as caught:
        run_program(python(FAMILY), on_line=lambda line: pids.append(int(line)), timeout=2)
    assert not isinstance(caught.value, ProgramCancelled)
    assert wait_gone(pids[0])


def test_error_in_callback_ends_program():
    pids = []

    def on_line(line):
        pids.append(int(line))
        raise RuntimeError("tela fechada")

    with pytest.raises(RuntimeError):
        run_program(python(FAMILY), on_line=on_line)
    assert wait_gone(pids[0])


# App que usa o kit; o programa e o que ele abriu avisam os números dos processos.
APP = """
import sys
from featherbox_kit.programs import run_program
code = sys.argv[1]
run_program([sys.executable, "-c", code], on_line=lambda line: print(line, flush=True))
"""
SPEAKING_FAMILY = "import os, sys\nprint(os.getpid(), file=sys.stderr, flush=True)" + FAMILY


def crash(code: str) -> list[int]:
    """Encerra à força o app no meio do trabalho; devolve os processos que ele tinha aberto."""
    root = Path(programs.__file__).parents[1]
    command = [sys.executable, "-c", APP, code]
    with subprocess.Popen(command, cwd=root, stdout=subprocess.PIPE) as app:
        pids = [int(app.stdout.readline()) for _ in range(2)]
        assert all(map(is_running, pids))
        app.kill()
    return pids


@pytest.fixture
def leftovers():
    pids: list[int] = []
    yield pids
    for pid in filter(is_running, pids):
        os.kill(pid, signal.SIGTERM)


windows_only = pytest.mark.skipif(os.name != "nt", reason="a proteção usa um recurso do Windows")


@windows_only
def test_nothing_outlives_a_crashed_app(leftovers):
    leftovers += crash(SPEAKING_FAMILY)
    assert all(map(wait_gone, leftovers))


@windows_only
def test_program_that_asks_to_leave_the_group_still_can(leftovers):
    leave = SPEAKING_FAMILY.replace('sleep(60)"])', 'sleep(60)"], creationflags=0x1000000)')
    assert leave != SPEAKING_FAMILY  # CREATE_BREAKAWAY_FROM_JOB
    leftovers += crash(leave)
    assert wait_gone(leftovers[0])
    assert is_running(leftovers[1])


@windows_only
def test_work_goes_on_when_the_system_refuses_the_group(monkeypatch):
    monkeypatch.setattr(programs, "_job", lambda: None)
    assert run_program(python("print(1)")).stdout.strip() == b"1"


@windows_only
def test_program_left_behind_lives_while_the_app_does(leftovers):
    """O fim normal do programa não encerra o que ele deixou aberto; isso não mudou."""
    code = (
        "import subprocess, sys\n"
        "quiet = dict.fromkeys(('stdin', 'stdout', 'stderr'), subprocess.DEVNULL)\n"
        "wait = [sys.executable, '-c', 'import time; time.sleep(60)']\n"
        "print(subprocess.Popen(wait, **quiet).pid)\n"
    )
    leftovers.append(int(run_program(python(code), timeout=30).stdout))
    assert is_running(leftovers[0])


def test_missing_program(tmp_path):
    with pytest.raises(ProgramError):
        run_program(["programa-que-nao-existe"])
    with pytest.raises(ProgramError):
        run_program([str(tmp_path / "nada.exe")])


@pytest.mark.skipif(os.name != "nt", reason="regra do Windows")
def test_batch_script_is_refused(tmp_path):
    script = tmp_path / "ferramenta.cmd"
    script.write_text("@echo oi", encoding="ascii")
    with pytest.raises(ProgramError, match="lote"):
        run_program([str(script)])


def test_find_program(tmp_path):
    suffix = ".exe" if os.name == "nt" else ""
    folder = tmp_path / "bin"
    folder.mkdir()
    program = folder / f"exemplo{suffix}"
    program.write_bytes(b"")
    program.chmod(0o755)
    found = find_program("exemplo", {"PATH": str(folder)})
    assert found and os.path.normcase(found) == os.path.normcase(str(program))
    assert find_program("exemplo", {"PATH": "."}) is None

    links = tmp_path / "Microsoft" / "WinGet" / "Links"
    links.mkdir(parents=True)
    (links / "outro.exe").write_bytes(b"")
    env = {"PATH": "", "LOCALAPPDATA": str(tmp_path)}
    assert find_program("outro", env) == str(links / "outro.exe")


@pytest.mark.skipif(os.name != "nt", reason="atalhos .cmd são do Windows")
def test_executable_is_preferred_to_the_shortcut(tmp_path):
    shortcuts, real = tmp_path / "atalhos", tmp_path / "real"
    links = tmp_path / "Microsoft" / "WinGet" / "Links"
    for folder in (shortcuts, real, links):
        folder.mkdir(parents=True)
    (shortcuts / "exemplo.cmd").write_bytes(b"")
    env = {"PATH": str(shortcuts), "LOCALAPPDATA": str(tmp_path)}
    assert find_program("exemplo", env).lower().endswith("exemplo.cmd")  # não há outro
    (links / "exemplo.exe").write_bytes(b"")
    assert find_program("exemplo", env) == str(links / "exemplo.exe")
    (real / "exemplo.exe").write_bytes(b"")
    found = find_program("exemplo", {**env, "PATH": os.pathsep.join((str(shortcuts), str(real)))})
    assert os.path.normcase(found) == os.path.normcase(str(real / "exemplo.exe"))


# -- abrir e deixar ------------------------------------------------------------
REPORT = """
import json, os, sys
target = sys.argv[1]
with open(target + ".part", "w", encoding="utf-8") as file:
    json.dump([sys.argv[2:], os.getcwd(), os.environ.get("EXEMPLO")], file)
os.replace(target + ".part", target)
"""


@pytest.mark.skipif(os.name != "nt", reason="só abre .exe")
def test_detached_program_gets_arguments_folder_and_environment(tmp_path):
    target = tmp_path / "saida.json"
    arguments = ["-c", REPORT, str(target), 'com espaço & "aspas"', "/PASSIVO"]
    env = {**os.environ, "EXEMPLO": "valor"}
    assert start_detached(sys.executable, arguments, env, tmp_path) > 0
    limit = time.monotonic() + 60
    while not target.exists() and time.monotonic() < limit:
        time.sleep(0.05)
    received, folder, value = json.loads(target.read_text("utf-8"))
    assert received == ['com espaço & "aspas"', "/PASSIVO"] and value == "valor"
    assert os.path.samefile(folder, tmp_path)


@pytest.mark.skipif(os.name != "nt", reason="pasta de DLLs é do Windows")
def test_detached_program_does_not_inherit_the_dll_folder(tmp_path, monkeypatch):
    kernel = ctypes.WinDLL("kernel32")
    seen = []

    def current() -> str:
        buffer = ctypes.create_unicode_buffer(1024)
        kernel.GetDllDirectoryW(1024, buffer)
        return buffer.value

    def refuse(command, creationflags, **options):
        seen.append((current(), creationflags & subprocess.CREATE_BREAKAWAY_FROM_JOB))
        raise PermissionError

    monkeypatch.setattr(programs.subprocess, "Popen", refuse)
    kernel.SetDllDirectoryW(str(tmp_path))
    try:
        with pytest.raises(ProgramError, match="abrir python"):
            start_detached(sys.executable)
        assert current() == str(tmp_path)  # o app continua com a dele
    finally:
        kernel.SetDllDirectoryW(None)
    # fora do grupo do app; se o sistema recusar, tenta uma vez dentro
    assert seen == [("", subprocess.CREATE_BREAKAWAY_FROM_JOB), ("", 0)]


def test_detached_accepts_only_a_full_path_to_an_exe(tmp_path, monkeypatch):
    monkeypatch.setattr(programs.subprocess, "Popen", lambda *_a, **_k: pytest.fail("abriu"))
    for program in ("python.exe", "pasta/python.exe", tmp_path / "a.bat", tmp_path / "a"):
        with pytest.raises(ProgramError):
            start_detached(program)
    with pytest.raises(TypeError):
        start_detached(tmp_path / "a.exe", "/S")


def test_detached_missing_program(tmp_path):
    with pytest.raises(ProgramError, match=r"abrir nada\.exe"):
        start_detached(tmp_path / "nada.exe")


def test_staging_error_is_a_file_error():
    assert issubclass(StagingError, FileError)
