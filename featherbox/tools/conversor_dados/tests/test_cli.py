import json
import subprocess
import sys
from pathlib import Path

import pytest

from .. import cli

PACKAGE = cli.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]
LOSSY = '{"a": null, "b": "0123"}'


def run(*args):
    return cli.main(["converter", *map(str, args)])


def run_process(*args, data=b""):
    return subprocess.run(
        [sys.executable, "-m", cli.__name__, *map(str, args)],
        input=data,
        capture_output=True,
        cwd=ROOT,
        timeout=60,
    )


@pytest.fixture
def source(tmp_path):
    def write(name, content):
        path = tmp_path / name
        path.write_bytes(content if isinstance(content, bytes) else content.encode())
        return path

    return write


def test_loss_needs_consent_and_leaves_no_file(source, tmp_path, capfd):
    path, target = source("a.json", LOSSY), tmp_path / "b.toml"
    assert run(path, "--saida", target) == 1
    out, err = capfd.readouterr()
    assert out == "" and "Perda: Campo sem valor (nulo) ficou de fora" in err and "Onde: a" in err
    assert "--aceitar-perdas" in err
    assert [item.name for item in tmp_path.iterdir()] == ["a.json"]

    target.write_text("antigo")
    assert run(path, "--saida", target, "--substituir") == 1
    assert target.read_text() == "antigo"
    assert run(path, "--saida", target, "--substituir", "--aceitar-perdas") == 0
    assert target.read_bytes() == b'b = "0123"\n'
    assert "Perda: " in capfd.readouterr().err  # continua à vista
    assert path.read_text() == LOSSY


def test_losses_come_before_changes_of_form(source, capfd):
    path = source("a.json", '[{"n": 1, "x": null}]')
    assert run(path, "--para", "csv") == 1
    err = capfd.readouterr().err
    assert 0 <= err.index("Perda: ") < err.index("Aviso: ")


def test_change_of_form_only_warns_and_csv_keeps_crlf(source, tmp_path, capfd):
    path = source("a.json", '[{"nome": "Ação", "conta": "=1+1"}, {"nome": "b", "conta": 2}]')
    assert run(path, "--para", "csv") == 0
    out, err = capfd.readouterr()
    assert "Aviso: Célula que começa com =" in err and "fórmula" in err and "Perda" not in err
    assert "Aviso" not in out
    target = tmp_path / "b.csv"
    assert run(path, "--saida", target) == 0
    assert target.read_bytes() == "nome,conta\r\nAção,=1+1\r\nb,2\r\n".encode()


def test_standard_streams_in_utf8():
    done = run_process(
        "converter", "-", "--de", "json", "--para", "csv", data='[{"a": "é"}]'.encode()
    )
    assert (done.returncode, done.stdout) == (0, "a\r\né\r\n".encode())
    done = run_process("converter", "-", "--para", "yaml", data=b'{"a": 1}')  # JSON reconhecido
    assert done.returncode == 0 and done.stdout.split() == [b"a:", b"1"]


def test_errors_tell_where(source, capfd):
    assert run(source("a.json", '{\n  "a": }'), "--para", "yaml") == 1
    assert "linha 2, coluna 8" in capfd.readouterr().err
    assert run(source("b.txt", "a: 1"), "--para", "json") == 1
    assert "reconhecer o formato" in capfd.readouterr().err
    assert run(source("c.json", '{"a": {"b": 1}}'), "--para", "csv") == 1
    assert '[{"nome": "Ana"}, {"nome": "Bia"}]' in capfd.readouterr().err
    assert run("nao-existe.json", "--para", "yaml") == 1
    assert "Erro: " in capfd.readouterr().err


def test_source_is_never_the_output(source, capfd):
    path = source("a.json", "[1]")
    assert run(path, "--saida", path, "--substituir") == 1
    assert "nunca é alterado" in capfd.readouterr().err and path.read_text() == "[1]"


def test_existing_file_needs_replace(source, capfd):
    path, target = source("a.json", "[1]"), source("b.yaml", "x")
    assert run(path, "--saida", target) == 1
    assert target.read_text() == "x"


def test_options(source, capfd):
    path = source("a.csv", "a;b\r\n1;x\r\n")
    assert run(path, "--para", "json", "--reconhecer-tipos", "--separador", ";") == 0
    assert json.loads(capfd.readouterr().out) == [{"a": 1, "b": "x"}]
    assert run(path, "--para", "csv", "--separador", ";") == 0
    assert capfd.readouterr().out.startswith("a;b")
    assert run(path, "--para", "csv", "--separador-saida", "tab") == 0
    assert capfd.readouterr().out.startswith("a\tb")

    path = source("b.json", '{"a": 1, "a": 2, "n": null}')
    assert run(path, "--para", "toml") == 1
    assert "repetida" in capfd.readouterr().err
    args = ("--repetidas", "ultima", "--nulos", "vazio", "--aceitar-perdas")
    assert run(path, "--para", "toml", *args) == 0
    assert capfd.readouterr().out == 'a = 2\nn = ""\n'


def test_wrong_use(source):
    with pytest.raises(SystemExit) as stop:
        run(source("a.json", "[1]"))
    assert stop.value.code == 2
