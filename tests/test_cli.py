"""Comando ``featherbox``: ajuda e argumentos errados não abrem o app nem tocam nos dados."""

import os
import runpy
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from featherbox import app, cli, install_check

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def opened(monkeypatch):
    calls = []
    monkeypatch.setattr(app, "main", lambda argv: calls.append(argv) or 0)
    return calls


@pytest.mark.parametrize("option", ["-h", "--help"])
def test_help_is_in_portuguese(opened, capsys, option):
    assert cli.main([option]) == 0
    text = capsys.readouterr().out
    assert "Uso: featherbox" in text and "exportar" in text and "--autoteste" in text
    assert not opened


@pytest.mark.parametrize(
    ("args", "unknown"),
    [
        (["--ajuda"], "--ajuda"),
        (["exporta", "qr_code"], "exporta"),
        ([""], ""),
        (["--autoteste", "pasta", "sobra"], "sobra"),
        (["--conferir-instalacao", "sobra"], "sobra"),
    ],
)
def test_unknown_argument_is_refused(opened, capsys, args, unknown):
    assert cli.main(args) == 2
    output = capsys.readouterr()
    assert f"Argumento desconhecido: {unknown}." in output.err and not output.out
    assert not opened


@pytest.mark.parametrize(("option", "code"), [("--help", 0), ("-h", 0), ("--errado", 2)])
def test_module_does_not_load_the_app_or_create_data(tmp_path, option, code):
    data = tmp_path / "dados"
    done = subprocess.run(
        [sys.executable, "-X", "importtime", "-m", "featherbox", option],
        cwd=ROOT,
        env={**os.environ, "FEATHERBOX_DATA_DIR": str(data), "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True,
        encoding="utf-8",
        timeout=60,
    )
    assert done.returncode == code, done.stderr
    assert "featherbox.cli" in done.stderr
    assert "featherbox.app" not in done.stderr and "PySide6" not in done.stderr
    assert not data.exists()


# -- featherbox-app e Featherbox.exe, sem console -------------------------------
@pytest.fixture
def boxes(monkeypatch):
    shown = []
    monkeypatch.setattr(cli, "_show_box", lambda text, *, error: shown.append((text, error)))
    return shown


def run_without_console(monkeypatch, args):
    # No corpo do teste: o pytest troca a saída padrão depois das fixtures.
    with monkeypatch.context() as patch:
        patch.setattr(sys, "stdout", None)
        patch.setattr(sys, "stderr", None)
        return cli.window_main(args)


@pytest.mark.parametrize(
    ("args", "code", "expected"),
    [
        (["--help"], 0, "Uso: featherbox"),
        (["-h"], 0, "Uso: featherbox"),
        (["--errado"], 2, "Argumento desconhecido: --errado."),
        (["exportar", "--help"], 0, "destino"),
        (["exportar"], 2, "destino"),
    ],
)
def test_windowed_program_shows_a_box_and_leaves(opened, boxes, monkeypatch, args, code, expected):
    assert run_without_console(monkeypatch, args) == code
    [(text, error)] = boxes
    assert expected in text and error is (code != 0)
    assert not opened


@pytest.mark.parametrize("args", [[], ["--autoteste"], ["--autoteste", "pasta"]])
def test_windowed_program_still_opens_the_app(opened, boxes, monkeypatch, args):
    assert run_without_console(monkeypatch, args) == 0
    assert opened == [args] and not boxes


def test_windowed_program_with_output_uses_it(opened, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_show_box", lambda *_a, **_k: pytest.fail("não devia abrir caixa"))
    assert cli.window_main(["--help"]) == 0
    assert "Uso: featherbox" in capsys.readouterr().out and not opened


# -- conferência feita pelo instalador ---------------------------------------------
def test_help_does_not_mention_the_internal_command():
    assert "conferir" not in cli.HELP


def test_installation_check_has_no_window_network_or_data(tmp_path):
    script = """
import sys
used = []
watched = ("socket.connect", "socket.getaddrinfo", "subprocess.Popen", "os.mkdir")
sys.addaudithook(lambda event, _: used.append(event) if event in watched else None)
sys.stdout = sys.stderr = None  # como no executável, sem console
from featherbox import cli
cli._show_box = lambda *_a, **_k: used.append("caixa")
code = cli.window_main(["--conferir-instalacao"])
from PySide6.QtGui import QGuiApplication
sys.exit(code or (3 if used else 0) or (0 if QGuiApplication.platformName() == "offscreen" else 4))
"""
    data = tmp_path / "dados"
    done = subprocess.run(
        [sys.executable, "-c", script],
        cwd=ROOT,
        env={**os.environ, "FEATHERBOX_DATA_DIR": str(data), "LOCALAPPDATA": str(tmp_path)},
        timeout=120,
    )
    assert done.returncode == 0
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("error", [ImportError("falta"), OSError("DLL"), SystemExit(0)])
def test_installation_check_fails_only_by_the_exit_code(boxes, monkeypatch, error):
    def broken():
        raise error

    monkeypatch.setattr(install_check, "PARTS", (lambda: None, broken))
    assert run_without_console(monkeypatch, ["--conferir-instalacao"]) == 1
    assert not boxes


@pytest.mark.parametrize("missing", ["qoffscreen", "qwindows"])
def test_missing_window_plugin_is_noticed_before_qt_starts(missing):
    script = f"""
import sys
from PySide6 import QtCore, QtWidgets
from featherbox import install_check

class Loader:
    def __init__(self, path):
        self.path = path
    def load(self):
        return {missing!r} not in self.path

QtCore.QPluginLoader = Loader
code = install_check.run()
sys.exit(3 if QtWidgets.QApplication.instance() else code)
"""
    assert subprocess.run([sys.executable, "-c", script], cwd=ROOT, timeout=120).returncode == 1


def test_installation_check_that_does_not_load_is_also_a_failure(boxes, monkeypatch):
    monkeypatch.setitem(sys.modules, "featherbox.install_check", None)
    assert run_without_console(monkeypatch, ["--conferir-instalacao"]) == 1
    assert not boxes


def test_both_windowed_programs_use_the_safe_entry(monkeypatch):
    project = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]
    assert project["gui-scripts"] == {"featherbox-app": "featherbox.cli:window_main"}
    calls = []
    monkeypatch.setattr(cli, "window_main", lambda: calls.append(1) or 0)
    with pytest.raises(SystemExit) as stop:
        runpy.run_path(str(ROOT / "packaging" / "launcher.py"), run_name="__main__")
    assert stop.value.code == 0 and calls == [1]


def test_child_process_of_the_executable_never_reaches_the_app(monkeypatch):
    """No executável, o processo filho entra por ``window_main`` e para no freeze_support."""

    class Child(Exception):
        pass

    def child():
        raise Child

    opened = []
    monkeypatch.setattr(cli, "main", lambda args: opened.append(args) or 0)
    monkeypatch.setattr(cli.multiprocessing, "freeze_support", child)
    arguments = ["--multiprocessing-fork", "parent_pid=1", "pipe_handle=2"]
    for args in (arguments, []):
        with pytest.raises(Child):
            cli.window_main(args)
    assert opened == []
    assert not cli._opens_window(arguments)  # nem se o freeze_support deixasse passar
