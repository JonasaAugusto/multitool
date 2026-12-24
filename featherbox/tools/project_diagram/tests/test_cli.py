import builtins
import io
import json
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from featherbox_kit import cli_ai
from featherbox_kit.ai import Usage

from .. import arrange, cli, logic, scan
from .test_logic import REPLY, ChatOnly
from .test_scan import _project

TEXT = "Uma API que grava num banco."
PACKAGE = cli.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_BASE_URL", raising=False)


@pytest.fixture
def source(tmp_path):
    file = tmp_path / "nome-sigiloso.txt"
    file.write_bytes(b"\xef\xbb\xbf" + TEXT.encode())
    return str(file)


@pytest.fixture
def client():
    return ChatOnly(REPLY, Usage(10, 5, 15))


def test_folder_uses_no_ai_no_network_and_reads_only_gitignore(tmp_path, monkeypatch, capsysbinary):
    root = _project(tmp_path / "proj")
    opened, real_open = [], io.open

    def spy(file, *args, **kwargs):
        opened.append(Path(str(file)).name)
        return real_open(file, *args, **kwargs)

    def no_network(*args, **kwargs):
        raise AssertionError("o modo pasta não pode usar a rede")

    monkeypatch.setattr(io, "open", spy)
    monkeypatch.setattr(builtins, "open", spy)
    monkeypatch.setattr(socket, "socket", no_network)
    client = ChatOnly(REPLY)
    assert cli.main(["pasta", str(root)], client) == 0
    out, err = capsysbinary.readouterr()
    assert not client.calls and set(opened) == {".gitignore"}
    text = out.decode("utf-8")
    assert text == logic.to_mermaid(scan.scan(root, max_nodes=120).graph)
    assert text.startswith("flowchart LR") and "main.py" in text
    for hidden in (".env", "app.log", "segredo", "node_modules"):
        assert hidden not in text
    assert "arquivo(s)" in err.decode("utf-8")


def test_folder_options(tmp_path, capsys):
    root = _project(tmp_path / "proj")
    args = ["pasta", str(root), "--direcao", "TD", "--formato", "md", "--profundidade", "1"]
    assert cli.main([*args, "--sem-arquivos", "--ignorar", "outro/"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("## Arquitetura\n\n```mermaid\nflowchart TD\n")
    assert "src/" in out and "outro" not in out and "importante" not in out
    assert cli.main(["pasta", str(root), "--sem-gitignore", "--limite", "10"]) == 0
    out, err = capsys.readouterr()
    assert "segredo/" in out and "incompleto" in err


@pytest.mark.parametrize(
    "args,expected",
    [(["nao-existe"], "pasta existente"), ([".", "--profundidade", "99"], "fora dos limites")],
)
def test_folder_errors(tmp_path, monkeypatch, capsys, args, expected):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["pasta", *args]) == 1
    out, err = capsys.readouterr()
    assert out == "" and err.startswith("Erro: ") and expected in err


@pytest.mark.parametrize("option", [["--modelo", "x"], ["--uso"]])
def test_folder_has_no_ai_options(tmp_path, option):
    with pytest.raises(SystemExit) as stop:
        cli.main(["pasta", str(tmp_path), *option])
    assert stop.value.code == 2


@pytest.mark.parametrize("mode", ["pasta", "pasta-ia", "descricao"])
@pytest.mark.parametrize(
    "option", [["--formato", "png"], ["--formato", "SVG"], ["--saida", "diagrama.PNG"]]
)
def test_images_are_refused_with_the_reason(tmp_path, monkeypatch, client, capsys, mode, option):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as stop:
        cli.main([mode, ".", *option], client)
    assert stop.value.code == 2 and not client.calls
    assert "desenhados pela tela" in " ".join(capsys.readouterr().err.split())


@pytest.mark.parametrize("args,direction", [([], "LR"), (["--direcao", "TD"], "TD")])
def test_description(source, client, capsysbinary, args, direction):
    assert (
        cli.main(["descricao", source, "--modelo", "outro", "--uso", "--sim", *args], client) == 0
    )
    out, err = capsysbinary.readouterr()
    graph = logic.parse_graph({**json.loads(REPLY), "direction": direction}).graph
    assert out.decode("utf-8") == logic.to_mermaid(graph)
    assert "entrada 10, saída 5, total 15" in err.decode("utf-8")
    messages, model, json_mode, _ = client.calls[0]
    assert model == "outro" and json_mode
    assert f"\n{TEXT}\n" in messages[1]["content"] and "sigiloso" not in str(messages)


def test_description_from_standard_input_to_file(monkeypatch, tmp_path, client, capsys):
    target = tmp_path / "diagrama.md"
    args = ["descricao", "-", "--sim", "--formato", "md", "--saida", str(target)]
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(TEXT.encode()), "cp1252"))
    assert cli.main(args, client) == 0
    assert target.read_bytes().startswith(b"## Arquitetura\n\n```mermaid\nflowchart LR\n")
    assert capsys.readouterr().out == ""
    before = target.read_bytes()
    assert cli.main(args, client) == 1  # recusado antes de ler e de enviar
    assert "--substituir" in capsys.readouterr().err
    assert target.read_bytes() == before and len(client.calls) == 1


