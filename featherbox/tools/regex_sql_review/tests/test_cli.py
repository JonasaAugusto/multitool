import io
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from featherbox_kit import cli_ai
from featherbox_kit.ai import Usage

from .. import cli, logic
from .test_logic import PASSWORD, REPLY, SQL, ChatOnly
from .test_tester import BAD, TRAP

TEXT = "DELETE\nFROM pedidos"
OUTPUT = (
    logic.render(logic.parse_review(json.loads(REPLY)))
    + "\n\nCONFERÊNCIA DA SUGESTÃO\nSQL não é executado aqui: a sugestão não foi testada."
    + "\n\nVERSÃO SUGERIDA\nDELETE FROM pedidos WHERE id = :id\n"
).encode()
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
    file = tmp_path / "consulta.sql"
    file.write_bytes(b"\xef\xbb\xbf" + TEXT.replace("\n", "\r\n").encode())
    return str(file)


@pytest.fixture
def client():
    return ChatOnly(REPLY, Usage(10, 5, 15))


def test_prints_only_the_report(source, client, capsysbinary):
    args = [source, "--tipo", "sql", "--dialeto", "SQLite", "--contexto", "tabela grande"]
    assert run(args, client) == 0
    out, err = capsysbinary.readouterr()
    assert out == OUTPUT and err == b""
    assert out.index(b"[ALTA]") < out.index(b"[BAIXA]")
    messages, _, _, options = client.calls[0]
    sent = messages[1]["content"]
    assert "Tipo: SQL." in sent and "SQLite" in sent and "tabela grande" in sent
    assert options == {"reasoning_effort": "high"}


def test_final_line_break_is_not_part_of_the_regex(tmp_path, client):
    file = tmp_path / "expressao.txt"
    file.write_bytes(b"^a+ $\r\n")
    assert run([str(file)], client) == 0
    assert ">\n^a+ $\n</trecho-" in client.calls[0][0][1]["content"]


def test_without_a_suggestion_the_section_is_omitted(source, capsys):
    assert run([source], ChatOnly('{"resumo": "ok", "problemas": []}')) == 0
    out = capsys.readouterr().out
    assert "não garante" in out and "VERSÃO SUGERIDA" not in out


def test_unknown_option_is_a_usage_error(source, client):
    with pytest.raises(SystemExit) as stop:
        run([source, "--tipo", "perl"], client)
    assert stop.value.code == 2 and not client.calls


def test_standard_input_model_and_usage(monkeypatch, client, capsysbinary):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(TEXT.encode()), "cp1252"))
    assert run(["-", "--modelo", "outro", "--uso"], client) == 0
    out, err = capsysbinary.readouterr()
    assert out == OUTPUT and client.calls[0][1] == "outro"
    assert TEXT in client.calls[0][0][1]["content"]
    assert "entrada 10, saída 5, total 15" in err.decode("utf-8")


def test_existing_file_is_refused_before_sending(source, client, tmp_path, capsys):
    target = tmp_path / "analise.txt"
    target.write_text("meu")
    assert run([source, "--saida", str(target)], client) == 1
    assert target.read_text() == "meu" and not client.calls
    assert "--substituir" in capsys.readouterr().err
    assert run([source, "--saida", str(target), "--substituir"], client) == 0
    assert target.read_bytes() == OUTPUT and capsys.readouterr().out == ""


def test_input_errors_send_nothing(tmp_path, client, capsys):
    empty, latin = tmp_path / "vazio.sql", tmp_path / "latin.sql"
    empty.write_text(" \n")
    latin.write_bytes(b"a\xe7\xe3o")
    for file, expected in ((empty, "Cole"), (latin, "UTF-8"), (tmp_path / "nada", "ler")):
        assert run([str(file)], client) == 1
        out, err = capsys.readouterr()
        assert out == "" and err.startswith("Erro: ") and expected in err
    assert not client.calls


def test_bad_reply(source, tmp_path, capsys):
    target = tmp_path / "analise.txt"
    assert run([source, "--saida", str(target)], ChatOnly("{}")) == 1
    assert "formato esperado" in capsys.readouterr().err and not target.exists()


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


def test_preview_shows_what_is_sent_and_sends_nothing(tmp_path, client, capsysbinary, monkeypatch):
    # Os códigos são sorteados: fixos, a prévia e o envio têm de sair iguais.
    codes = []

    def token_hex(size):
        codes.append(size)
        return "f0e1d2c3b4a59687" if size == 8 else f"{len(codes):03x}a"

    monkeypatch.setattr("secrets.token_hex", token_hex)
    file, sample = tmp_path / "c.sql", tmp_path / "exemplo.txt"
    file.write_text(SQL, encoding="utf-8")
    sample.write_text("exemplo que fica aqui", encoding="utf-8")
    args = [str(file), "--tipo", "sql", "--contexto", "bia@x.com.br", "--exemplo", str(sample)]
    assert run([*args, "--ver-envio"]) == 0
    out, err = capsysbinary.readouterr()
    assert not client.calls and "nada foi enviado" in err.decode()
    codes.clear()
    monkeypatch.setattr("featherbox_kit.outgoing._recent", [])
    assert run(args, client) == 0
    system, user = client.calls[0][0]
    assert out.decode() == user["content"] and system["content"] in err.decode()
    assert "fica aqui" not in user["content"] + system["content"]
    assert PASSWORD.encode() not in out and b"bia@" not in out


