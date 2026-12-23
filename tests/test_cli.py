"""Comando ``featherbox``: ajuda e argumentos errados não abrem o app nem tocam nos dados."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from featherbox import app, cli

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
