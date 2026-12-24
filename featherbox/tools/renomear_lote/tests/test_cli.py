import _thread
import io
import os
import subprocess
import sys

import pytest

from featherbox_kit import cli_ai

from .. import apply, cli, journal, plan
from .test_apply import before_step, born, preview, write
from .test_suggest import FakeAI, renamed


@pytest.fixture(autouse=True)
def local(tmp_path, monkeypatch):
    """O histórico padrão também fica na pasta do teste."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    return tmp_path / "local" / "renomear_lote" / "historico.json"


def run(*args):
    return cli.main([str(arg) for arg in args])


@pytest.fixture
def interrupted(folder, local):
    """Um lote que parou com o primeiro arquivo no nome provisório."""
    write(folder, "a.txt", "b.txt")
    book = journal.Journal(cli.JsonData(local))
    built = preview(folder, {"a.txt": "x.txt", "b.txt": "y.txt"})
    batch = journal.new_batch(apply._checked(built))
    book.begin(batch)
    os.rename(folder / "a.txt", folder / batch.entries[0].temporary)
    return batch


def test_without_apply_it_only_shows(folder, local, capsys):
    write(folder, "a.txt", "b.txt")
    assert run(folder, "--prefixo", "novo ") == 0
    out, err = capsys.readouterr()
    assert out.splitlines() == [
        f"{folder}:",
        "  a.txt -> novo a.txt",
        "  b.txt -> novo b.txt",
        "Mudam: 2. Bloqueados: 0. Total: 2.",
    ]
    assert "Nada foi renomeado" in err
    assert born(folder) == {"a.txt": "a.txt", "b.txt": "b.txt"} and not local.exists()


def test_apply_and_undo(folder, local, capsys):
    write(folder, "a.txt", "b.txt")
    assert run(folder, "--numerar", "antes", "--espacos", "_", "--aplicar") == 0
    out, err = capsys.readouterr()
    assert "a.txt -> 001_a.txt" in out and "2 arquivos renomeados." in out
    assert "--desfazer" in err and local.exists()
    assert born(folder) == {"001_a.txt": "a.txt", "002_b.txt": "b.txt"}
    assert run("--desfazer") == 0
    assert "2 arquivos voltaram ao nome original." in capsys.readouterr().out
    assert born(folder) == {"a.txt": "a.txt", "b.txt": "b.txt"}
    assert run("--desfazer") == 1
    assert "Nenhum lote para desfazer" in capsys.readouterr().err


def test_a_blocked_name_stops_the_batch(folder, local, capsys):
    write(folder, "a.txt", "b.txt")
    command = (folder, "--localizar", "a", "--trocar-por", "CON")
    assert run(*command) == 0
    assert "a.txt -> CON.txt  [bloqueado: CON é um nome reservado" in capsys.readouterr().out
    assert run(*command, "--aplicar") == 1
    assert "Nada foi renomeado" in capsys.readouterr().err
    assert born(folder) == {"a.txt": "a.txt", "b.txt": "b.txt"} and not local.exists()


def test_nothing_to_change(folder, capsys):
    write(folder, "a.txt")
    assert run(folder, "--localizar", "zzz", "--aplicar") == 0
    assert "Não há o que mudar." in capsys.readouterr().out


def test_pending_shows_without_changing(folder, interrupted, capsys):
    before = born(folder)
    assert run("--pendente") == 0
    out = capsys.readouterr().out
    assert f'a.txt -> x.txt  [agora "{interrupted.entries[0].temporary}"]' in out
    assert 'b.txt -> y.txt  [agora "b.txt"]' in out and "--concluir" in out
    assert born(folder) == before
    assert run(folder, "--prefixo", "n", "--aplicar") == 1
    assert "Um lote anterior não terminou" in capsys.readouterr().err
    assert born(folder) == before


@pytest.mark.parametrize(
    ("option", "after"), [("--desfazer", ["a.txt", "b.txt"]), ("--concluir", ["x.txt", "y.txt"])]
)
def test_an_interrupted_batch_is_undone_or_finished(folder, interrupted, option, after, capsys):
    assert run(option) == 0
    assert sorted(os.listdir(folder)) == after
    assert run("--pendente") == 0
    assert "Nenhum lote interrompido." in capsys.readouterr().out
    assert run("--concluir") == 1


def test_only_possible(folder, capsys):
    write(folder, "a.txt", "b.txt")
    run(folder, "--prefixo", "n ", "--aplicar")
    write(folder, "a.txt")
    capsys.readouterr()
    assert run("--desfazer") == 1
    assert 'a.txt: o nome original agora é de "a.txt"' in capsys.readouterr().err
    assert run("--desfazer", "--so-possivel") == 1
    assert "1 arquivo voltou ao nome original; 1 arquivo não." in capsys.readouterr().err
    assert sorted(os.listdir(folder)) == ["a.txt", "b.txt", "n a.txt"]


@pytest.mark.parametrize("separator", [",", ";"])
def test_csv_with_ready_names(folder, tmp_path, separator):
    write(folder, "a.txt", "b.txt", "c.txt")
    file = tmp_path / "nomes.csv"
    lines = [("nome_atual", "nome_novo"), ("a.txt", "b.txt"), ("b.txt", '"ação, 1.txt"')]
    file.write_text("\n".join(separator.join(line) for line in lines), encoding="utf-8-sig")
    assert run(folder, "--csv", file, "--aplicar") == 0
    assert born(folder) == {"b.txt": "a.txt", "ação, 1.txt": "b.txt", "c.txt": "c.txt"}


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("a,b\n", "colunas nome_atual e nome_novo"),
        ("", "colunas nome_atual e nome_novo"),
        ("nome_atual,nome_novo\nz.txt,b.txt", '"z.txt", que não está'),
        ("nome_atual,nome_novo\na.txt,b.txt\na.txt,c.txt", "mais de uma vez"),
        ("nome_atual,nome_novo\na.txt", "falta o nome novo"),
        ('nome_atual,nome_novo\n"a.txt,b.txt', "malformado"),
        ("nome_atual,nome_novo\na.txt,../b.txt", "bloqueados"),
    ],
)
def test_a_wrong_csv_changes_nothing(folder, tmp_path, capsys, text, message):
    write(folder, "a.txt")
    (tmp_path / "nomes.csv").write_text(text, encoding="utf-8")
    assert run(folder, "--csv", tmp_path / "nomes.csv", "--aplicar") == 1
    assert message in capsys.readouterr().err
    assert born(folder) == {"a.txt": "a.txt"}


def test_csv_keeps_the_extension_unless_allowed(folder, tmp_path):
    write(folder, "a.txt")
    (tmp_path / "n.csv").write_text("nome_atual,nome_novo\na.txt,b.md", encoding="utf-8")
    assert run(folder, "--csv", tmp_path / "n.csv", "--aplicar") == 0
    assert os.listdir(folder) == ["b.txt"]
    (tmp_path / "n.csv").write_text("nome_atual,nome_novo\nb.txt,b.md", encoding="utf-8")
    assert run(folder, "--csv", tmp_path / "n.csv", "--permitir-extensao", "--aplicar") == 0
    assert os.listdir(folder) == ["b.md"]


def test_history_file_can_be_chosen_and_cleared(folder, tmp_path, local, capsys):
    write(folder, "secreto.txt")
    chosen = tmp_path / "meu histórico.json"
    assert run(folder, "--sufixo", " x", "--aplicar", "--historico", chosen) == 0
    assert f'--desfazer --historico "{chosen}"' in capsys.readouterr().err
    assert "secreto" in chosen.read_text("utf-8") and not local.exists()
    assert run("--limpar-historico", "--historico", chosen) == 0
    assert "secreto" not in chosen.read_text("utf-8")
    assert run("--desfazer", "--historico", chosen) == 1
    assert os.listdir(folder) == ["secreto x.txt"]


def test_clearing_keeps_an_interrupted_batch(folder, interrupted, capsys):
    assert run("--limpar-historico") == 0
    assert "O lote interrompido foi mantido." in capsys.readouterr().out
    assert run("--desfazer") == 0


def test_the_history_cannot_be_renamed(folder, capsys):
    write(folder, "a.txt")
    history = folder / "h.json"
    history.write_text("{}", encoding="utf-8")
    assert run(folder, "--prefixo", "n ", "--aplicar", "--historico", history) == 1
    assert "O histórico está entre os arquivos" in capsys.readouterr().err
    assert sorted(os.listdir(folder)) == ["a.txt", "h.json"]


def test_an_unreadable_history_changes_nothing(folder, local, capsys):
    write(folder, "a.txt")
    local.parent.mkdir(parents=True)
    local.write_text("{", encoding="utf-8")
    assert run(folder, "--prefixo", "n ", "--aplicar") == 1
    assert "ilegível" in capsys.readouterr().err and os.listdir(folder) == ["a.txt"]


def test_without_localappdata_it_asks_for_the_file(folder, monkeypatch, capsys):
    monkeypatch.delenv("LOCALAPPDATA")
    write(folder, "a.txt")
    assert run(folder, "--prefixo", "n ", "--aplicar") == 1
    assert "--historico" in capsys.readouterr().err and os.listdir(folder) == ["a.txt"]


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["."],
        ["--prefixo", "x"],
        [".", "--desfazer"],
        ["--desfazer", "--concluir"],
        ["--pendente", "--aplicar"],
        [".", "--prefixo", "x", "--so-possivel"],
        [".", "--prefixo", "x", "--csv", "y"],
        [".", "--digitos", "-1"],
    ],
)
def test_wrong_usage_exits_with_2(args, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as error:
        run(*args)
    assert error.value.code == 2 and capsys.readouterr().err


def test_help_warns_about_the_plain_history(capsys):
    with pytest.raises(SystemExit) as error:
        run("--help")
    assert error.value.code == 0
    assert "sem cifra" in " ".join(capsys.readouterr().out.split())


def test_ctrl_c_brings_the_names_back(folder, monkeypatch, capsys):
    write(folder, "a.txt", "b.txt")

    real, given = apply.rename, {}

    def rename(*args, **options):
        given.update(options)
        return real(*args, **options)

    def interrupt(*_):
        _thread.interrupt_main()
        assert given["cancel"].wait(60)  # até o programa principal acordar e pedir a parada

    monkeypatch.setattr(apply, "rename", rename)
    before_step(monkeypatch, 3, interrupt)
    assert run(folder, "--prefixo", "n ", "--aplicar") == 1
    assert "Cancelado. Nenhum nome mudou." in capsys.readouterr().err
    assert born(folder) == {"a.txt": "a.txt", "b.txt": "b.txt"}


def test_runs_as_a_module_without_the_app_or_qt(folder, tmp_path):
    write(folder, "ação.txt")
    package = cli.__name__.rpartition(".")[0]
    code = (
        "import runpy, sys\n"
        f"sys.argv[1:] = [{str(folder)!r}, '--sem-acentos']\n"
        "try:\n"
        f"    runpy.run_module('{package}.cli', run_name='__main__')\n"
        "except SystemExit as error:\n"
        "    assert not error.code\n"
        "assert not [name for name in sys.modules if name.startswith('PySide6')]\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", code],
        env={**os.environ, "PYTHONPATH": os.pathsep.join(path for path in sys.path if path)},
        capture_output=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    assert "ação.txt -> acao.txt" in done.stdout.decode("utf-8")
    assert plan.collect([folder])[0][0].path.name == "ação.txt"


# -- com IA -----------------------------------------------------------------


def ask(ai, *args):
    """Como num script, com --sim. A pergunta antes do envio tem um teste próprio, no fim."""
    return cli.main([*map(str, args), "--sim"], client=ai)


def typing(monkeypatch, text):
    monkeypatch.setattr("sys.stdin", io.StringIO(text))


def test_asking_only_shows_the_suggestions(folder, local, capsys):
    write(folder, "a.txt", "b.txt")
    ai = FakeAI(renamed(lambda name: f"novo {name}"))
    assert ask(ai, folder, "--pedir", "ponha novo antes", "--uso") == 0
    out, err = capsys.readouterr()
    assert "  a.txt -> novo a.txt" in out and "Mudam: 2." in out
    assert "Nada foi renomeado" in err and "Tokens: entrada 10" in err
    assert born(folder) == {"a.txt": "a.txt", "b.txt": "b.txt"} and not local.exists()


@pytest.mark.parametrize("answer", ["", "\n", "s\n", "não\n"])
def test_applying_a_suggestion_needs_a_typed_yes(folder, local, monkeypatch, capsys, answer):
    write(folder, "a.txt")
    typing(monkeypatch, answer)
    ai = FakeAI(renamed(lambda name: f"novo {name}"))
    assert ask(ai, folder, "--pedir", "x", "--aplicar") == 0
    out, err = capsys.readouterr()
    assert "a.txt -> novo a.txt" in out and "Nada foi renomeado." in err
    assert born(folder) == {"a.txt": "a.txt"} and not local.exists()


def test_a_confirmed_suggestion_can_be_undone(folder, monkeypatch):
    write(folder, "a.txt")
    typing(monkeypatch, "Sim\n")
    ai = FakeAI(renamed(lambda name: f"novo {name}"))
    assert ask(ai, folder, "--pedir", "x", "--aplicar") == 0 and len(ai.received) == 1
    assert born(folder) == {"novo a.txt": "a.txt"}
    assert run("--desfazer") == 0 and born(folder) == {"a.txt": "a.txt"}


def test_a_blocked_suggestion_is_not_applied(folder, monkeypatch, capsys):
    write(folder, "a.txt", "b.txt")
    typing(monkeypatch, "sim\n")
    assert ask(FakeAI(renamed(lambda _: "x")), folder, "--pedir", "x", "--aplicar") == 1
    assert "Há nomes bloqueados" in capsys.readouterr().err
    assert born(folder) == {"a.txt": "a.txt", "b.txt": "b.txt"}


def test_the_shown_text_is_what_would_go(folder, capsysbinary):
    write(folder, "ata 529.982.247-25.txt")
    ai = FakeAI(renamed(str))
    assert ask(ai, folder, "--pedir", "traduza", "--ver-envio") == 0
    out, err = capsysbinary.readouterr()
    text = out.decode("utf-8")
    assert ai.received == [] and "ata [[CPF-" in text and "529.982" not in text
    assert folder.name not in text and "Mascarados: CPF 1." in err.decode("utf-8")
    assert ask(ai, folder, "--pedir", "traduza", "--ver-envio", "--sem-mascara") == 0
    assert "529.982.247-25" in capsysbinary.readouterr().out.decode("utf-8")


def test_the_preview_needs_no_key_and_asking_does(folder, monkeypatch, capsys):
    write(folder, "a.txt")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    assert run(folder, "--pedir", "x", "--ver-envio") == 0
    assert run(folder, "--pedir", "x") == 1
    assert "DEEPSEEK_API_KEY" in capsys.readouterr().err


@pytest.mark.parametrize(
    "args",
    [
        ("--pedir", "x", "--prefixo", "y"),
        ("--pedir", "x", "--csv", "y.csv"),
        ("--pedir", "x", "--ver-envio", "--aplicar"),
        ("--prefixo", "y", "--ver-envio"),
        ("--prefixo", "y", "--uso"),
        ("--prefixo", "y", "--sim"),
    ],
)
def test_options_that_do_not_go_together(folder, args):
    write(folder, "a.txt")
    with pytest.raises(SystemExit) as caught:
        run(folder, *args)
    assert caught.value.code == 2


@pytest.mark.parametrize("typed,sent", [("s\nsim\n", True), ("\n", False), (None, False)])
def test_nothing_leaves_without_a_yes(folder, monkeypatch, capsys, typed, sent):
    """``None``: ninguém no terminal, como num script sem --sim."""
    write(folder, "ata 529.982.247-25.txt")
    monkeypatch.setattr(cli_ai, "someone_is_there", lambda: typed is not None)
    typing(monkeypatch, typed or "s\nsim\n")
    ai = FakeAI(renamed(lambda name: f"novo {name}"))
    done = cli.main([str(folder), "--pedir", "x", "--aplicar"], client=ai)
    out, err = capsys.readouterr()
    assert done == (0 if sent else 1) and len(ai.received) == sent == bool(out)
    assert "529.982" not in err.partition("[s/N]")[0] and folder.name not in err
    assert ("[s/N]" in err) == (typed is not None) and ("nada foi enviado" in err) != sent
    assert (list(born(folder)) == ["novo ata 529.982.247-25.txt"]) == sent
