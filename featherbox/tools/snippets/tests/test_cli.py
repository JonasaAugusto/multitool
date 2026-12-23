import io
import json
import sys

import pytest

from featherbox_kit.data import JsonData

from .. import cli
from .test_logic import ChatOnly

REPLY = json.dumps(
    {"risco": "medio", "resumo": "Lista\x1b[2J arquivos.", "motivos": ["um", "dois"]}
)


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_BASE_URL", raising=False)


@pytest.fixture
def library(tmp_path):
    data = JsonData(tmp_path / "meus.json")
    for title, content, kind, tags in (
        ("Listar arquivos", "dir /b", "cmd", ["pasta"]),
        ("Saudação", "Olá!\n\x1b[31mfim", "texto", []),
        ("Falso\x1b[2J\ntítulo", "echo a", "powershell", []),
        ("Invisível", "echo \u202eabc", "cmd", []),
    ):
        data.add("snippets", {"title": title, "content": content, "kind": kind, "tags": tags})
    data.add("snippets", {"title": 1})
    return data


def _data(library):
    return ["--dados", str(library.path)]


def test_search(library, capsys):
    assert cli.main(["buscar", "ARQUIVOS", "pasta", *_data(library)]) == 0
    item_id = library.items("snippets")[0][0]
    out, err = capsys.readouterr()
    assert out == f"{item_id}  cmd  Listar arquivos  [pasta]\n" and err == ""

    assert cli.main(["buscar", *_data(library)]) == 0
    out = capsys.readouterr().out
    assert len(out.splitlines()) == 4 and "\x1b" not in out and "Falso?[2J título" in out

    assert cli.main(["buscar", "inexistente", *_data(library)]) == 0
    out, err = capsys.readouterr()
    assert out == "" and "Nada encontrado" in err


def test_show_by_id_and_title(library, capsys, tmp_path):
    item_id = library.items("snippets")[0][0]
    for key in (item_id, "listar ARQUIVOS"):
        assert cli.main(["mostrar", key, *_data(library)]) == 0
        out, err = capsys.readouterr()
        assert out == "dir /b\n" and "Listar arquivos" in err
    target = tmp_path / "saida.txt"
    assert cli.main(["mostrar", "saudação", *_data(library), "--saida", str(target)]) == 0
    assert target.read_bytes() == "Olá!\n\x1b[31mfim\n".encode()


def test_escape_sequences_do_not_reach_a_terminal(library, capsys, monkeypatch):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
    assert cli.main(["mostrar", "saudação", *_data(library)]) == 0
    assert capsys.readouterr().out == "Olá!\n?[31mfim\n"


def test_review_of_a_saved_snippet(library, capsys):
    client = ChatOnly(REPLY)
    args = ["revisar", "listar arquivos", *_data(library), "--modelo", "outro", "--uso"]
    assert cli.main(args, client) == 0
    out, err = capsys.readouterr()
    assert out.startswith("Risco médio") and "Lista?[2J arquivos.\n• um\n• dois\n" in out
    assert "total 15" in err
    messages, model, _, _ = client.calls[0]
    assert model == "outro"
    assert json.loads(messages[1]["content"]) == {"shell": "cmd", "comando": "dir /b"}


def test_review_of_standard_input(monkeypatch, capsys):
    client = ChatOnly(REPLY)
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO("echo ação\r\n".encode())))
    assert cli.main(["revisar", "--arquivo", "-", "--tipo", "powershell"], client) == 0
    assert json.loads(client.calls[0][0][1]["content"])["comando"] == "echo ação"
    assert "Risco médio" in capsys.readouterr().out


def test_nothing_is_sent_when_the_request_is_wrong(library, tmp_path, capsys):
    client = ChatOnly(REPLY)
    existing = tmp_path / "existe.txt"
    existing.write_text("meu")
    for args, expected in (
        (["revisar", "saudação", *_data(library)], "só texto"),
        (["revisar", "invisível", *_data(library)], "U+202E"),
        (["revisar", "nada", *_data(library)], "Nenhum snippet"),
        (["revisar", "x", "--dados", str(tmp_path / "nao.json")], "não existe"),
        (["revisar", "x", "--dados", str(existing)], "ilegível"),
        (["revisar", "listar arquivos", *_data(library), "--saida", str(existing)], "--substituir"),
    ):
        assert cli.main(args, client) == 1
        out, err = capsys.readouterr()
        assert out == "" and expected in err
    assert not client.calls and existing.read_text() == "meu"


def test_bad_reply_and_missing_key(library, capsys):
    args = ["revisar", "listar arquivos", *_data(library)]
    assert cli.main(args, ChatOnly('{"risco": "nenhum", "resumo": "x"}')) == 1
    assert "formato esperado" in capsys.readouterr().err
    assert cli.main(args) == 1
    assert "DEEPSEEK_API_KEY" in capsys.readouterr().err


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["buscar", "x"],
        ["revisar"],
        ["revisar", "x"],
        ["revisar", "--arquivo", "a.txt"],
        ["revisar", "x", "--dados", "a.json", "--tipo", "cmd"],
        ["revisar", "x", "--arquivo", "a.txt", "--tipo", "cmd"],
        ["revisar", "--arquivo", "a.txt", "--tipo", "bash"],
    ],
)
def test_wrong_usage(args):
    client = ChatOnly(REPLY)
    with pytest.raises(SystemExit) as stop:
        cli.main(args, client)
    assert stop.value.code == 2 and not client.calls


def test_help_warns_about_sending(capsys):
    with pytest.raises(SystemExit) as stop:
        cli.main(["revisar", "--help"])
    assert stop.value.code == 0
    text = " ".join(capsys.readouterr().out.split())
    assert "enviados à DeepSeek" in text and "NÃO é cifrado" in text
