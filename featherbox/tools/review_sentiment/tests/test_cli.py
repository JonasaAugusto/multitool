import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from featherbox_kit import cli_ai
from featherbox_kit.ai import AIError, Usage

from .. import cli, logic
from .test_logic import REPLY, TEXT, ChatOnly, Classifier, label, numbered

REPORT = logic.render(logic.parse(REPLY, tuple(TEXT.split("\n")))) + "\n"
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
    file = tmp_path / "comentarios.txt"
    file.write_bytes(b"\xef\xbb\xbf" + TEXT.replace("\n", "\r\n").encode())
    return str(file)


@pytest.fixture
def client():
    return ChatOnly(json.dumps(REPLY), Usage(10, 5, 15))


def test_prints_only_the_report(source, client, capsysbinary):
    assert run([source], client) == 0
    out, err = capsysbinary.readouterr()
    assert out == REPORT.encode()
    lines = err.decode("utf-8").splitlines()
    assert lines[0].startswith("Enviando 1 pedido(s), entrada: até cerca de ")
    assert lines[1:] == [
        "Aviso: A IA classificou 1 número(s) que não existem no pedido: ignorado(s)."
    ]
    assert "[3] Entrega no prazo\n" in client.calls[0][0][1]["content"]


def test_standard_input_model_and_usage(monkeypatch, client, capsysbinary):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(TEXT.encode()), "cp1252"))
    assert run(["-", "--modelo", "outro", "--uso"], client) == 0
    out, err = capsysbinary.readouterr()
    assert out == REPORT.encode() and client.calls[0][1] == "outro"
    assert "entrada 10, saída 5, total 15" in err.decode("utf-8")


def test_blank_lines_separate_comments_like_on_the_screen(tmp_path, client, capsys):
    file = tmp_path / "blocos.txt"
    file.write_bytes(b"Gostei\r\nmuito\r\n\r\nQuebrou\r\n")
    assert run([str(file)], client) == 0
    assert "[1] Gostei muito\n[2] Quebrou\n" in client.calls[0][0][1]["content"]
    assert "2 comentário(s) analisado(s)" in capsys.readouterr().out


def test_existing_file_is_refused_before_sending(source, client, tmp_path, capsys):
    target = tmp_path / "relatorio.txt"
    target.write_text("meu")
    assert run([source, "--saida", str(target)], client) == 1
    assert target.read_text() == "meu" and not client.calls
    assert "--substituir" in capsys.readouterr().err
    assert run([source, "--saida", str(target), "--substituir"], client) == 0
    assert target.read_bytes() == REPORT.encode() and capsys.readouterr().out == ""


def test_input_errors_send_nothing(tmp_path, client, capsys):
    empty, latin = tmp_path / "vazio.txt", tmp_path / "latin.txt"
    empty.write_text(" \n")
    latin.write_bytes(b"# a\xe7\xe3o")
    for file, expected in ((empty, "Cole"), (latin, "UTF-8"), (tmp_path / "nada", "ler")):
        assert run([str(file)], client) == 1
        out, err = capsys.readouterr()
        assert out == "" and err.startswith("Erro: ") and expected in err
    assert not client.calls


def test_bad_reply(source, tmp_path, capsys):
    target = tmp_path / "relatorio.txt"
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


# -- CSV, lotes e completar ----------------------------------------------------
@pytest.fixture
def csv_file(tmp_path):
    file = tmp_path / "dados.csv"
    rows = "".join(f"{n};{text}\r\n" for n, text in enumerate(numbered(120), 1))
    file.write_bytes(f"id;comentário\r\n{rows}".encode("cp1252"))
    return str(file)


def result(out):
    return [line.split(";") for line in out.decode("utf-8-sig").splitlines()]


