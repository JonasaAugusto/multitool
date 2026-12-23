"""Execução de verdade, sem Qt. Só comandos inofensivos (echo, exit, ping local)."""

import json
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import pytest

from .. import logic, runner

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="executa PowerShell/cmd")
UTF8_POWERSHELL = "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); "
PACKAGE = runner.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]


def _chcp():
    return f'"{runner._system32("chcp.com")}" 65001>nul'


@contextmanager
def _temp(tmp_path):
    folder = tmp_path / "tmp"
    folder.mkdir(exist_ok=True)
    try:
        yield folder
    finally:
        for file in folder.iterdir():
            file.unlink()
        folder.rmdir()


def _execute(plan, tmp_path):
    run = runner.CommandRun(plan, lambda: _temp(tmp_path))
    run.start()
    assert run.wait(60)
    return run.exit_code, run.drain()


@windows_only
def test_powershell_runs_exact_text(tmp_path):
    command = (
        '$s = \'ação "aspas" \\ & ^ % ; |\'\nforeach ($i in 1..2) {\n  "$i $s"\n}\n'
        "[Console]::Error.WriteLine('no stderr')\nexit 7"
    )
    plan = runner.build_plan("powershell", command, tmp_path)
    assert plan.command_line()[-2:] == ["-Command", UTF8_POWERSHELL + command]
    code, output = _execute(plan, tmp_path)
    assert code == 7
    assert '1 ação "aspas" \\ & ^ % ; |\n2 ação' in output
    assert "no stderr" in output and "CLIXML" not in output


@windows_only
def test_cmd_single_line(tmp_path):
    plan = runner.build_plan("cmd", 'echo "a b" & echo ação ^& fim', tmp_path)
    assert not plan.uses_script_file
    cmd = f'"{plan.executable}"'
    assert (
        plan.command_line()
        == f'{cmd} /d /v:on /s /c "{_chcp()}& {cmd} /d /s /c "!FEATHERBOX_CMD!""'
    )
    assert plan.environment()["FEATHERBOX_CMD"] == plan.command
    code, output = _execute(plan, tmp_path)
    assert code == 0 and '"a b"' in output and "ação & fim" in output


@windows_only
def test_cmd_multi_line_runs_every_line_and_removes_script(tmp_path):
    plan = runner.build_plan(
        "cmd", "echo um ação\nfor %%i in (x y) do echo %%i\nexit /b 3", tmp_path
    )
    assert plan.uses_script_file
    code, output = _execute(plan, tmp_path)
    assert code == 3 and output.split() == ["um", "ação", "x", "y"]
    assert not (tmp_path / "tmp").exists()


def test_cmd_script_holds_exactly_the_approved_text(tmp_path):
    plan = runner.build_plan("cmd", "echo ação 漢\necho b", tmp_path)
    assert plan.script_bytes() == "echo ação 漢\r\necho b\r\n".encode()
    # "&&": sem a troca para UTF-8, o arquivo não é lido com outra codificação.
    line = plan.command_line(tmp_path / "s.cmd")
    assert line == f'"{plan.executable}" /d /q /s /c "{_chcp()}&& "{tmp_path / "s.cmd"}""'


@pytest.mark.parametrize(
    "command",
    [
        "using namespace System.Text\n[StringBuilder]::new()",
        "# nota\n<# bloco\n#>\n  USING namespace System.Text",
        "param($a = 1)\n$a",
        "[CmdletBinding()]\nparam()",
    ],
)
def test_powershell_preamble_omitted_when_statement_must_come_first(tmp_path, command):
    plan = runner.build_plan("powershell", command, tmp_path)
    assert plan.preamble == "" and plan.command_line()[-1] == plan.command


@pytest.mark.parametrize("command", ["echo using x", "# using x\necho a", "[Console]::Title"])
def test_powershell_preamble_is_the_only_addition(tmp_path, command):
    plan = runner.build_plan("powershell", command, tmp_path)
    assert plan.command_line()[-1] == UTF8_POWERSHELL + command
    assert UTF8_POWERSHELL in plan.invocation


# Roda num Python com console oculto próprio, posto na página 437 (a do Windows em inglês), que
# os comandos herdam. A página de código desta máquina e a do console dos testes não mudam.
_IN_CP437_CONSOLE = """
import ctypes, json, subprocess, sys, tempfile
from contextlib import nullcontext
from pathlib import Path
from PACOTE import runner

kernel = ctypes.WinDLL("kernel32")
subprocess.CREATE_NO_WINDOW = 0  # os filhos herdam este console em vez de criar outro
results = []
with tempfile.TemporaryDirectory(dir=sys.argv[1]) as folder:
    for shell, command in json.loads(sys.argv[2]):
        assert kernel.SetConsoleCP(437) and kernel.SetConsoleOutputCP(437)
        plan = runner.build_plan(shell, command, Path(folder))
        run = runner.CommandRun(plan, lambda: nullcontext(Path(folder)))
        run.start()
        assert run.wait(60)
        results.append([run.exit_code, run.drain()])
print(json.dumps(results))
"""


