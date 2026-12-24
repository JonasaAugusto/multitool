import io
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from featherbox_kit import cli_ai
from featherbox_kit.data import JsonData

from .. import cli, runner
from .test_logic import GITHUB, ChatOnly

REPLY = json.dumps(
    {"risco": "medio", "resumo": "Lista\x1b[2J arquivos.", "motivos": ["um", "dois"]}
)

PACKAGE = cli.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="executa cmd")


def run(args, client=None):
    """Como num script, com --sim. A pergunta antes do envio tem um teste próprio, no fim."""
    return cli.main([*args, "--sim"], client)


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
    assert run(args, client) == 0
    out, err = capsys.readouterr()
    assert out.startswith("Risco médio") and "Lista?[2J arquivos.\n• um\n• dois\n" in out
    assert "total 15" in err
    messages, model, _, _ = client.calls[0]
    assert model == "outro"
    assert json.loads(messages[1]["content"]) == {"shell": "cmd", "comando": "dir /b"}


def test_review_of_standard_input(monkeypatch, capsys):
    client = ChatOnly(REPLY)
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO("echo ação\r\n".encode())))
    assert run(["revisar", "--arquivo", "-", "--tipo", "powershell"], client) == 0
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
        assert run(args, client) == 1
        out, err = capsys.readouterr()
        assert out == "" and expected in err
    assert not client.calls and existing.read_text() == "meu"


def test_bad_reply_and_missing_key(library, capsys):
    args = ["revisar", "listar arquivos", *_data(library)]
    assert run(args, ChatOnly('{"risco": "nenhum", "resumo": "x"}')) == 1
    assert "formato esperado" in capsys.readouterr().err
    assert run(args) == 1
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


# -- rodar --------------------------------------------------------------------
@pytest.fixture
def started(monkeypatch):
    """Registra o que seria executado, sem executar."""
    plans = []

    def fake_start(self):
        plans.append(self.plan)
        self.exit_code = 0
        self._done.set()

    monkeypatch.setattr(runner.CommandRun, "start", fake_start)
    return plans


@pytest.fixture
def typed(monkeypatch):
    """Finge uma pessoa no terminal; ajuste .answer. As perguntas ficam em .questions."""

    class Person:
        sending = "s\n"  # resposta à pergunta do envio, que vem antes
        answer = ""
        questions: list[str] = []

        def ask(self, question):
            self.questions.append(question)
            return self.answer

    person = Person()
    person.questions = []
    monkeypatch.setattr(cli, "_is_terminal", lambda stream: True)
    monkeypatch.setattr(cli, "_ask", person.ask)
    monkeypatch.setattr(cli_ai, "someone_is_there", lambda: True)
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(readline=lambda: person.sending))
    return person


def _risk(level):
    return ChatOnly(json.dumps({"risco": level, "resumo": "Lista.", "motivos": []}))


@pytest.mark.parametrize("extra", [[], ["--sem-revisao"]])
def test_redirected_input_never_runs(library, extra):
    for stdin in ({"input": b"rodar\nassumo o risco\n"}, {"stdin": subprocess.DEVNULL}):
        done = subprocess.run(
            [sys.executable, "-m", cli.__name__, "rodar", "listar arquivos", *_data(library)]
            + extra,
            capture_output=True,
            cwd=ROOT,
            timeout=60,
            **stdin,
        )
        assert done.returncode == 2 and done.stdout == b""
        assert "terminal" in done.stderr.decode("utf-8")


def test_refusal_comes_before_sending(library, started, capsys):
    client = _risk("baixo")
    assert cli.main(["rodar", "listar arquivos", *_data(library)], client) == 2
    assert not client.calls and not started


@pytest.mark.skipif(sys.platform != "win32", reason="NUL do Windows")
def test_the_null_device_is_not_a_person():
    with open("NUL") as null:
        assert null.isatty() and not cli._is_terminal(null)