def test_csv_in_and_csv_out(csv_file, capsysbinary):
    client = Classifier()
    args = ["--csv", csv_file, "--coluna", "COMENTÁRIO", "--formato", "csv", "--uso"]
    assert run(args, client) == 0
    out, err = capsysbinary.readouterr()
    found = result(out)
    assert found[0] == ["id", "comentário", "sentimento", "temas"] and len(found) == 121
    assert [row[2] for row in found[1:]] == [label(text) for text in numbered(120)]
    text = err.decode("utf-8")
    assert "Enviando 2 pedido(s)" in text and "Pedido 2 de 2" in text and "total 30" in text


@pytest.mark.parametrize("extra,requests,missing", [([], 2, 100), (["--completar"], 3, 0)])
def test_missing_is_a_warning_and_is_redone_only_if_asked(
    csv_file, capsysbinary, extra, requests, missing
):
    client = Classifier({1: "x"})
    assert run(["--csv", csv_file, "--formato", "csv", *extra], client) == 0
    out, err = capsysbinary.readouterr()
    assert len(client.sent) == requests
    assert sum(row[2] == "sem classificação" for row in result(out)) == missing
    assert ("100 de 120 comentários estão sem classificação" in err.decode("utf-8")) is bool(
        missing
    )
    assert "O lote 1 de 2" in err.decode("utf-8")


def test_completing_happens_only_once_and_not_without_balance(csv_file, capsys):
    client = Classifier({1: "x", 3: "y"})
    assert run(["--csv", csv_file, "--completar"], client) == 0
    assert len(client.sent) == 3 and "sem classificação: 100" in capsys.readouterr().out
    client = Classifier({2: AIError("Sem saldo.")})
    assert run(["--csv", csv_file, "--completar"], client) == 0
    assert len(client.sent) == 2 and "Sem saldo." in capsys.readouterr().err


def test_stopping_in_the_middle_writes_what_was_paid(csv_file, tmp_path, capsys):
    target = tmp_path / "parcial.csv"
    args = ["--csv", csv_file, "--formato", "csv", "--saida", str(target)]
    assert run(args, Classifier({2: KeyboardInterrupt()})) == 1
    assert sum(row[2] == "sem classificação" for row in result(target.read_bytes())) == 20
    assert "cancelado" in capsys.readouterr().err
    target.unlink()
    assert run(args, Classifier({1: KeyboardInterrupt()})) == 1 and not target.exists()


@pytest.mark.parametrize("masked", [True, False])
def test_preview_shows_what_would_go_and_sends_nothing(tmp_path, capsys, monkeypatch, masked):
    monkeypatch.setattr("featherbox_kit.outgoing._new_nonce", lambda text: "a1b2")
    monkeypatch.setattr("featherbox_kit.prompts.secrets.token_hex", lambda size: "f0" * size)
    file = tmp_path / "c.txt"
    file.write_text("nota 1, ana@exemplo.com\nnota 2", encoding="utf-8")
    args = [str(file), "--modelo", "deepseek-flash", *([] if masked else ["--sem-mascara"])]
    client = Classifier()
    assert run([*args, "--ver-envio"], client) == 0
    out, err = capsys.readouterr()
    assert not client.sent and "Custo da entrada: " in err
    assert ("ana@exemplo.com" in out) is not masked
    assert run(args, client) == 0
    assert [messages[1]["content"] for messages in client.sent] == [out]


def test_preview_needs_no_key_and_knows_the_default_price(source, capsys, monkeypatch):
    assert run([source, "--ver-envio"]) == 0
    out, err = capsys.readouterr()
    assert "[1] Entrega rápida" in out and "Custo da entrada: " in err
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "http://127.0.0.1:9")
    assert run([source, "--ver-envio"]) == 0
    assert "Custo" not in capsys.readouterr().err, "outro endereço pode ter outro preço"


def test_default_price_is_shown_before_sending(source, client, capsys, monkeypatch):
    monkeypatch.setattr(cli, "client_or_env", lambda given: client)
    assert run([source, "--uso"]) == 0
    err = capsys.readouterr().err
    assert err.index("Custo da entrada: ") < err.index("Tokens: ") < err.index("Custo: ")


