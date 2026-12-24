import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from featherbox_kit import cli_ai
from featherbox_kit.ai import Usage

from .. import cli, logic
from .test_logic import REPLY, ChatOnly

TEXT = "Um app de tarefas.\nFunciona sem internet."
SOURCED = {
    **REPLY,
    "gancho": "",
    "slides": [
        {"titulo": "Problema", "topicos": [{"texto": "Tarefas", "trecho": "app de tarefas"}]}
    ],
}
REPORT = logic.to_markdown(logic.parse(REPLY))
PACKAGE = cli.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]


def run(args, client=None):
    """Como num script, com --sim. A pergunta antes do envio tem um teste próprio, no fim."""
    return cli.main([*args, "--sim"], client)


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_BASE_URL", raising=False)


@pytest.fixture
def source(tmp_path):
    file = tmp_path / "projeto.md"
    file.write_bytes(b"\xef\xbb\xbf" + TEXT.replace("\n", "\r\n").encode())
    return str(file)


@pytest.fixture
def client():
    return ChatOnly(json.dumps(REPLY), Usage(10, 5, 15))


def test_prints_only_the_report(source, client, capsysbinary):
    assert run([source, "--publico", "Clientes", "--minutos", "5"], client) == 0
    out, err = capsysbinary.readouterr()
    assert out == REPORT.encode() and "Tópicos sem um trecho" in err.decode()
    system, user = (message["content"] for message in client.calls[0][0])
    assert TEXT in user and "Clientes" in user and "5 minuto" in system


def test_standard_input_model_and_usage(monkeypatch, client, capsysbinary):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(TEXT.encode()), "cp1252"))
    assert run(["-", "--modelo", "outro", "--uso"], client) == 0
    out, err = capsysbinary.readouterr()
    assert out == REPORT.encode() and client.calls[0][1] == "outro"
    assert "entrada 10, saída 5, total 15" in err.decode("utf-8")


def test_existing_file_is_refused_before_sending(source, client, tmp_path, capsys):
    target = tmp_path / "roteiro.md"
    target.write_text("meu")
    assert run([source, "--saida", str(target)], client) == 1
    assert target.read_text() == "meu" and not client.calls
    assert "--substituir" in capsys.readouterr().err
    assert run([source, "--saida", str(target), "--substituir"], client) == 0
    assert target.read_bytes() == REPORT.encode() and capsys.readouterr().out == ""


def test_input_errors_send_nothing(tmp_path, client, capsys):
    empty, latin = tmp_path / "vazio.md", tmp_path / "latin.md"
    empty.write_text(" \n")
    latin.write_bytes(b"a\x81\xff")
    for file, expected in ((empty, "Descreva"), (latin, "UTF-8"), (tmp_path / "nada", "ler")):
        assert run([str(file)], client) == 1
        out, err = capsys.readouterr()
        assert out == "" and err.startswith("Erro: ") and expected in err
    assert not client.calls


def test_duration(source, client, capsys):
    assert run([source, "--minutos", "91"], client) == 1
    assert "entre 1 e 90 minutos" in capsys.readouterr().err
    with pytest.raises(SystemExit) as stop:
        run([source, "--minutos", "dez"], client)
    assert stop.value.code == 2 and not client.calls


def test_bad_reply(source, tmp_path, capsys):
    target = tmp_path / "roteiro.md"
    assert run([source, "--saida", str(target)], ChatOnly('{"a": 1}')) == 1
    assert "formato inesperado" in capsys.readouterr().err and not target.exists()


def test_missing_key(source):
    done = subprocess.run(
        [sys.executable, "-m", cli.__name__, source], capture_output=True, cwd=ROOT, timeout=60
    )
    message = done.stderr.decode("utf-8")
    assert done.returncode == 1 and done.stdout == b""
    assert "DEEPSEEK_API_KEY" in message and "Traceback" not in message


def test_help_warns_about_sending(capsys):
    with pytest.raises(SystemExit) as stop:
        cli.main(["--help"])
    assert stop.value.code == 0
    text = " ".join(capsys.readouterr().out.split())
    assert "enviados à DeepSeek" in text and "DEEPSEEK_API_KEY" in text


# -- notas, prévia e PPTX ------------------------------------------------------
MAIL = "ana" + "@exemplo.com"


def titles(path):
    from pptx import Presentation

    return [page.shapes.title.text for page in Presentation(path).slides]


def test_nothing_to_check_is_silent(source, capsys):
    assert run([source], ChatOnly(json.dumps(SOURCED))) == 0
    assert capsys.readouterr().err == ""


def test_invented_facts_go_to_stderr(source, capsys):
    reply = json.dumps({"slides": [{"titulo": "10 mil usuários no Google"}]})
    assert run([source], ChatOnly(reply)) == 0
    out, err = capsys.readouterr()
    assert "• 10 mil usuários" in err and "• Google" in err and "•" not in out


