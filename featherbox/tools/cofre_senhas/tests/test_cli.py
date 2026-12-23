import functools
import getpass
import hashlib
import io
import subprocess
import sys
import warnings
from pathlib import Path

import pytest

from featherbox_kit.data import JsonData

from .. import cli, logic
from ..logic import Entry, KdfParams, Vault, VaultError

MASTER = "senha-mestra fictícia"
SECRET = "segredo-de-teste-1"
NOTE = "anotação-de-teste"
PACKAGE = cli.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    """O piso do Argon2id: estes testes não medem a derivação."""
    minimum = KdfParams(memory_kib=65_536, iterations=3, lanes=4)
    monkeypatch.setattr(logic, "Vault", functools.partial(Vault, params=minimum))


@pytest.fixture
def path(tmp_path):
    return tmp_path / "cofre.json"


@pytest.fixture
def saved(path):
    vault = logic.Vault(JsonData(path))
    vault.create(MASTER)
    vault.add(Entry("", "Banco", "joana.teste", SECRET, "https://banco.exemplo", NOTE))
    vault.add(Entry("", "E-mail\x1b[2J", "joana@exemplo", "segredo-de-teste-2"))
    return path


@pytest.fixture
def run(monkeypatch, capsys):
    """run(argumentos, senhas digitadas, texto digitado) -> (código, saída, erros)."""

    def execute(arguments, secrets=(), typed=""):
        pending = list(secrets)
        monkeypatch.setattr(cli, "_is_terminal", lambda _stream: True)
        monkeypatch.setattr(getpass, "getpass", lambda _question: pending.pop(0))
        monkeypatch.setattr(sys, "stdin", io.StringIO(typed))
        code = cli.main([str(argument) for argument in arguments])
        assert not pending, "sobraram senhas sem pedir"
        out, err = capsys.readouterr()
        for secret in secrets:
            assert secret not in err and (secret not in out or "--revelar" in arguments)
        return code, out, err

    return execute


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _entries(path, master=MASTER):
    vault = logic.Vault(JsonData(path))
    vault.unlock(master)
    return {entry.title: entry for entry in vault.entries()}


# -- criar, listar e mostrar --------------------------------------------------------
def test_create(run, path):
    code, out, err = run(["criar", "--dados", path], [MASTER, MASTER], "Entendi\n")
    assert code == 0 and out == "" and "não há como recuperar" in err
    assert _entries(path) == {}


@pytest.mark.parametrize("typed", ["", "sim\n", "\n"])
def test_create_needs_the_warning_to_be_accepted(run, path, typed):
    assert run(["criar", "--dados", path], [], typed)[0] == 1
    assert not path.exists()


@pytest.mark.parametrize("secrets", [("curta", "curta"), (MASTER, MASTER + "x")])
def test_create_refuses_a_bad_master_password(run, path, secrets):
    assert run(["criar", "--dados", path], secrets, "entendi\n")[0] == 1
    assert not path.exists()


def test_create_never_replaces_a_vault(run, saved):
    before = _digest(saved)
    code, _, err = run(["criar", "--dados", saved], [], "entendi\n")
    assert code == 1 and "Já existe" in err and _digest(saved) == before


def test_list_and_search(run, saved):
    code, out, err = run(["listar", "--dados", saved], [MASTER])
    assert code == 0 and err == "" and len(out.splitlines()) == 2
    assert "Banco  (joana.teste)" in out and "E-mail?[2J" in out and "\x1b" not in out
    assert "segredo" not in out and NOTE not in out

    assert len(run(["buscar", "BANCO", "joana", "--dados", saved], [MASTER])[1].splitlines()) == 1
    code, out, err = run(["buscar", "segredo", "--dados", saved], [MASTER])
    assert code == 0 and out == "" and "Nada encontrado" in err


