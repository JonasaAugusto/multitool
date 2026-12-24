import io
import subprocess
import sys
from pathlib import Path

import pytest

from featherbox_kit import cli_ai
from featherbox_kit.ai import AIConnectionError
from featherbox_kit.data import JsonData

from .. import cli, logic
from .test_logic import FINAL, FIRST, NEXT, Script
from .test_scores import ANSWER, notes

PACKAGE = cli.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]
OFFLINE = AIConnectionError("Sem conexão.")


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_BASE_URL", raising=False)


@pytest.fixture
def typed(monkeypatch):
    def set_input(text):
        data = io.BytesIO(text.encode() if isinstance(text, str) else text)
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(data, "cp1252"))

    return set_input


def ai_run(args, client):
    """Como num script, com --sim. A pergunta antes do envio tem testes próprios, no fim."""
    return cli.main([*args, "--sim"], client)


@pytest.mark.parametrize("ending", ["/fim\nnunca lida\n", ""])
def test_conversation_in_the_terminal(typed, capsys, ending):
    typed("\ufeffSou analista há três anos.\r\n\r\n" + ending)
    client = Script(FIRST, NEXT, FINAL)
    assert ai_run(["Vaga de suporte", "--uso"], client) == 0
    out, err = capsys.readouterr()
    assert out.startswith(
        "Entrevistador:\nFale sobre você.\n\n"
        "Feedback:\nSeja mais concreto.\n\n"
        "Notas:\nClareza: sem nota\nConteúdo: sem nota\nExemplos: sem nota\n"
        "Objetividade: sem nota\nMédia: sem nota (0 de 4 critérios)\n"
        f"{logic.OPINION}\n\n"
        "Entrevistador:\nCite um projeto.\n\n"
        "Avaliação final:\nBom começo.\n\nPontos fortes:\n• clareza\n\n"
        "O que melhorar:\n• exemplos\n\nNotas:\n"
    )
    assert out.endswith(f"Média: sem nota (0 de 4 critérios)\n{logic.OPINION}\n\n")
    assert "entrada 30, saída 15, total 45" in err
    assert ">\nSou analista há três anos.\n</resposta" in client.calls[1][0][-1]["content"]
    assert len(client.calls) == 3


def test_context_model_and_file(typed, tmp_path, capsys):
    context, target = tmp_path / "vaga.txt", tmp_path / "conversa.txt"
    context.write_text("nível pleno", "utf-8")
    typed("minha resposta\n/fim\n")
    client = Script(FIRST, NEXT, FINAL)
    args = ["Vaga", "--contexto", str(context), "--modelo", "outro", "--saida", str(target)]
    assert ai_run(args, client) == 0
    assert "nível pleno" in client.calls[0][0][1]["content"]
    assert {model for _, model, _, _ in client.calls} == {"outro"}
    out, err = capsys.readouterr()
    assert out == "" and "Fale sobre você." in err
    saved = target.read_text("utf-8")
    assert "Você:\nminha resposta\n\nFeedback:\n" in saved and "Avaliação final:" in saved


def test_failed_turn_keeps_the_answer_and_can_be_repeated(typed, capsys):
    typed("minha resposta\n\n/fim\n/fim\n")
    client = Script(FIRST, OFFLINE, NEXT, OFFLINE, FINAL)
    assert ai_run(["Vaga"], client) == 0
    out, err = capsys.readouterr()
    assert "Sem conexão. A resposta foi mantida" in err and "Digite /fim para tentar" in err
    assert client.calls[1][0] == client.calls[2][0] and client.calls[3][0] == client.calls[4][0]
    assert out.count("Feedback:") == 1 and "Bom começo." in out


def test_failed_answer_can_be_replaced(typed):
    typed("resposta alfa\nresposta beta\n")
    client = Script(FIRST, OFFLINE, NEXT, FINAL)
    assert ai_run(["Vaga"], client) == 0
    sent = " ".join(m["content"] for m in client.calls[-1][0])
    assert "beta" in sent and "alfa" not in sent and len(client.calls[-1][0]) == 6


def test_file_keeps_what_was_answered_when_the_end_fails(typed, tmp_path, capsys):
    target = tmp_path / "conversa.txt"
    typed("respondida\nperdida\n")
    client = Script(FIRST, NEXT, OFFLINE, OFFLINE)
    assert ai_run(["Vaga", "--saida", str(target)], client) == 1
    saved = target.read_text("utf-8")
    assert "Você:\nrespondida\n" in saved and "Você (não enviada):\nperdida\n" in saved
    assert "fica fora da avaliação" in capsys.readouterr().err


@pytest.mark.parametrize("text", ["", "\n\n", "/fim\n"])
def test_no_answers_no_evaluation(typed, tmp_path, capsys, text):
    target = tmp_path / "conversa.txt"
    typed(text)
    client = Script(FIRST)
    assert ai_run(["Vaga", "--saida", str(target)], client) == 1
    assert "não há o que avaliar" in capsys.readouterr().err
    assert len(client.calls) == 1 and not target.exists()