@windows_only
def test_accents_survive_a_code_page_437_console(tmp_path):
    text = "ação ÃÕ ê € 漢"
    commands = [
        ("powershell", f"Write-Output '{text}'\n[Console]::Error.WriteLine('{text}')"),
        ("powershell", f"cmd.exe /d /c echo {text}"),
        ("cmd", f"echo {text}"),
        ("cmd", f"echo {text}\necho {text}\nexit /b 3"),
        # Rótulos num lote grande e cheio de caracteres de vários bytes.
        (
            "cmd",
            "goto fim\n"
            + f"rem {text * 8}\n" * 30
            + ":fim\ncall :sub\nexit /b 0\n"
            + f"rem {text * 40}\n" * 8
            + f":sub\necho {text}",
        ),
    ]
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            _IN_CP437_CONSOLE.replace("PACOTE", PACKAGE),
            str(tmp_path),
            json.dumps(commands),
        ],
        capture_output=True,
        encoding="ascii",
        cwd=ROOT,
        creationflags=subprocess.CREATE_NO_WINDOW,
        timeout=180,
    )
    assert result.returncode == 0, result.stderr
    outputs = json.loads(result.stdout)
    assert [code for code, _ in outputs] == [0, 0, 0, 3, 0]
    lines = [[line.rstrip() for line in output.splitlines()] for _, output in outputs]
    assert lines == [[text] * 2, [text], [text], [text] * 2, [text]]


@windows_only
def test_cmd_receives_exactly_the_approved_line(tmp_path):
    # Nada do texto se perde nem muda ao passar pelo cmd externo.
    plan = runner.build_plan("cmd", "set FEATHERBOX_CMD", tmp_path)
    assert _execute(plan, tmp_path) == (0, "FEATHERBOX_CMD=set FEATHERBOX_CMD\n")
    quoted = 'set FEATHERBOX_CMD & rem "a & b" ^& !x! ^! %% > < | ( ação'
    code, output = _execute(runner.build_plan("cmd", quoted, tmp_path), tmp_path)
    assert code == 0 and output.rstrip() == f"FEATHERBOX_CMD={quoted}"
    code, output = _execute(
        runner.build_plan("cmd", "echo !PATH! ^! & echo fim", tmp_path), tmp_path
    )
    assert code == 0 and [line.rstrip() for line in output.splitlines()] == ["!PATH! !", "fim"]


@windows_only
def test_cmd_longest_accepted_line_runs(tmp_path):
    size = 8_000
    while True:
        try:
            plan = runner.build_plan("cmd", "echo " + "a" * size, tmp_path)
            break
        except logic.SnippetError:
            size -= 1
    code, output = _execute(plan, tmp_path)
    assert code == 0 and output.strip() == "a" * size


@windows_only
@pytest.mark.parametrize(
    "command,expected",
    [("exit /b 3", 3), ("ver >nul & exit 4", 4), ("type nao-existe.txt", 1), ("cd .", 0)],
)
def test_cmd_preamble_keeps_the_exit_code(tmp_path, command, expected):
    assert _execute(runner.build_plan("cmd", command, tmp_path), tmp_path)[0] == expected


def test_long_output_does_not_split_characters(tmp_path):
    run = runner.CommandRun(runner.build_plan("cmd", "echo a", tmp_path), lambda: _temp(tmp_path))
    data = ("a" + "ã漢" * 4000).encode()
    for start in range(0, len(data), 8193):
        run._feed(data[start : start + 8193])
    run._flush_pending()
    assert run.drain() == data.decode()


def test_text_snippets_cannot_run(tmp_path):
    with pytest.raises(logic.SnippetError):
        runner.build_plan(logic.TEXT, "echo a", tmp_path)


@windows_only
@pytest.mark.parametrize(
    "shell,command",
    [
        ("powershell", "Write-Output inicio\nping.exe -n 60 127.0.0.1 | Out-Null"),
        ("cmd", "echo inicio & ping -n 60 127.0.0.1 >nul"),
    ],
)
def test_stop_kills_the_whole_tree(tmp_path, shell, command):
    run = runner.CommandRun(runner.build_plan(shell, command, tmp_path), lambda: _temp(tmp_path))
    run.start()
    output = ""
    deadline = time.monotonic() + 30
    while "inicio" not in output and time.monotonic() < deadline:
        time.sleep(0.1)
        output += run.drain()
    assert "inicio" in output
    started = time.monotonic()
    run.stop()
    assert run.wait(20) and run.stopped
    assert time.monotonic() - started < 15


def test_decode_output_strips_escape_sequences():
    assert runner.decode_output(b"\x1b[31mvermelho\x1b[0m\r\n50%\r100%\x07\n") == (
        "vermelho\n50%\n100%\n"
    )