def test_show_hides_the_password_unless_asked(run, saved):
    code, out, err = run(["mostrar", "banco", "--dados", saved], [MASTER])
    assert code == 0 and "joana.teste" in out and "https://banco.exemplo" in out
    assert SECRET not in out + err and NOTE not in out + err and out.count("--revelar") == 2

    code, out, err = run(["mostrar", "Banco", "--dados", saved, "--revelar"], [MASTER])
    assert code == 0 and f"Senha: {SECRET}\n" in out and NOTE in out and err == ""


def test_item_by_id_or_unambiguous_title(run, saved):
    first = _entries(saved)["Banco"]
    vault = logic.Vault(JsonData(saved))
    vault.unlock(MASTER)
    second = vault.add(Entry("", "banco"))
    code, _, err = run(["mostrar", "Banco", "--dados", saved], [MASTER])
    assert code == 1 and first.id in err and second.id in err
    assert first.url in run(["mostrar", first.id, "--dados", saved], [MASTER])[1]
    code, _, err = run(["mostrar", "nada", "--dados", saved], [MASTER])
    assert code == 1 and "Nenhum item" in err


def test_wrong_password_changes_nothing(run, saved):
    before = _digest(saved)
    code, out, err = run(["listar", "--dados", saved], ["errada-de-teste"])
    assert code == 1 and out == "" and "Senha-mestra incorreta" in err
    assert _digest(saved) == before


def test_damaged_item_is_announced(run, saved):
    JsonData(saved).put("registros", "f" * 32, "lixo")
    code, out, err = run(["listar", "--dados", saved], [MASTER])
    assert code == 0 and len(out.splitlines()) == 2 and "1 item(ns) danificado(s)" in err


def test_missing_file_is_not_created(run, path):
    code, _, err = run(["listar", "--dados", path])
    assert code == 1 and "não existe" in err and not path.exists()


@pytest.mark.parametrize("arguments", [[], ["listar"], ["mostrar", "--dados", "x.json"]])
def test_wrong_usage(arguments):
    with pytest.raises(SystemExit) as caught:
        cli.main(arguments)
    assert caught.value.code == 2


# -- adicionar, editar e excluir ----------------------------------------------------
def test_add(run, saved):
    code, out, err = run(
        ["adicionar", "--titulo", "Loja", "--usuario", "ana", "--anotacoes", "--dados", saved],
        [MASTER, "curta-1", "curta-1", "código 123"],
    )
    loja = _entries(saved)["Loja"]
    assert code == 0 and out == f"{loja.id}\n" and "guardado" in err
    assert (loja.username, loja.password, loja.notes) == ("ana", "curta-1", "código 123")


def test_add_with_a_generated_password(run, saved):
    code, out, err = run(["adicionar", "--titulo", "Loja", "--gerar", "--dados", saved], [MASTER])
    password = _entries(saved)["Loja"].password
    assert code == 0 and len(password) == 20 and password not in out + err


def test_add_with_a_mistyped_password(run, saved):
    before = _digest(saved)
    arguments = ["adicionar", "--titulo", "Loja", "--dados", saved]
    code, _, err = run(arguments, [MASTER, "digitada-1", "digitada-2"])
    assert code == 1 and "diferentes" in err and _digest(saved) == before


def test_edit_changes_only_what_was_asked(run, saved):
    before = _entries(saved)["Banco"]
    arguments = ["editar", "banco", "--endereco", "", "--dados", saved]
    assert run(arguments, [MASTER])[0] == 0
    after = _entries(saved)["Banco"]
    assert after.url == "" and after.updated_at > before.updated_at
    assert (after.id, after.username, after.password, after.notes) == (
        before.id,
        before.username,
        SECRET,
        NOTE,
    )
    arguments = ["editar", before.id, "--titulo", "Banco 2", "--senha", "--dados", saved]
    assert run(arguments, [MASTER, "nova-de-teste", "nova-de-teste"])[0] == 0
    assert _entries(saved)["Banco 2"].password == "nova-de-teste"


def test_edit_without_changes_is_wrong_usage(saved):
    with pytest.raises(SystemExit) as caught:
        cli.main(["editar", "Banco", "--dados", str(saved)])
    assert caught.value.code == 2