def test_readme_is_cleaned_unless_asked(tmp_path, client, capsys):
    file = tmp_path / "README.md"
    file.write_text("<b>App</b> de tarefas", "utf-8")
    assert run([str(file), "--ver-envio"], client) == 0
    out, err = capsys.readouterr()
    assert "\nApp de tarefas\n" in out and "2 marcas de HTML" in err
    assert run([str(file), "--ver-envio", "--sem-limpeza"], client) == 0
    assert "<b>App</b>" in capsys.readouterr().out and not client.calls


@pytest.mark.parametrize("extra", [[], ["--sem-mascara"]])
def test_preview_equals_what_is_sent(tmp_path, client, capsys, monkeypatch, extra):
    from featherbox_kit import outgoing, prompts

    monkeypatch.setattr(prompts.secrets, "token_hex", lambda size: "a1b2c3d4e5f60718"[: size * 2])
    monkeypatch.setattr(outgoing, "_recent", [])
    file = tmp_path / "notas.txt"
    file.write_text(f"App de {MAIL}\nsenha: " + "Xk9" + "!segredo77", "utf-8")
    assert run([str(file), "--ver-envio", *extra]) == 0  # sem cliente nem chave
    out, err = capsys.readouterr()
    assert not client.calls and "nada foi enviado" in err
    monkeypatch.setattr(outgoing, "_recent", [])
    assert run([str(file), *extra], client) == 0
    system, user = (message["content"] for message in client.calls[0][0])
    assert out == user and system in err
    assert (MAIL in out) is bool(extra) and "segredo77" not in out


def test_pptx_from_notes(source, client, tmp_path, capsys):
    target = tmp_path / "pitch.pptx"
    assert run([source, "--formato", "pptx", "--saida", str(target)], client) == 0
    assert titles(target) == ["Caixa de ferramentas", "Problema"] and len(client.calls) == 1
    before = target.read_bytes()
    assert run([source, "--saida", str(target)], client) == 1
    assert target.read_bytes() == before and len(client.calls) == 1


def test_pptx_from_edited_markdown_uses_no_ai(tmp_path, capsys):
    file, target = tmp_path / "roteiro.md", tmp_path / "pitch.pptx"
    file.write_text(REPORT.replace("Problema", "A <dor> editada"), "utf-8")
    failing = ChatOnly("")
    assert cli.main(["--de-markdown", str(file), "--saida", str(target)], failing) == 0
    assert titles(target)[1] == "A <dor> editada" and not failing.calls
    assert "não foram conferidos" in capsys.readouterr().err
    assert cli.main(["--de-markdown", str(file), "--saida", str(target)]) == 1
    same = ["--de-markdown", str(file), "--saida", str(file), "--substituir"]
    assert run(same) == 1 and file.read_text("utf-8").startswith("# Caixa")


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["a.md", "--de-markdown", "b.md"],
        ["a.md", "--formato", "pptx"],
        ["--de-markdown", "b.md"],
        ["--de-markdown", "b.md", "--formato", "md", "--saida", "c.md"],
    ],
)
def test_wrong_use(args, client):
    with pytest.raises(SystemExit) as stop:
        run(args, client)
    assert stop.value.code == 2 and not client.calls


def test_paid_reply_is_not_lost_when_the_file_cannot_be_saved(source, tmp_path, capsys):
    target = tmp_path / "pitch.pptx"

    class Racing(ChatOnly):
        async def chat(self, *args, **options):
            target.write_text("de outro programa")
            return await super().chat(*args, **options)

    assert run([source, "--saida", str(target)], Racing(json.dumps(REPLY))) == 1
    out, err = capsys.readouterr()
    assert out == REPORT and "saída padrão" in err
    assert target.read_text() == "de outro programa"


def test_cut_reply_creates_nothing(source, tmp_path, capsys):
    target = tmp_path / "pitch.pptx"
    client = ChatOnly(json.dumps(REPLY), finish="length")
    assert run([source, "--saida", str(target)], client) == 1
    out, err = capsys.readouterr()
    assert "cortada" in err and out == "" and not target.exists() and len(client.calls) == 1


@pytest.mark.parametrize("typed,sent", [("s\n", True), ("\n", False), (None, False)])
def test_nothing_leaves_without_a_yes(source, client, monkeypatch, capsys, typed, sent):
    """``None``: ninguém no terminal, como num script sem --sim."""
    monkeypatch.setattr(cli_ai, "someone_is_there", lambda: typed is not None)
    monkeypatch.setattr(sys, "stdin", io.StringIO(typed or "s\n"))
    assert cli.main([source], client) == (0 if sent else 1)
    out, err = capsys.readouterr()
    assert len(client.calls) == sent and bool(out) == sent
    assert ("[s/N]" in err) == (typed is not None) and ("nada foi enviado" in err) != sent
    if sent:  # o que foi mostrado é o que saiu
        assert all(message["content"] in err for message in client.calls[0][0])