def test_there_is_no_way_to_skip_the_question(library, typed, started):
    for option in ("--sim", "-y", "--yes", "--confirmar", "--forcar"):
        with pytest.raises(SystemExit) as stop:
            cli.main(["rodar", "listar arquivos", *_data(library), option], _risk("baixo"))
        assert stop.value.code == 2
    assert not started and not typed.questions


@windows_only
@pytest.mark.parametrize(
    "level,answer,runs",
    [
        ("baixo", "rodar\n", True),
        ("medio", " RODAR \r\n", True),
        ("baixo", "\n", False),
        ("baixo", "", False),
        ("baixo", "s\n", False),
        ("baixo", "assumo o risco\n", False),
        ("alto", "rodar\n", False),
        ("alto", "assumo o risco\n", True),
    ],
)
def test_only_the_right_confirmation_runs(library, typed, started, capsys, level, answer, runs):
    typed.answer = answer
    code = cli.main(["rodar", "listar arquivos", *_data(library)], _risk(level))
    assert len(started) == int(runs) and code == (0 if runs else 1)
    assert ("assumo o risco" in typed.questions[0]) == (level == "alto")
    assert ("Nada foi executado" in capsys.readouterr().err) != runs


@windows_only
@pytest.mark.parametrize(
    "command,expected",
    [
        ("d^el /s /q x", "verificação local encontrou risco alto"),
        ("programa-desconhecido", "NÃO AVALIADO"),
    ],
)
def test_the_ai_alone_cannot_release(typed, started, tmp_path, capsys, command, expected):
    file = tmp_path / "lote.txt"
    file.write_text(command, "utf-8")
    args = ["rodar", "--arquivo", str(file), "--tipo", "cmd"]
    typed.answer = "rodar"
    assert cli.main(args, _risk("baixo")) == 1 and not started
    assert expected in capsys.readouterr().err and "assumo o risco" in typed.questions[0]
    typed.answer = "assumo o risco"
    assert cli.main(args, _risk("baixo")) == 0 and len(started) == 1


def test_review_shows_the_local_alerts_first(tmp_path, capsys):
    file = tmp_path / "comando.txt"
    file.write_text("Remove-Item x -Recurse", "utf-8")
    assert run(["revisar", "--arquivo", str(file), "--tipo", "powershell"], _risk("baixo")) == 0
    out = capsys.readouterr().out
    assert out.startswith("Risco ALTO") and out.index("Verificação local") < out.index("Lista.")


@windows_only
@pytest.mark.parametrize("how", ["sem chave", "falha", "--sem-revisao"])
def test_without_a_review_the_stronger_confirmation_is_needed(library, typed, started, capsys, how):
    client = None if how == "sem chave" else ChatOnly("{quebrado")
    args = ["rodar", "listar arquivos", *_data(library)]
    if how == "--sem-revisao":
        args.append(how)
    typed.answer = "rodar"
    assert cli.main(args, client) == 1 and not started
    assert "NÃO HOUVE REVISÃO" in capsys.readouterr().err
    typed.answer = "assumo o risco"
    assert cli.main(args, client) == 0 and len(started) == 1
    if how == "--sem-revisao":
        assert not client.calls


@windows_only
def test_shows_exactly_what_will_run(library, typed, started, tmp_path, capsys):
    client = _risk("baixo")
    file = tmp_path / "lote.txt"
    file.write_bytes("echo ação\r\necho dois\r\n\r\n".encode())
    typed.answer = "rodar"
    args = ["rodar", "--arquivo", str(file), "--tipo", "cmd", "--pasta", str(tmp_path)]
    assert cli.main(args, client) == 0
    out, err = capsys.readouterr()
    plan = started[0]
    assert plan.command == "echo ação\necho dois" and plan.cwd == tmp_path.resolve()
    assert json.loads(client.calls[0][0][1]["content"])["comando"] == plan.command
    assert out == "" and "  | echo ação\n  | echo dois\n" in err
    assert plan.invocation in err and f"Pasta de trabalho: {tmp_path.resolve()}" in err