def test_limits(typed, capsys, monkeypatch):
    monkeypatch.setattr(logic, "MAX_ANSWERS", 1)
    typed("x" * (logic.MAX_ANSWER_CHARS + 1) + "\nboa\nmais uma\n")
    client = Script(FIRST, NEXT, FINAL)
    assert ai_run(["Vaga"], client) == 0
    err = capsys.readouterr().err
    assert "grande demais" in err and "Limite de 1 respostas" in err and len(client.calls) == 3


def test_input_errors_send_nothing(typed, tmp_path, capsys):
    typed("resposta\n")
    existing = tmp_path / "conversa.txt"
    existing.write_text("meu")
    client = Script()
    for args, expected in (
        ([" "], "Diga o tema"),
        (["Vaga", "--contexto", str(tmp_path / "nada")], "ler"),
        (["Vaga", "--saida", str(existing)], "--substituir"),
    ):
        assert ai_run(args, client) == 1
        out, err = capsys.readouterr()
        assert out == "" and err.startswith("Erro: ") and expected in err
    assert not client.calls and existing.read_text() == "meu"
    with pytest.raises(SystemExit) as stop:
        cli.main(["Vaga", "--contexto", "-"], client)
    assert stop.value.code == 2


def test_failed_start_and_bad_encoding(typed, capsys):
    typed("resposta\n")
    assert ai_run(["Vaga"], Script(OFFLINE)) == 1
    assert capsys.readouterr().err == "Erro: Sem conexão.\n"
    typed(b"a\xe7\xe3o\n")
    assert ai_run(["Vaga"], Script(FIRST)) == 1
    assert "UTF-8" in capsys.readouterr().err


def test_missing_key():
    done = subprocess.run(
        [sys.executable, "-m", cli.__name__, "Vaga"],
        input=b"resposta\n",
        capture_output=True,
        cwd=ROOT,
        timeout=60,
    )
    message = done.stderr.decode("utf-8")
    assert done.returncode == 1 and done.stdout == b""
    assert "DEEPSEEK_API_KEY" in message and "Traceback" not in message


def test_help_warns_about_sending(capsys):
    with pytest.raises(SystemExit) as stop:
        cli.main(["--help"])
    assert stop.value.code == 0
    text = " ".join(capsys.readouterr().out.split())
    assert "enviados à DeepSeek" in text and "/fim" in text


def test_scores_after_each_answer_and_at_the_end(typed, capsys):
    typed(f"{ANSWER}\n/fim\n")
    invented = notes(clareza={"quote": "Fui eleito o melhor do ano"}, exemplos={"value": 12})
    client = Script(FIRST, {**NEXT, "notas": invented}, {**FINAL, "notas": notes()})
    assert ai_run(["Vaga"], client) == 0
    out, err = capsys.readouterr()
    left_out = "Fora da média: 1 nota não conferida."
    assert f"Média: 7,0 (2 de 4 critérios). {left_out}\n{logic.OPINION}" in out
    assert f"Média: 7,0 (4 de 4 critérios)\n{logic.OPINION}" in out
    assert "Trecho não conferido: “Fui eleito o melhor do ano”" in out
    assert "Aviso: Clareza: a IA citou algo que você não disse" in err
    assert "Aviso: Exemplos: sem nota." in err and "Aviso" not in out


def test_refused_reply_counts_in_the_usage(typed, capsys):
    typed("resposta\n\n/fim\n")
    assert ai_run(["Vaga", "--uso"], Script(FIRST, {"pergunta": ""}, NEXT, FINAL)) == 0
    assert "total 60" in capsys.readouterr().err


def test_preview_sends_nothing_and_needs_no_key(tmp_path, capsys):
    context = tmp_path / "vaga.txt"
    context.write_text("falar com ana@exemplo.com.br", "utf-8")
    args = ["Vaga", "--contexto", str(context), "--ver-envio"]
    assert cli.main(args) == 0
    out, err = capsys.readouterr()
    assert "falar com [[EMAIL-" in out and "ana@" not in out + err
    assert "nada foi enviado" in err and "EMAIL 1" in err and "simulação de entrevista" in err
    client = Script()
    assert ai_run([*args, "--sem-mascara"], client) == 0
    assert "ana@exemplo.com.br" in capsys.readouterr().out and not client.calls


def test_personal_data_is_masked_when_sent(typed, capsys):
    typed("meu e-mail é ana@exemplo.com.br\n/fim\n")
    client = Script(FIRST, NEXT, FINAL)
    assert ai_run(["Vaga"], client) == 0
    assert "ana@" not in str(client.calls)


def test_nothing_is_kept_unless_asked(typed, tmp_path):
    target = tmp_path / "dados.json"
    typed("resposta\n/fim\n")
    assert ai_run(["Vaga", "--dados", str(target)], Script(FIRST, NEXT, FINAL)) == 0
    assert not list(tmp_path.iterdir())


