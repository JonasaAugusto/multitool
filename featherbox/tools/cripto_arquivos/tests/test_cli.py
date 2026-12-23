"""Linha de comando: ciclo de arquivo e de pasta, sem a senha em nenhuma saída."""

import io
import sys
import tarfile

import pytest

from .. import age_format, cli, folders, logic

PASSWORD = "maçã fictícia à prova"


@pytest.fixture(autouse=True)
def low_cost(monkeypatch):
    """Grava com custo baixo: estes testes não medem a derivação da senha."""
    header = age_format._password_header
    monkeypatch.setattr(
        age_format, "_password_header", lambda key, password, _: header(key, password, 10)
    )


@pytest.fixture
def run(monkeypatch, capsysbinary):
    """Executa com a senha na entrada padrão; devolve o código e o que saiu no stderr."""

    def execute(*argv, stdin=PASSWORD + "\n", code=0):
        data = stdin if isinstance(stdin, bytes) else stdin.encode()
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(data), "utf-8"))
        argv = [str(item) for item in argv]
        assert cli.main([*argv, "--senha-na-entrada"]) == code
        out, err = capsysbinary.readouterr()
        text = err.decode("utf-8")
        assert out == b"" and PASSWORD not in text and "Traceback" not in text
        return text

    return execute


def typed(monkeypatch, *answers):
    """Respostas às perguntas de senha, na ordem."""
    pending = list(answers)
    monkeypatch.setattr(cli.getpass, "getpass", lambda _: pending.pop(0))
    return pending


def test_file_round_trip(tmp_path, run):
    source = tmp_path / "relatório.txt"
    source.write_text("conteúdo", "utf-8")
    text = run("criptografar", source)
    assert "ninguém recupera" in text and "continua legível no disco" in text
    sealed = tmp_path / "relatório.txt.age"
    assert b"conte" not in sealed.read_bytes()
    text = run("descriptografar", sealed, "--saida", tmp_path / "volta.txt")
    assert (tmp_path / "volta.txt").read_text("utf-8") == "conteúdo" and "volta.txt" in text
    assert len(list(tmp_path.iterdir())) == 3


def test_folder_round_trip(tmp_path, run):
    source = tmp_path / "Fotos"
    (source / "sub").mkdir(parents=True)
    (source / "sub" / "a.txt").write_text("oi")
    run("criptografar", source)
    run("descriptografar", tmp_path / "Fotos.tar.age", "--saida", tmp_path / "Volta")
    assert (tmp_path / "Volta" / "sub" / "a.txt").read_text() == "oi"
    assert "já existe" in run("descriptografar", tmp_path / "Fotos.tar.age", code=1)
    run("descriptografar", tmp_path / "Fotos.tar.age", "--sem-extrair")
    assert tarfile.is_tarfile(tmp_path / "Fotos.tar")
    (tmp_path / "Fotos.tar.age").rename(tmp_path / "x.age")
    run("descriptografar", tmp_path / "x.age", "--pasta")
    assert (tmp_path / "x" / "sub" / "a.txt").is_file()


def test_items_left_out_are_listed(tmp_path, run, monkeypatch):
    (tmp_path / "p").mkdir()
    monkeypatch.setattr(folders, "save_encrypted", lambda *_, **__: [f"link{i}" for i in range(25)])
    text = run("criptografar", tmp_path / "p")
    assert "25 link(s)" in text and "link19" in text and "link20" not in text and "mais 5" in text


def test_wrong_password(tmp_path, run):
    (tmp_path / "a.txt").write_text("oi")
    run("criptografar", tmp_path / "a.txt")
    command = ("descriptografar", tmp_path / "a.txt.age", "--saida", tmp_path / "b")
    assert "Senha errada" in run(*command, stdin="outra senha\n", code=1)
    assert "Digite a senha" in run(*command, stdin="\n", code=1)
    assert not (tmp_path / "b").exists()


def test_existing_file_needs_the_option(tmp_path, run):
    (tmp_path / "a.txt").write_text("oi")
    (tmp_path / "a.txt.age").write_text("antigo")
    assert "--substituir" in run("criptografar", tmp_path / "a.txt", code=1)
    assert (tmp_path / "a.txt.age").read_text() == "antigo"
    run("criptografar", tmp_path / "a.txt", "--substituir")
    assert "--substituir" in run("descriptografar", tmp_path / "a.txt.age", code=1)
    text = run(
        "criptografar", tmp_path / "a.txt", "--saida", tmp_path / "a.txt", "--substituir", code=1
    )
    assert "próprio original" in text and (tmp_path / "a.txt").read_text() == "oi"