def test_delete_asks_first(run, saved):
    before = _digest(saved)
    arguments = ["excluir", "Banco", "--dados", saved]
    assert run(arguments, [MASTER], "não\n")[0] == 1 and _digest(saved) == before
    assert run(arguments, [MASTER], "excluir\n")[0] == 0
    assert "Banco" not in _entries(saved)


@pytest.mark.parametrize(
    "arguments",
    [
        ["adicionar", "--titulo", "Loja", "--gerar"],
        ["editar", "Banco", "--gerar"],
        ["excluir", "Banco"],
        ["mostrar", "Banco", "--revelar"],
    ],
)
def test_wrong_password_stops_every_command(run, saved, arguments):
    before = _digest(saved)
    code, out, _ = run([*arguments, "--dados", saved], ["errada-de-teste"], "excluir\n")
    assert code == 1 and out == "" and _digest(saved) == before


# -- trocar a senha-mestra ----------------------------------------------------------
def test_change_password(run, saved):
    entries, new = _entries(saved), "outra senha fictícia"
    code, out, err = run(["trocar-senha", "--dados", saved], [MASTER, new, new])
    assert code == 0 and out == "" and "cópias antigas" in err
    assert _entries(saved, new) == entries
    with pytest.raises(VaultError):
        _entries(saved)


@pytest.mark.parametrize(
    "secrets",
    [["errada-de-teste"], [MASTER, "curta", "curta"], [MASTER, "outra senha 1", "outra senha 2"]],
)
def test_refused_change_keeps_the_file(run, saved, secrets):
    before = _digest(saved)
    assert run(["trocar-senha", "--dados", saved], secrets)[0] == 1
    assert _digest(saved) == before


# -- gerar --------------------------------------------------------------------------
def test_generate(run):
    code, out, err = run(["gerar"])
    assert code == 0 and len(out.strip()) == 20 and err == ""
    assert run(["gerar"])[1] != out

    options = ["--sem-simbolos", "--sem-minusculas", "--sem-maiusculas", "--sem-ambiguos"]
    out = run(["gerar", "--tamanho", 40, *options])[1].strip()
    assert len(out) == 40 and set(out) <= set("23456789")


@pytest.mark.parametrize("size", [7, 129])
def test_generate_with_a_bad_size(run, size):
    code, out, err = run(["gerar", "--tamanho", size])
    assert code == 1 and out == "" and "entre 8 e 128" in err


# -- senhas sem eco -----------------------------------------------------------------
def test_password_that_would_be_echoed_is_refused(monkeypatch):
    """Sem como desligar o eco, o getpass avisa e lê mostrando; o cofre recusa."""

    def echoing(_question):
        warnings.warn("eco ligado", getpass.GetPassWarning, stacklevel=2)
        return MASTER

    monkeypatch.setattr(cli, "_is_terminal", lambda _stream: True)
    monkeypatch.setattr(getpass, "getpass", echoing)
    with pytest.raises(VaultError, match="terminal"):
        cli._secret("Senha: ")


def _process(arguments, **options):
    return subprocess.run(
        [sys.executable, "-m", f"{PACKAGE}.cli", *map(str, arguments)],
        cwd=ROOT,
        capture_output=True,
        encoding="utf-8",
        timeout=60,
        **options,
    )


@pytest.mark.parametrize("stdin", ["texto", "nulo"])
def test_password_is_never_read_from_a_redirected_input(saved, stdin):
    options = {"input": MASTER + "\n"} if stdin == "texto" else {"stdin": subprocess.DEVNULL}
    done = _process(["listar", "--dados", saved], **options)
    assert done.returncode == 1 and done.stdout == "" and "terminal" in done.stderr
    assert MASTER not in done.stderr


def test_help_explains_the_storage():
    done = _process(["--help"], stdin=subprocess.DEVNULL)
    assert done.returncode == 0 and "já chega cifrado" in " ".join(done.stdout.split())