def test_description_errors(tmp_path, source, client, capsys):
    empty = tmp_path / "vazio.txt"
    empty.write_text(" \n")
    for file, expected in ((empty, "Descreva"), (tmp_path / "nada", "ler")):
        assert cli.main(["descricao", str(file)], client) == 1
        out, err = capsys.readouterr()
        assert out == "" and err.startswith("Erro: ") and expected in err
    assert not client.calls
    target = tmp_path / "d.mmd"
    for reply, expected in (("{}", "formato de um diagrama"), ("x", "JSON válido")):
        assert (
            cli.main(["descricao", source, "--sim", "--saida", str(target)], ChatOnly(reply)) == 1
        )
        assert expected in capsys.readouterr().err and not target.exists()


def test_missing_key(source):
    done = subprocess.run(
        [sys.executable, "-m", cli.__name__, "descricao", source],
        capture_output=True,
        cwd=ROOT,
        timeout=60,
    )
    message = done.stderr.decode("utf-8")
    assert done.returncode == 1 and done.stdout == b""
    assert "DEEPSEEK_API_KEY" in message and "Traceback" not in message


def _names_reply(*names):
    nodes = [{"id": "a", "label": "Código", "nomes": list(names)}, {"id": "b", "label": "Fila"}]
    return ChatOnly(json.dumps({"nodes": nodes, "edges": []}), Usage(10, 5, 15))


def test_names_preview_sends_nothing_and_needs_no_key(tmp_path, capsys):
    root = _project(tmp_path / "Cliente Sigiloso")
    target = tmp_path / "d.mmd"
    client = _names_reply()
    args = ["pasta-ia", str(root), "--sem", "outro", "--ver-envio", "--saida", str(target)]
    for used in (client, None):
        assert cli.main(args, used) == 0
        out, err = capsys.readouterr()
        sent = json.loads("\n".join(out.splitlines()[1:-1]))
        assert "src/main.py" in sent and not any("outro" in name for name in sent)
        assert "Sigiloso" not in out + err and "nada foi enviado" in err
    assert not client.calls and not target.exists()


def test_names_are_sent_and_the_answer_is_checked(tmp_path, capsys):
    root = _project(tmp_path / "Cliente Sigiloso")
    client = _names_reply("src/", "inventado/")
    args = ["pasta-ia", str(root), "--sem", "outro/", "--formato", "md", "--uso", "--sim"]
    assert cli.main([*args, "--direcao", "LR", "--modelo", "outro-modelo"], client) == 0
    out, err = capsys.readouterr()
    assert len(client.calls) == 1 and client.calls[0][1] == "outro-modelo"
    sent = str(client.calls[0][0])
    assert "src/main.py" in sent
    for hidden in ("Sigiloso", "outro/", ".env", "nao-ler", str(tmp_path)):
        assert hidden not in sent
    assert "flowchart LR" in out and "Fila (suposição)" in out and "### Conferência" in out
    for text in (out, err):
        assert "sem lugar no diagrama" in text and "inventado/" in text
        assert "importante.log" in text
    assert "total 15" in err