def test_replacing_a_folder_is_wrong_usage(tmp_path, run):
    with pytest.raises(SystemExit) as caught:
        run("descriptografar", tmp_path / "x.tar.age", "--substituir")
    assert caught.value.code == 2


@pytest.mark.parametrize(
    ("stdin", "text"),
    [("curta\n", "pelo menos 12"), ("", "pelo menos 12"), (b"ma\xe7\xe3 ficticia\n", "UTF-8")],
)
def test_bad_new_password(tmp_path, run, stdin, text):
    (tmp_path / "a.txt").write_text("oi")
    assert text in run("criptografar", tmp_path / "a.txt", stdin=stdin, code=1)
    assert len(list(tmp_path.iterdir())) == 1


def test_password_with_byte_order_mark_and_crlf(tmp_path, run):
    (tmp_path / "a.txt").write_text("oi")
    run("criptografar", tmp_path / "a.txt", stdin=b"\xef\xbb\xbf" + f"{PASSWORD}\r\n".encode())
    run("descriptografar", tmp_path / "a.txt.age", "--saida", tmp_path / "b")


def test_missing_source(tmp_path, run):
    assert "Não encontrado" in run("criptografar", tmp_path / "a.txt", code=1)


def test_typed_password_is_repeated(tmp_path, monkeypatch, capsys):
    source = tmp_path / "a.txt"
    source.write_text("oi")
    pending = typed(monkeypatch, PASSWORD, "outra senha fictícia", PASSWORD, PASSWORD, PASSWORD)
    assert cli.main(["criptografar", str(source)]) == 1
    assert "diferentes" in capsys.readouterr().err
    assert cli.main(["criptografar", str(source)]) == 0
    sealed, target = str(tmp_path / "a.txt.age"), str(tmp_path / "b.txt")
    assert cli.main(["descriptografar", sealed, "--saida", target]) == 0
    out, err = capsys.readouterr()
    assert not pending and out == "" and PASSWORD not in err


def test_terminal_that_would_show_the_password_is_refused(tmp_path, monkeypatch, capsys):
    def shows(_):
        cli.warnings.warn("eco", cli.getpass.GetPassWarning, stacklevel=2)
        return PASSWORD

    (tmp_path / "a.txt").write_text("oi")
    monkeypatch.setattr(cli.getpass, "getpass", shows)
    assert cli.main(["criptografar", str(tmp_path / "a.txt")]) == 1
    assert "--senha-na-entrada" in capsys.readouterr().err


def test_password_is_not_an_argument(capsys):
    for option in ("--senha", "--password"):
        with pytest.raises(SystemExit) as caught:
            cli.main(["criptografar", "a.txt", option, PASSWORD])
        assert caught.value.code == 2
    capsys.readouterr()


@pytest.mark.parametrize(("answer", "code"), [("s\n", 0), ("n\n", 1), ("", 1)])
def test_high_cost_asks_first(tmp_path, monkeypatch, capsys, answer, code):
    accepted = []

    def costly(source, destination, password, *, allow_high_cost, **_):
        accepted.append(allow_high_cost)
        if not allow_high_cost:
            raise age_format.HighCost(21)

    monkeypatch.setattr(logic, "save_decrypted", costly)
    monkeypatch.setattr(sys, "stdin", io.StringIO(answer))
    typed(monkeypatch, PASSWORD)
    assert cli.main(["descriptografar", str(tmp_path / "a.age")]) == code
    assert "2 GiB" in capsys.readouterr().err
    assert accepted == ([False, True] if code == 0 else [False])


def test_high_cost_without_a_terminal_needs_the_option(tmp_path, run, monkeypatch):
    def costly(*_, allow_high_cost, **__):
        if not allow_high_cost:
            raise age_format.HighCost(22)

    monkeypatch.setattr(logic, "save_decrypted", costly)
    assert "--aceitar-memoria-alta" in run("descriptografar", tmp_path / "a.age", code=1)
    run("descriptografar", tmp_path / "a.age", "--aceitar-memoria-alta")


def test_leftovers_are_reported_and_kept(tmp_path, run):
    (tmp_path / "a.txt").write_text("oi")
    run("criptografar", tmp_path / "a.txt")
    (tmp_path / ".parcial-00ff").mkdir()
    text = run("descriptografar", tmp_path / "a.txt.age", "--saida", tmp_path / "b")
    assert ".parcial-00ff" in text and (tmp_path / ".parcial-00ff").is_dir()