@windows_only
def test_nothing_is_asked_when_the_command_is_refused(library, typed, started, tmp_path, capsys):
    client = _risk("baixo")
    saved = _data(library)
    for args, expected in (
        (["rodar", "saudação", *saved], "só texto"),
        (["rodar", "invisível", *saved], "U+202E"),
        (["rodar", "listar arquivos", *saved, "--pasta", str(tmp_path / "nao")], "não existe"),
    ):
        assert cli.main(args, client) == 1
        assert expected in capsys.readouterr().err
    assert not typed.questions and not client.calls and not started


@windows_only
def test_a_title_cannot_forge_the_screen(library, typed, started, capsys):
    typed.answer = "nao"
    assert cli.main(["rodar", library.items("snippets")[2][0], *_data(library)], _risk("baixo"))
    err = capsys.readouterr().err
    assert "\x1b" not in err and "Snippet: Falso?[2J título\n" in err


@windows_only
@pytest.mark.parametrize(
    "text,expected,code",
    [
        ("echo olá\necho dois\nexit /b 3", ["olá", "dois"], 3),
        ("echo um & exit 0", ["um"], 0),
        ("exit -1", [], -1),
    ],
)
def test_approved_command_really_runs(typed, tmp_path, capsys, text, expected, code):
    file = tmp_path / "lote.txt"
    file.write_text(text, "utf-8")
    typed.answer = "rodar"
    args = ["rodar", "--arquivo", str(file), "--tipo", "cmd", "--pasta", str(tmp_path)]
    assert cli.main(args, _risk("baixo")) == code
    assert capsys.readouterr().out.split() == expected


@windows_only
def test_interrupting_stops_the_command(typed, tmp_path, monkeypatch, capsys):
    file = tmp_path / "lote.txt"
    file.write_text("ping -n 60 127.0.0.1 >nul", "utf-8")
    runs = []
    original = runner.CommandRun.drain

    def interrupt(self):
        if self in runs:
            return original(self)
        runs.append(self)
        raise KeyboardInterrupt

    monkeypatch.setattr(runner.CommandRun, "drain", interrupt)
    typed.answer = "rodar"
    args = ["rodar", "--arquivo", str(file), "--tipo", "cmd", "--pasta", str(tmp_path)]
    assert cli.main(args, _risk("baixo")) == 130
    assert runs[0].done and runs[0].stopped and "Interrompido" in capsys.readouterr().err


# -- segredos -----------------------------------------------------------------
@pytest.fixture
def secret_file(tmp_path):
    file = tmp_path / "segredo.txt"
    file.write_text(f"echo um\necho {GITHUB}\n", "utf-8")
    return ["--arquivo", str(file), "--tipo", "cmd"]


def test_review_points_out_the_secret_before_sending(secret_file, capsys):
    seen = []

    class Watching(ChatOnly):
        async def chat(self, *args, **kwargs):
            seen.append(capsys.readouterr().err)
            return await super().chat(*args, **kwargs)

    client = Watching(json.dumps({"risco": "baixo", "resumo": "Usa [[TOKEN-a1b2-1]]."}))
    assert run(["revisar", *secret_file], client) == 0
    out, err = capsys.readouterr()
    assert "não será enviado à IA: linha 2: token do GitHub" in seen[0]
    assert "Usa (segredo oculto)." in out
    assert GITHUB not in seen[0] + out + err + str(client.calls)


@windows_only
def test_run_hides_the_secret_from_the_ai_but_not_from_the_command(
    secret_file, typed, started, capsys
):
    client = _risk("baixo")
    typed.answer = "rodar"
    assert cli.main(["rodar", *secret_file], client) == 0
    err = capsys.readouterr().err
    assert GITHUB not in str(client.calls) and "linha 2: token do GitHub" in err
    assert err.count(GITHUB) == 1  # só na caixa do comando exato
    assert started[0].command == f"echo um\necho {GITHUB}"