def test_names_errors_send_nothing(tmp_path, capsys):
    root = _project(tmp_path / "proj")
    client = _names_reply()
    assert cli.main(["pasta-ia", str(root), "--sem", "outr"], client) == 1
    assert "não está na lista" in capsys.readouterr().err
    existing = tmp_path / "d.mmd"
    existing.write_text("antes")
    assert cli.main(["pasta-ia", str(root), "--saida", str(existing)], client) == 1
    assert not client.calls and existing.read_text() == "antes"
    with pytest.raises(SystemExit) as stop:
        cli.main(["pasta-ia", str(root), "--sem-gitignore"], client)
    assert stop.value.code == 2


@pytest.mark.parametrize("mode", ["pasta-ia", "descricao"])
@pytest.mark.parametrize("typed,sent", [("s\n", 1), ("SIM\n", 1), ("n\n", 0), ("\n", 0), ("", 0)])
def test_sending_asks_first(tmp_path, monkeypatch, source, capsys, mode, typed, sent):
    root = _project(tmp_path / "Cliente Sigiloso")
    client = _names_reply("src/")
    monkeypatch.setattr(cli_ai, "someone_is_there", lambda: True)
    monkeypatch.setattr(sys, "stdin", io.StringIO(typed))
    code = cli.main([mode, str(root) if mode == "pasta-ia" else source], client)
    out, err = capsys.readouterr()
    assert len(client.calls) == sent and code == (0 if sent else 1) and bool(out) == bool(sent)
    assert "[s/N]" in err and "Sigiloso" not in err
    assert ('"src/main.py"' if mode == "pasta-ia" else TEXT) in err
    if sent:  # o que foi mostrado é o que saiu
        assert all(message["content"] in err for message in client.calls[0][0])
    else:
        assert "nada foi enviado" in err


@pytest.mark.parametrize("mode", ["pasta-ia", "descricao"])
def test_without_a_person_only_the_explicit_option_sends(
    tmp_path, monkeypatch, source, capsys, mode
):
    target = str(_project(tmp_path / "proj")) if mode == "pasta-ia" else source
    client = _names_reply("src/")
    monkeypatch.setattr(sys, "stdin", io.StringIO("s\n"))  # um "s" vindo de um arquivo não vale
    assert cli.main([mode, target], client) == 1
    assert "--sim" in capsys.readouterr().err and not client.calls
    assert cli.main([mode, target, "--sim"], client) == 0
    assert "[s/N]" not in capsys.readouterr().err and len(client.calls) == 1


def test_description_preview_is_masked(tmp_path, client, capsys):
    source = tmp_path / "d.txt"
    source.write_text("Avisa ana@exemplo.com")
    assert cli.main(["descricao", str(source), "--ver-envio"], client) == 0
    assert "ana@" not in capsys.readouterr().out
    assert cli.main(["descricao", str(source), "--ver-envio", "--sem-mascara"], client) == 0
    assert "ana@exemplo.com" in capsys.readouterr().out and not client.calls


@pytest.mark.parametrize("args", [["--help"], ["descricao", "--help"], ["pasta-ia", "--help"]])
def test_help_warns_about_sending(capsys, args):
    with pytest.raises(SystemExit) as stop:
        cli.main(args)
    assert stop.value.code == 0
    assert "à DeepSeek" in " ".join(capsys.readouterr().out.split())


@pytest.mark.parametrize("args", [["pasta"], ["pasta-ia", "--ver-envio"]])
@pytest.mark.parametrize("slow", [True, False])
def test_slow_reading_is_told(tmp_path, monkeypatch, capsys, args, slow):
    root, real = _project(tmp_path / "proj"), scan.scan

    def waiting(*values, **options):
        time.sleep(0.3)
        return real(*values, **options)

    monkeypatch.setattr(cli, "SLOW_SECONDS", 0.05 if slow else 60)
    monkeypatch.setattr(scan, "scan", waiting)
    monkeypatch.setattr(arrange, "scan", waiting)
    assert cli.main([args[0], str(root), *args[1:]]) == 0
    assert ("está demorando" in capsys.readouterr().err) == slow
