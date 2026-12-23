import asyncio
import logging
import threading

import pytest
from PySide6.QtGui import QGuiApplication

from featherbox.ui import dialogs
from featherbox_kit.qt.host import StandaloneContext

from .. import age_format, folders, logic, ui

PASSWORD = "maçã fictícia à prova"


@pytest.fixture(autouse=True)
def low_cost(monkeypatch):
    """Grava com custo baixo: estes testes não medem a derivação da senha."""
    header = age_format._password_header
    monkeypatch.setattr(
        age_format, "_password_header", lambda key, password, _: header(key, password, 10)
    )


@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    loop.run_until_complete(loop.shutdown_default_executor())
    asyncio.set_event_loop(None)
    loop.close()


@pytest.fixture
def context():
    context = StandaloneContext("cripto_arquivos")
    yield context
    context.close()


@pytest.fixture
def page(qtbot, loop, context):
    page = ui.CryptoFilesPage(context)
    qtbot.addWidget(page)
    yield page
    page.shutdown()


@pytest.fixture
def source(tmp_path):
    folder = tmp_path / "origem"
    folder.mkdir()
    path = folder / "relatório.txt"
    path.write_bytes(b"segredo do relat\xc3\xb3rio" * 10_000)
    before = path.read_bytes()
    yield path
    assert path.read_bytes() == before and [p.name for p in folder.iterdir()] == [path.name]


@pytest.fixture
def out(tmp_path):
    folder = tmp_path / "saída"
    folder.mkdir()
    return folder


def finish(loop, page):
    while page.job is not None:
        loop.run_until_complete(asyncio.wait([page.task]))
        loop.run_until_complete(asyncio.sleep(0))


def choose(monkeypatch, target):
    """O que o usuário escolhe nos diálogos; devolve os nomes sugeridos."""
    asked = []
    monkeypatch.setattr(
        dialogs, "ask_save_path", lambda _, name, *a: asked.append(name) or str(target)
    )
    monkeypatch.setattr(dialogs, "ask_directory", lambda *a: str(target))
    return asked


def fill(page, password=PASSWORD, confirmation=PASSWORD, understood=True):
    page.password.setText(password)
    page.confirmation.setText(confirmation)
    page.understood.setChecked(understood)


def encrypt(loop, page, monkeypatch, source, target):
    page.set_source(source)
    fill(page)
    choose(monkeypatch, target)
    page.start()
    finish(loop, page)


def cycle(loop, page, monkeypatch, source, out):
    page.set_source(source)
    fill(page)
    asked = choose(monkeypatch, out / "r.age")
    page.start()
    assert not page.run_button.isEnabled() and page.cancel_button.isEnabled()
    finish(loop, page)
    assert asked == [str(source.parent / "relatório.txt.age")]
    assert "Salvo e conferido" in page.status.text() and page.run_button.isEnabled()
    assert not page.password.text() and not page.confirmation.text()
    assert not page.understood.isChecked()

    page.set_source(out / "r.age")
    assert page.decrypting.isChecked() and page.confirmation.isHidden()
    page.password.setText(PASSWORD)
    choose(monkeypatch, out / "volta.txt")
    page.start()
    finish(loop, page)
    assert (out / "volta.txt").read_bytes() == source.read_bytes()
    assert sorted(p.name for p in out.iterdir()) == ["r.age", "volta.txt"]
    assert not page.password.text()


def test_cycle_outside_the_app(loop, page, context, monkeypatch, source, out):
    cycle(loop, page, monkeypatch, source, out)
    assert not list(context.files.folder.iterdir())


def test_nothing_is_encrypted_without_the_conditions(page, monkeypatch, source):
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a: pytest.fail("abriu o diálogo"))
    page.start()
    assert "Escolha um arquivo" in page.status.text()
    page.set_source(source)
    for fields, text in (
        ({"password": "curta"}, "12 caracteres"),
        ({"confirmation": "outra senha fictícia"}, "diferentes"),
        ({"understood": False}, "Marque que entendeu"),
    ):
        fill(page, **fields)
        page.start()
        assert text in page.status.text() and page.job is None
    page.decrypting.setChecked(True)
    page.password.setText("")
    page.start()
    assert "Digite a senha" in page.status.text()