@pytest.mark.parametrize("action", ["revisar", "rodar"])
def test_preview_shows_what_would_be_sent_and_stops(
    secret_file, typed, started, capsys, action, monkeypatch
):
    client = _risk("baixo")
    monkeypatch.setattr("featherbox_kit.outgoing._new_nonce", lambda text: "a1b2")
    assert cli.main([action, *secret_file, "--ver-envio"]) == 0  # nem a chave é exigida
    preview = capsys.readouterr()
    assert GITHUB not in preview.out + preview.err and "nada foi enviado" in preview.err
    assert not started and not typed.questions
    assert cli.main([action, *secret_file, "--ver-envio"], client) == 0
    capsys.readouterr()
    assert not client.calls
    run(["revisar", *secret_file], client)
    assert client.calls[0][0][1]["content"] == preview.out


@pytest.mark.parametrize("action", ["revisar", "rodar"])
def test_personal_data_leaves_only_if_asked(tmp_path, typed, started, capsys, action):
    file = tmp_path / "comando.txt"
    file.write_text("scp dados.zip ana@servidor.com:/tmp", "utf-8")
    args = [action, "--arquivo", str(file), "--tipo", "cmd", "--ver-envio"]
    assert cli.main(args) == 0
    out, err = capsys.readouterr()
    assert "[[EMAIL-" in out and "ana@" not in out + err and "linha 1: e-mail" in err
    assert "destino de uma conexão" in err and "--sem-mascara" in err
    assert cli.main([*args, "--sem-mascara"]) == 0
    out, err = capsys.readouterr()
    assert "ana@servidor.com" in out and "destino" not in err and not started


def test_run_help_explains_the_exit_code(capsys):
    with pytest.raises(SystemExit) as stop:
        cli.main(["rodar", "--help"])
    assert stop.value.code == 0
    text = " ".join(capsys.readouterr().out.split())
    assert "código de saída é o do próprio comando" in text and "assumo o risco" in text


# -- gerar ----------------------------------------------------------------------
def _answer(command, **fields):
    reply = {"terminal": "powershell", "comando": command, "titulo": "t", "explicacao": "Lista."}
    return json.dumps({**reply, "risco": "baixo", **fields})


GENERATE = ["gerar", "listar os maiores arquivos", "--tipo", "powershell"]


def test_generate_prints_only_the_command_and_runs_nothing(capsys, started, tmp_path):
    client = ChatOnly(_answer("Get-ChildItem", cuidados=["Leia\x1b[2J."]))
    assert run([*GENERATE, "--modelo", "outro", "--uso"], client) == 0
    out, err = capsys.readouterr()
    assert out == "Get-ChildItem\n" and client.calls[0][1] == "outro"
    assert "Risco baixo" in err and "Lista." in err and "\x1b" not in err
    assert "não garantem que o comando é seguro" in err and "Nada foi executado." in err
    assert "total 15" in err and started == []
    target = tmp_path / "comando.txt"
    assert run([*GENERATE, "--saida", str(target)], client) == 0
    assert target.read_text("utf-8") == "Get-ChildItem\n" and capsys.readouterr().out == ""


def test_generate_warns_about_danger_and_blanks(capsys, started):
    client = ChatOnly(_answer("Remove-Item -Recurse -Force <PASTA>"))
    assert run(GENERATE, client) == 0
    out, err = capsys.readouterr()
    assert out == "Remove-Item -Recurse -Force <PREENCHER_PASTA>\n" and started == []
    assert err.startswith("Risco ALTO") and "Preencha antes de rodar: <PREENCHER_PASTA>" in err


def test_generate_refuses_bad_replies_and_requests(capsys, tmp_path):
    client = ChatOnly(_answer("dir \u202eabc"))
    assert run([*GENERATE, "--uso"], client) == 1
    out, err = capsys.readouterr()
    assert out == "" and "U+202E" in err and "total 15" in err
    existing = tmp_path / "existe.txt"
    existing.write_text("meu")
    client = ChatOnly(_answer("dir"))
    assert run(["gerar", " ", "--tipo", "cmd"], client) == 1
    assert run([*GENERATE, "--saida", str(existing)], client) == 1
    assert not client.calls and existing.read_text() == "meu"
    capsys.readouterr()
    assert run(GENERATE) == 1
    assert "DEEPSEEK_API_KEY" in capsys.readouterr().err