def test_columns_by_number_and_without_header(tmp_path, capsysbinary):
    file = tmp_path / "x.csv"
    file.write_bytes(b"nota 1;um texto bem mais longo 2\nnota 2;x 1\n")
    client = Classifier()
    args = ["--csv", str(file), "--sem-cabecalho", "--coluna", "1", "--formato", "csv"]
    assert run(args, client) == 0
    out, _ = capsysbinary.readouterr()
    assert result(out)[0][:2] == ["Coluna 1", "Coluna 2"] and len(result(out)) == 3
    assert "[1] nota 1\n[2] nota 2\n" in client.sent[0][1]["content"]


@pytest.mark.parametrize(
    "column,expected", [("nada", "Colunas: 1 a"), ("9", "não existe"), ("b", "2")]
)
def test_wrong_or_repeated_column_is_explained(tmp_path, capsys, column, expected):
    file = tmp_path / "x.csv"
    file.write_bytes(b"a;b;b\n1;2;3\n")
    client = Classifier()
    assert run(["--csv", str(file), "--coluna", column], client) == 1
    assert expected in capsys.readouterr().err and not client.sent


@pytest.mark.parametrize(
    "args", [[], ["a.txt", "--csv", "b.csv"], ["a.txt", "--coluna", "x"], ["a", "--sem-cabecalho"]]
)
def test_wrong_use_is_two(args, capsys):
    with pytest.raises(SystemExit) as stop:
        run(args, Classifier())
    assert stop.value.code == 2


# -- resumo geral --------------------------------------------------------------
@pytest.fixture
def saved(csv_file, tmp_path):
    target = tmp_path / "analise.json"
    client = Classifier()
    args = ["--csv", csv_file, "--formato", "json", "--saida", str(target)]
    assert run(args, client) == 0 and len(client.sent) == 2, "só os lotes"
    data = json.loads(target.read_text(encoding="utf-8"))
    data["positives"].append({"name": "Falar com ana@exemplo.com", "ids": [1]})
    target.write_text(json.dumps(data), encoding="utf-8")
    return str(target)


@pytest.mark.parametrize("masked", [True, False])
def test_summary_is_asked_apart_and_equals_the_preview(saved, capsys, monkeypatch, masked):
    monkeypatch.setattr("featherbox_kit.outgoing._new_nonce", lambda text: "a1b2")
    monkeypatch.setattr("featherbox_kit.prompts.secrets.token_hex", lambda size: "f0" * size)
    args = ["--resumir", saved, *([] if masked else ["--sem-mascara"])]
    client = Classifier()
    capsys.readouterr()
    assert run([*args, "--ver-envio"], client) == 0
    shown, err = capsys.readouterr()
    assert not client.sent and "Entrega (120)" in shown and "comentário 1" not in shown
    assert ("ana@exemplo.com" in shown) is not masked
    assert run(args, client) == 0
    assert [messages[1]["content"] for messages in client.sent] == [shown]
    assert client.sent[0][0]["content"] in err
    assert "Resumo geral." in capsys.readouterr().out


def test_failed_summary_leaves_the_saved_analysis(saved, tmp_path, capsys):
    before = Path(saved).read_bytes()
    target = tmp_path / "final.txt"
    args = ["--resumir", saved, "--saida", str(target)]
    assert run(args, Classifier({1: "x"})) == 1
    assert "não foi feito" in capsys.readouterr().err and not target.exists()
    assert Path(saved).read_bytes() == before
    with pytest.raises(SystemExit):
        run([*args, "--completar"], Classifier())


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


def test_refusing_to_complete_keeps_what_was_paid(csv_file, monkeypatch, capsys):
    monkeypatch.setattr(cli_ai, "someone_is_there", lambda: True)
    monkeypatch.setattr(sys, "stdin", io.StringIO("s\nn\n"))
    client = Classifier({1: "x"})
    assert cli.main(["--csv", csv_file, "--completar"], client) == 0
    out, err = capsys.readouterr()
    assert len(client.sent) == 2 and "sem classificação: 100" in out
    assert "O que faltou não foi pedido" in err