def test_warnings_are_visible_before_encrypting(page):
    assert "não tem recuperação" in page.warning.text() and not page.warning.isHidden()
    assert "continua legível no disco" in page.note.text()


def test_giving_up_in_the_dialog_does_nothing(page, monkeypatch, source):
    page.set_source(source)
    fill(page)
    choose(monkeypatch, "")
    page.start()
    assert page.job is None and page.password.text() == PASSWORD


def test_folder_cycle(loop, page, monkeypatch, tmp_path, out):
    folder = tmp_path / "Fotos"
    (folder / "sub").mkdir(parents=True)
    (folder / "sub" / "a.txt").write_text("oi")
    choose(monkeypatch, folder)
    page.choose_folder()
    assert "Pasta: " in page.source_label.text() and page.encrypting.isChecked()
    encrypt(loop, page, monkeypatch, folder, out / "Fotos.tar.age")

    for expected in ("Fotos", "Fotos-2"):  # a segunda não toca na primeira
        page.set_source(out / "Fotos.tar.age")
        assert not page.extract.isHidden()
        page.password.setText(PASSWORD)
        choose(monkeypatch, out)
        page.start()
        finish(loop, page)
        assert (out / expected / "sub" / "a.txt").read_text() == "oi"
    page.extract.setChecked(False)
    page.password.setText(PASSWORD)
    choose(monkeypatch, out / "Fotos.tar")
    page.start()
    finish(loop, page)
    assert (out / "Fotos.tar").is_file()


def test_items_left_out_are_shown(loop, page, monkeypatch, tmp_path, out):
    (tmp_path / "p").mkdir()
    monkeypatch.setattr(folders, "save_encrypted", lambda *_, **__: [f"l{i}" for i in range(12)])
    encrypt(loop, page, monkeypatch, tmp_path / "p", out / "p.tar.age")
    assert "12 link(s)" in page.status.text() and "mais 2" in page.status.text()
    assert page.status.property("level") == "warn"


def test_wrong_password_keeps_the_field_and_leaves_nothing(loop, page, monkeypatch, source, out):
    encrypt(loop, page, monkeypatch, source, out / "r.age")
    page.set_source(out / "r.age")
    page.password.setText("outra senha fictícia")
    choose(monkeypatch, out / "volta.txt")
    page.start()
    finish(loop, page)
    assert "Senha errada" in page.status.text() and page.password.text()
    assert [p.name for p in out.iterdir()] == ["r.age"]


def test_file_that_appears_after_the_dialog_is_kept(loop, page, monkeypatch, source, out):
    page.set_source(source)
    fill(page)
    choose(monkeypatch, out / "r.age")
    page.start()  # a thread já pode ter começado: o destino é conferido de novo no fim
    (out / "r.age").write_bytes(b"de outro programa")
    finish(loop, page)
    assert "já existe" in page.status.text()
    assert (out / "r.age").read_bytes() == b"de outro programa" and len(list(out.iterdir())) == 1


def test_confirmed_replacement(loop, page, monkeypatch, source, out):
    (out / "r.age").write_bytes(b"antigo")
    encrypt(loop, page, monkeypatch, source, out / "r.age")
    assert (out / "r.age").read_bytes().startswith(b"age-encryption")


def test_leftovers_are_reported(loop, page, monkeypatch, source, out):
    encrypt(loop, page, monkeypatch, source, out / "r.age")
    (out / ".parcial-00ff").mkdir()
    page.set_source(out / "r.age")
    page.password.setText(PASSWORD)
    choose(monkeypatch, out / "volta.txt")
    page.start()
    finish(loop, page)
    assert "1 sobra(s)" in page.status.text() and (out / ".parcial-00ff").is_dir()