def regex_reply(new):
    return ChatOnly(json.dumps({"tipo": "regex", "resumo": "ok", "versao_sugerida": new}))


@pytest.fixture
def files(tmp_path):
    def write(**contents):
        paths = []
        for name, text in contents.items():
            path = tmp_path / f"{name}.txt"
            path.write_text(text, encoding="utf-8")
            paths.append(str(path))
        return paths

    return write


def test_suggestion_is_checked_with_the_examples(files, capsys):
    regex, good, bad = files(regex=r"\d+\n", devem="12\n345\n", nao="a\n1\n")
    args = [regex, "--tipo", "regex", "--devem", good, "--nao-devem", bad]
    assert run(args, regex_reply(r"\d{2,}")) == 0
    out, err = capsys.readouterr()
    assert "passou nos 4 exemplo(s)" in out and "VERSÃO SUGERIDA\n" in out and not err
    client = regex_reply(r"\d{3}")
    assert run(args, client) == 0
    out, err = capsys.readouterr()
    assert "Deveria casar e não casou: “12”" in out and "RECUSADA" in out and "1 de 4" in err
    sent = re.sub(r"trecho-[0-9a-f]+", "", client.calls[0][0][1]["content"])  # marca sorteada
    assert "345" not in sent and r"\d+\n" in sent


def test_bad_examples_are_refused_before_sending(source, client, files):
    (many,) = files(devem="a\n" * 101)
    assert run([source, "--devem", many], client) == 1
    assert run([source, "--exemplo", many + "x"], client) == 1
    assert run([source, "--opcoes", "z"], client) == 1
    assert not client.calls


# -- testar ----------------------------------------------------------------------
def test_matches_go_to_the_output(files, capsys):
    (sample,) = files(exemplo="A-2025\nb-2026")
    regex = r"([a-z])-(?P<ano>\d+)"
    assert cli.main(["testar", "--regex", regex, "--exemplo", sample, "--opcoes", "i"]) == 0
    out, err = capsys.readouterr()
    assert out.splitlines() == [
        "0-6\tA-2025\t1=A\t2=2025\tano=2025",
        "7-13\tb-2026\t1=b\t2=2026\tano=2026",
    ]
    assert err == ""


def test_no_match_is_not_a_failure(files, capsys):
    (sample,) = files(exemplo="abc")
    assert cli.main(["testar", "--regex", "x", "--exemplo", sample]) == 0
    out, err = capsys.readouterr()
    assert out == "" and "Nenhum casamento" in err


def test_time_and_invalid_regex_are_failures(files, capsys):
    (sample,) = files(exemplo=TRAP)
    assert cli.main(["testar", "--regex", BAD, "--exemplo", sample]) == 1
    assert "passou de 2 segundos" in capsys.readouterr().err
    assert cli.main(["testar", "--regex", "(", "--exemplo", sample]) == 1
    assert "não é válida" in capsys.readouterr().err


def test_examples_that_fail_are_a_failure(files, capsys):
    good, bad = files(devem="a\nb", nao="c")
    assert cli.main(["testar", "--regex", "a", "--devem", good, "--nao-devem", bad]) == 1
    err = capsys.readouterr().err
    assert "“b”" in err and "passou em 2 de 3" in err


def test_nothing_to_test_is_a_usage_error():
    with pytest.raises(SystemExit) as stop:
        cli.main(["testar", "--regex", "a"])
    assert stop.value.code == 2


def test_file_named_testar(tmp_path, client, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "testar").write_text("^a$")
    assert run(["./testar"], client) == 0 and len(client.calls) == 1


def test_as_a_program(files):
    """Pelo ``python -m``: o processo do teste reabre este módulo e não pode repetir o comando."""
    (sample,) = files(exemplo="x ação")
    done = subprocess.run(
        [sys.executable, "-m", cli.__name__, "testar", "--regex", "aç.o", "--exemplo", sample],
        capture_output=True, cwd=ROOT, timeout=60,
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    assert done.stdout.decode("utf-8") == "2-6\tação\n"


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


def test_the_mask_warns_when_it_hides_part_of_the_regex(tmp_path, capsys):
    source = tmp_path / "expressao.txt"
    source.write_text("123.456.789-09|x", "utf-8")
    assert cli.main([str(source), "--ver-envio"]) == 0
    out, err = capsys.readouterr()
    assert "[[CPF-" in out and "ponto sem escape" in err and "--sem-mascara" in err
    assert cli.main([str(source), "--ver-envio", "--sem-mascara"]) == 0
    out, err = capsys.readouterr()
    assert "123.456.789-09|x" in out and "ponto sem escape" not in err
