import _thread
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from .. import cli, logic
from .test_logic import CLUSTER, refuse, write

PACKAGE = cli.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]


def run(*args):
    return cli.main([str(arg) for arg in args])


@pytest.fixture
def tree(tmp_path, monkeypatch):
    monkeypatch.setattr(logic, "_cluster_size", lambda path: CLUSTER)
    root = tmp_path / "árvore"
    write(root / "x" / "grande.bin", 5 * CLUSTER)
    write(root / "x" / "medio.bin", 2 * CLUSTER)
    write(root / "y" / "pequeno.bin", CLUSTER)
    return root


def test_lists_the_largest_folders_and_files(tree, capsysbinary):
    assert run(tree, "--limite", 1) == 0
    out, err = capsysbinary.readouterr()
    lines = out.decode().splitlines()
    assert "Ocupado no disco: 32,0 KB em 3 arquivos" in lines
    assert f"     28,0 KB  {tree / 'x'}" in lines
    assert f"     20,0 KB  {tree / 'x' / 'grande.bin'}" in lines
    assert b"medio.bin" not in out and str(tree / "y").encode() not in out
    assert err == b""


def test_json_has_exact_bytes_and_totals(tree, monkeypatch, capsysbinary):
    (tree / "fechada").mkdir()
    refuse(monkeypatch, "fechada", PermissionError(13, "x"))
    assert run(tree, "--json") == 0
    out, err = capsysbinary.readouterr()
    data = json.loads(out)
    assert (data["pasta"], data["ocupado"], data["arquivos"]) == (str(tree), 8 * CLUSTER, 3)
    assert (data["erros"], data["links_ignorados"], data["incompleta"]) == (1, 0, True)
    assert data["maiores_arquivos"][0] == {
        "caminho": str(tree / "x" / "grande.bin"),
        "ocupado": 5 * CLUSTER,
        "conteudo": 5 * CLUSTER,
        "so_na_nuvem": False,
    }
    assert [item["ocupado"] for item in data["maiores_pastas"]] == [7 * CLUSTER, CLUSTER, 0]
    assert "fechada: sem permissão" in err.decode() and "1 item não pôde ser lido" in err.decode()


def test_many_errors_become_a_total(tree, monkeypatch, capsysbinary):
    for number in range(15):
        (tree / str(number) / "fechada").mkdir(parents=True)
    refuse(monkeypatch, "fechada", PermissionError(13, "x"))
    assert run(tree) == 0
    err = capsysbinary.readouterr().err.decode()
    assert err.count("sem permissão") == 10 and "15 itens não puderam ser lidos" in err


def test_output_inside_the_analysed_folder_is_not_counted(tree, capsysbinary):
    target = tree / "relatorio.json"
    assert run(tree, "--json", "--saida", target) == 0
    data = json.loads(target.read_bytes())
    assert data["arquivos"] == 3 and "relatorio" not in target.read_text()
    assert run(tree, "--saida", target) == 1
    assert "--substituir" in capsysbinary.readouterr().err.decode()


def test_deceptive_names_are_marked(tmp_path, capsysbinary):
    write(tmp_path / "foto\u202egpj.exe", 10)
    assert run(tmp_path) == 0
    assert "foto<U+202E>gpj.exe" in capsysbinary.readouterr().out.decode()
    assert run(tmp_path, "--json") == 0
    out = capsysbinary.readouterr().out
    assert (
        out.isascii() and "foto\u202egpj.exe" in json.loads(out)["maiores_arquivos"][0]["caminho"]
    )


def test_progress_has_counts_and_no_percentage(tree, monkeypatch, capsysbinary):
    monkeypatch.setattr(cli, "_REFRESH", 0)
    assert run(tree) == 0
    err = capsysbinary.readouterr().err.decode()
    assert "Analisando: 3 arquivos, 32,0 KB" in err and "%" not in err


def test_ctrl_c(tree, monkeypatch, capsysbinary):
    waiting = threading.Event()  # a thread principal já acompanha o andamento
    stopped = []

    def state():
        waiting.set()
        return "", 0.0

    def scan(root, progress, cancel):
        assert waiting.wait(10)
        _thread.interrupt_main()
        stopped.append(cancel.wait(10))

    monkeypatch.setattr(cli, "_stage", lambda progress: state)
    monkeypatch.setattr(logic, "scan", scan)
    assert run(tree) == 1
    out, err = capsysbinary.readouterr()
    assert stopped == [True] and out == b"" and "cancelado" in err.decode()


@pytest.mark.parametrize("limit", ["0", "501", "x"])
def test_invalid_limit(tmp_path, limit):
    with pytest.raises(SystemExit) as error:
        run(tmp_path, "--limite", limit)
    assert error.value.code == 2


def test_in_another_process(tree):
    def call(*args):
        return subprocess.run(
            [sys.executable, "-m", cli.__name__, *map(str, args)],
            capture_output=True,
            cwd=ROOT,
            env={**os.environ, "PYTHONIOENCODING": "cp1252"},
            timeout=60,
        )

    result = call(tree)
    assert result.returncode == 0 and str(tree / "x").encode() in result.stdout
    missing = call(tree / "nada")
    assert missing.returncode == 1 and "não existe" in missing.stderr.decode()
    assert "não apaga" in " ".join(call("--help").stdout.decode().split())