@pytest.mark.parametrize("accept", [True, False])
def test_high_cost_asks_first(loop, page, monkeypatch, out, accept):
    calls, questions = [], []

    def costly(*_, allow_high_cost, **__):
        calls.append(allow_high_cost)
        if not allow_high_cost:
            raise age_format.HighCost(21)

    monkeypatch.setattr(logic, "save_decrypted", costly)
    monkeypatch.setattr(dialogs, "confirm", lambda *a: questions.append(a[2]) or accept)
    (out / "r.age").write_bytes(b"x")
    page.set_source(out / "r.age")
    page.password.setText(PASSWORD)
    choose(monkeypatch, out / "volta.txt")
    page.start()
    finish(loop, page)
    assert calls == ([False, True] if accept else [False])
    assert len(questions) == 1 and "2 GiB" in questions[0]


def test_unexpected_error_is_logged_without_details(loop, page, monkeypatch, source, out, caplog):
    def broken(*_, **__):
        raise RuntimeError(PASSWORD)

    monkeypatch.setattr(logic, "encrypt_file", broken)
    with caplog.at_level(logging.DEBUG):
        encrypt(loop, page, monkeypatch, source, out / "r.age")
    assert "Erro inesperado" in page.status.text() and not list(out.iterdir())
    assert "RuntimeError" in caplog.text and PASSWORD not in caplog.text


class Paused:
    """Segura a operação no meio, com o parcial já no disco."""

    def __init__(self, monkeypatch, name):
        self.reached, self.release = threading.Event(), threading.Event()
        original = getattr(logic, name)

        def wait(*args):
            self.reached.set()
            assert self.release.wait(20)
            return original(*args)

        monkeypatch.setattr(logic, name, wait)


@pytest.mark.parametrize("how", ["cancelar", "fechar"])
def test_stopping_in_the_middle_leaves_nothing(loop, page, monkeypatch, source, out, how):
    paused = Paused(monkeypatch, "flush_to_disk")
    page.set_source(source)
    fill(page)
    choose(monkeypatch, out / "r.age")
    page.start()

    async def until_paused():
        assert await asyncio.to_thread(paused.reached.wait, 20)

    loop.run_until_complete(until_paused())
    assert len(logic.leftovers(out)) == 1
    if how == "cancelar":
        page.cancel_button.click()
        assert "Cancelando" in page.status.text()
    else:
        page.shutdown()
        assert not page.password.text() and not page.confirmation.text()
        page.task.cancel()  # como faz quem hospeda a tela
    paused.release.set()
    if how == "cancelar":
        finish(loop, page)
        assert "Cancelado" in page.status.text()
    loop.run_until_complete(loop.shutdown_default_executor())  # como ao encerrar o Python
    assert not list(out.iterdir())


def test_generated_password_is_copied_and_removed(page):
    if QGuiApplication.platformName() != "offscreen":
        pytest.skip("usaria a área de transferência real")
    page.generate_button.click()
    password = page.password.text()
    assert len(password) == 20 and page.confirmation.text() == password
    assert page.clipboard._clipboard.text() == password  # offscreen: só na memória do teste
    assert "20 segundos" in page.password_status.text()
    assert password not in page.password_status.text()
    page.shutdown()
    assert page.clipboard._clipboard.text() == "" and not page.password.text()


def test_drop_area_accepts_a_folder(page, tmp_path):
    drop = page.findChild(ui._DropArea)
    assert drop.accepted([tmp_path / "nada", tmp_path, tmp_path]) == [tmp_path]


def test_cycle_in_the_app_leaves_nothing_there(qtbot, loop, tool_context, monkeypatch, source, out):
    ctx = tool_context("cripto_arquivos")
    page = ctx.app.registry.page_class("cripto_arquivos")(ctx)
    qtbot.addWidget(page)
    cycle(loop, page, monkeypatch, source, out)
    page.shutdown()
    assert ctx.app.trash.count_pending() == 0
    for folder in (ctx.app.trash.staging_dir, ctx.app.trash.temp_root):
        assert not list(folder.rglob("*"))