def test_save_list_and_erase(typed, tmp_path, capsys):
    target = tmp_path / "dados.json"
    stored = ["--dados", str(target)]
    for theme in ("Primeira", "Segunda"):
        typed(f"{ANSWER}\n/fim\n")
        client = Script(FIRST, {**NEXT, "notas": notes()}, {**FINAL, "notas": notes()})
        assert ai_run([theme, "--guardar", *stored], client) == 0
        assert "não é cifrado" in capsys.readouterr().err
    data = JsonData(target)
    data.add("entrevistas", {"versao": 2})
    assert cli.main(["--historico", *stored]) == 0  # sem chave e sem IA
    out, err = capsys.readouterr()
    assert out.index("Segunda") < out.index("Primeira") and out.count(ANSWER) == 2
    assert "Média: 7,0 (4 de 4 critérios)" in out and "1 registro(s) não puderam" in err
    assert cli.main(["--apagar-historico", *stored]) == 0
    assert "apagadas: 3" in capsys.readouterr().err
    assert "atendimento" not in target.read_text("utf-8")
    assert cli.main(["--historico", *stored]) == 0
    assert "Nenhuma entrevista guardada" in capsys.readouterr().err


def test_interrupted_interview_is_saved_as_incomplete(typed, tmp_path, capsys):
    target = tmp_path / "dados.json"
    typed("resposta\n")
    client = Script(FIRST, NEXT, OFFLINE)
    assert ai_run(["Vaga", "--guardar", "--dados", str(target)], client) == 1
    capsys.readouterr()
    assert cli.main(["--historico", "--dados", str(target)]) == 0
    assert "Vaga (incompleta" in capsys.readouterr().out


def test_unreadable_data_file_is_refused_before_sending(typed, tmp_path):
    target = tmp_path / "dados.json"
    target.write_text("meu texto")
    typed("resposta\n")
    client = Script(FIRST)
    assert ai_run(["Vaga", "--guardar", "--dados", str(target)], client) == 1
    assert not client.calls and target.read_text() == "meu texto"


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["Vaga", "--guardar"],
        ["--historico"],
        ["--apagar-historico"],
        ["Vaga", "--apagar-historico", "--dados", "x.json"],
        ["--historico", "--apagar-historico", "--dados", "x.json"],
        ["Vaga", "--guardar", "--dados", "x.json", "--saida", "./x.json"],
    ],
)
def test_wrong_usage(args, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    client = Script()
    with pytest.raises(SystemExit) as stop:
        cli.main(args, client)
    assert stop.value.code == 2 and not client.calls and not list(tmp_path.iterdir())


class Terminal(io.RawIOBase):
    """Entrega uma linha por leitura, como o terminal, e depois o fim da entrada."""

    def __init__(self, *lines):
        super().__init__()
        self.lines = [f"{line}\n".encode() for line in lines]

    def readable(self):
        return True

    def readinto(self, buffer):
        line = self.lines.pop(0) if self.lines else b""
        buffer[: len(line)] = line
        return len(line)


@pytest.fixture
def terminal(monkeypatch):
    def set_lines(*lines):
        monkeypatch.setattr(cli_ai, "someone_is_there", lambda: True)
        stream = io.TextIOWrapper(io.BufferedReader(Terminal(*lines)), "utf-8")
        monkeypatch.setattr(sys, "stdin", stream)

    return set_lines


def test_each_sending_is_shown_and_confirmed(terminal, capsys):
    terminal("s", "meu e-mail é ana@exemplo.com.br", "s", "/fim", "s")
    client = Script(FIRST, NEXT, FINAL)
    assert cli.main(["Vaga"], client) == 0
    err = capsys.readouterr().err
    assert len(client.calls) == err.count("[s/N]") == 3 and "ana@" not in err
    shown = err.split("[s/N]")
    assert all(message["content"] in shown[0] for message in client.calls[0][0])
    for part, call in zip(shown[1:], client.calls[1:], strict=False):
        assert call[0][-1]["content"] in part and "a conversa até aqui" in part


def test_a_refused_answer_stays_here_and_can_be_replaced(terminal, capsys):
    terminal("s", "alfa", "n", "beta", "s", "/fim", "n", "/fim", "s")
    client = Script(FIRST, NEXT, FINAL)
    assert cli.main(["Vaga"], client) == 0
    assert len(client.calls) == 3 and "alfa" not in str(client.calls)
    assert "beta" in str(client.calls) and capsys.readouterr().err.count("não confirmado") == 2


@pytest.mark.parametrize("someone", [True, False])
def test_nothing_leaves_without_a_yes(terminal, monkeypatch, tmp_path, capsys, someone):
    terminal("n", "resposta")
    monkeypatch.setattr(cli_ai, "someone_is_there", lambda: someone)
    client, target = Script(FIRST), tmp_path / "conversa.txt"
    assert cli.main(["Vaga", "--saida", str(target)], client) == 1
    assert "nada foi enviado" in capsys.readouterr().err
    assert not client.calls and not target.exists()