@pytest.mark.parametrize("personal", [True, False])
def test_generate_preview_is_what_would_be_sent(capsys, monkeypatch, personal):
    monkeypatch.setattr("featherbox_kit.outgoing._new_nonce", lambda text: "a1b2")
    monkeypatch.setattr("featherbox_kit.prompts.secrets.token_hex", lambda size: "0f" * size)
    args = ["gerar", f"usar {GITHUB} e avisar ana@empresa.com.br", "--tipo", "powershell"]
    args += [] if personal else ["--sem-mascara"]
    assert run([*args, "--ver-envio"]) == 0  # nem a chave é exigida
    preview = capsys.readouterr()
    client = ChatOnly(_answer("Get-ChildItem"))
    assert run([*args, "--ver-envio"], client) == 0 and not client.calls
    assert run(args, client) == 0
    system, user = client.calls[0][0]
    assert user["content"] == preview.out and system["content"] in preview.err
    assert GITHUB not in preview.out + preview.err
    assert ("ana@empresa.com.br" in preview.out) != personal


def test_blanks_block_running_a_saved_command(library, typed, started, capsys):
    typed.answer = "assumo o risco"
    data = {"content": "Get-ChildItem <PREENCHER_PASTA>", "kind": "powershell", "tags": []}
    library.add("snippets", {"title": "Com lacuna", **data})
    client = ChatOnly(REPLY)
    for extra in ([], ["--sem-revisao"]):
        assert cli.main(["rodar", "com lacuna", *_data(library), *extra], client) == 1
        assert "Preencha antes de rodar: <PREENCHER_PASTA>" in capsys.readouterr().err
    assert not started and not typed.questions and not client.calls
    assert run(["revisar", "com lacuna", *_data(library)], client) == 0  # só não roda
    assert "Preencha antes" in capsys.readouterr().err


def test_there_is_no_option_to_generate_and_run(capsys):
    for extra in (["--rodar"], ["--executar"]):  # o --sim só dispensa a pergunta do envio
        with pytest.raises(SystemExit) as stop:
            run([*GENERATE, *extra], ChatOnly(_answer("dir")))
        assert stop.value.code == 2
    with pytest.raises(SystemExit):
        cli.main(["gerar", "--help"])
    assert "execut" in capsys.readouterr().out


# -- confirmação do envio ---------------------------------------------------------
@pytest.mark.parametrize("args", [["revisar"], GENERATE])
@pytest.mark.parametrize("typed,sent", [("s\n", True), ("\n", False), (None, False)])
def test_nothing_leaves_without_a_yes(library, monkeypatch, capsys, args, typed, sent):
    """``None``: ninguém no terminal, como num script sem --sim."""
    monkeypatch.setattr(cli_ai, "someone_is_there", lambda: typed is not None)
    monkeypatch.setattr(sys, "stdin", io.StringIO(typed or "s\n"))
    client = ChatOnly(_answer("dir") if args == GENERATE else REPLY)
    if args != GENERATE:
        args = [*args, "listar arquivos", *_data(library)]
    assert cli.main(args, client) == (0 if sent else 1)
    out, err = capsys.readouterr()
    assert len(client.calls) == sent and bool(out) == sent
    assert ("[s/N]" in err) == (typed is not None) and ("nada foi enviado" in err) != sent
    if sent:  # o que foi mostrado é o que saiu
        assert all(message["content"] in err for message in client.calls[0][0])


@windows_only
def test_running_shows_the_sending_first_and_a_no_stops_everything(library, typed, started, capsys):
    client = _risk("baixo")
    typed.answer, typed.sending = "rodar", "n\n"
    args = ["rodar", "listar arquivos", *_data(library)]
    assert cli.main(args, client) == 1
    err = capsys.readouterr().err
    assert "nada foi enviado nem executado" in err and "--sem-revisao" in err
    assert not client.calls and not started and not typed.questions
    typed.sending = "s\n"
    assert cli.main(args, client) == 0 and len(started) == 1
    err = capsys.readouterr().err
    assert all(message["content"] in err for message in client.calls[0][0])
