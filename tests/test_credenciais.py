"""Chaves e tokens: cifra por linha, arquivo danificado, migração do DuckDB e quedas no meio."""

from __future__ import annotations

import base64
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from loguru import logger

from conftest import FakeProtector, make_env
from featherbox.core import context, credentials
from featherbox.core.context import create_services
from featherbox.core.credentials import SERVICES, CredentialError, CredentialStore
from featherbox.core.crypto import Cipher, KeyUnavailableError
from featherbox.core.log import redact, setup_logging
from featherbox.services import gdrive
from featherbox.services.backup import BackupManager

# Inventados e montados por partes, para o verificador de segredos não os confundir com reais.
AI_KEY = "-".join(("sk", "inventada", "0123456789"))
TOKEN = json.dumps({"refresh_token": "1/" + "/inventado-9876543210", "token": None})
DERIVED = base64.urlsafe_b64encode(b"chave-derivada-inventada-32bytes").decode()
OLD = {"deepseek_api_key": AI_KEY, "google_token": TOKEN, "backup_key": DERIVED}
KEY = base64.urlsafe_b64encode(bytes(range(32)))
OTHER_KEY = base64.urlsafe_b64encode(bytes(range(1, 33)))


@pytest.fixture
def new_store(tmp_path):
    opened = []

    def factory(key: bytes = KEY, name: str = "chaves.sqlite3") -> CredentialStore:
        opened.append(CredentialStore(tmp_path / name, Cipher(key)))
        return opened[-1]

    yield factory
    for store in opened:
        store.close()


@pytest.fixture
def store(new_store):
    return new_store()


@pytest.fixture
def messages():
    """Tudo o que vai para o registro do app, com o traceback e as variáveis dele."""
    lines = []
    sink = logger.add(lines.append, level=0, backtrace=True, diagnose=True)
    yield lines
    logger.remove(sink)
    setup_logging(None)


def edit(path: Path, *statements: tuple) -> None:
    """Mexe no arquivo por fora do app."""
    conn = sqlite3.connect(path)
    with conn:
        for statement in statements:
            conn.execute(*statement)
    conn.close()


def forms(text: str) -> list[bytes]:
    data = text.encode("utf-8")
    return [
        data,
        text.encode("utf-16-le"),
        json.dumps(text)[1:-1].encode(),
        base64.b64encode(data)[:-4],
        data.hex().encode(),
    ]


def assert_absent(folder: Path, *texts: str) -> None:
    files = [file for file in folder.rglob("*") if file.is_file()]
    assert files
    for file in files:
        content = file.read_bytes()
        for text in texts:
            assert not any(form in content for form in forms(text)), file.name


def old_profile(make_services, name: str = "dados", values: dict | None = None, **env) -> Path:
    """Pasta de dados como a v0.1 a deixava: segredos no DuckDB e nenhum chaves.sqlite3."""
    services = make_services(name, **env)
    write_old(services, OLD if values is None else values)
    services.tool_context("snippets").data.add("snippets", {"title": "Guardado"})
    root = services.paths.root
    services.shutdown()
    assert not (root / "chaves.sqlite3").exists()
    return root


def write_old(services, values: dict) -> None:
    for name, value in values.items():
        services.db.execute(
            "INSERT INTO config (key, value) VALUES (?, ?)",
            [f"secret.{name}", services.cipher.encrypt(value)],
        )


def leftovers(services) -> list[str]:
    rows = services.db.execute("SELECT key FROM config WHERE starts_with(key, 'secret.')")
    return sorted(key for (key,) in rows)


# -- armazém ------------------------------------------------------------------
@pytest.mark.parametrize(
    "value", ["chave", "ação ü 漢字 🔑", "x" * 16_384, TOKEN, 'aspas " e \\ \n\0', "\ud800"]
)
def test_write_read_replace_and_delete(store, new_store, value):
    assert store.get("openai_api_key") is None and store.items() == []
    store.put("openai_api_key", "anterior")
    store.put("openai_api_key", value)
    assert store.get("openai_api_key") == new_store().get("openai_api_key") == value
    assert [item.id for item in store.items()] == ["openai_api_key"]
    store.put("openai_api_key", "")
    assert store.get("openai_api_key") is None and store.items() == []


def test_nothing_is_created_before_there_is_something_to_keep(store):
    assert store.available and store.items() == [] and store.opens() is None
    store.delete("openai_api_key")
    assert not store.path.exists()


def test_other_credentials_have_a_name_and_never_show_the_value(store):
    id = store.add_other("  Serviço do João  ", AI_KEY)
    assert id.startswith("outra:") and store.get(id) == AI_KEY
    store.put(id, AI_KEY + "-nova")  # trocar só o valor mantém o nome
    (item,) = store.items()
    assert (item.id, item.service, item.label, item.readable) == (
        id,
        "outra",
        "Serviço do João",
        True,
    )
    store.put(id, AI_KEY, "Outro nome")
    assert store.items()[0].label == "Outro nome"
    assert AI_KEY not in repr(store) + repr(vars(store)) + repr(item)
    for label, value in ((" ", "x"), ("nome", "")):
        with pytest.raises(CredentialError):
            store.add_other(label, value)
    assert len(store.items()) == 1


def test_value_and_name_are_never_in_the_files_even_while_writing(store, tmp_path, monkeypatch):
    label, seen = "Nome livre inventado", []

    class Watched(sqlite3.Connection):
        def execute(self, sql, *args):
            if sql == "COMMIT":
                seen.append({file.suffix for file in tmp_path.iterdir()})
                assert_absent(tmp_path, AI_KEY, TOKEN, label)
            return super().execute(sql, *args)

    connect = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: connect(*a, factory=Watched, **k))
    id = store.add_other(label, AI_KEY)
    store.put(id, TOKEN)
    store.put("google_token", TOKEN)
    assert_absent(tmp_path, AI_KEY, TOKEN, label)
    store.delete(id)
    store.close()
    assert_absent(tmp_path, AI_KEY, TOKEN, label)
    assert len(seen) == 3 and ".sqlite3-journal" in seen[-1]
    assert [file.name for file in tmp_path.iterdir()] == ["chaves.sqlite3"]


def test_deleted_row_leaves_no_trace_in_the_file(store):
    store.put("openai_api_key", AI_KEY)
    store.put("google_token", TOKEN)
    conn = sqlite3.connect(store.path)
    sealed = conn.execute("SELECT value FROM credentials WHERE id = 'google_token'").fetchone()[0]
    conn.close()
    assert sealed in store.path.read_bytes()
    store.delete("google_token")
    assert sealed[:40] not in store.path.read_bytes()


SWAP = "UPDATE credentials SET value = (SELECT value FROM credentials WHERE id = ?) WHERE id = ?"


@pytest.mark.parametrize(
    "damage",
    [
        (SWAP, ("google_token", "deepseek_api_key")),
        ("UPDATE credentials SET service = 'outra' WHERE id = 'deepseek_api_key'",),
        (
            "UPDATE credentials SET value = substr(value, 1, 20) || x'00' || substr(value, 22) "
            "WHERE id = 'deepseek_api_key'",
        ),
        ("UPDATE credentials SET value = x'01' WHERE id = 'deepseek_api_key'",),
        ("UPDATE credentials SET value = 'texto' WHERE id = 'deepseek_api_key'",),
    ],
)
def test_changed_row_is_an_error_and_never_another_value(store, new_store, damage, messages):
    store.put("deepseek_api_key", AI_KEY)
    store.put("google_token", TOKEN)
    store.close()
    edit(store.path, damage)
    again = new_store()
    with pytest.raises(CredentialError) as caught:
        again.get("deepseek_api_key")
    assert AI_KEY not in str(caught.value) and TOKEN not in str(caught.value)
    assert again.get("google_token") == TOKEN and again.available
    assert {item.id: item.readable for item in again.items()} == {
        "deepseek_api_key": False,
        "google_token": True,
    }
    again.put("deepseek_api_key", AI_KEY)  # informar de novo resolve
    assert again.get("deepseek_api_key") == AI_KEY
    assert AI_KEY not in "".join(messages)


def test_row_renamed_to_another_service_is_refused(store, new_store):
    store.put("google_token", TOKEN)
    store.close()
    edit(store.path, ("UPDATE credentials SET id = 'openai_api_key', service = 'openai_api_key'",))
    with pytest.raises(CredentialError):
        new_store().get("openai_api_key")


def test_wrong_data_key_reads_nothing_and_changes_nothing(store, new_store):
    store.put("openai_api_key", AI_KEY)
    store.add_other("Nome", TOKEN)
    store.close()
    before = store.path.read_bytes()
    wrong = new_store(OTHER_KEY)
    with pytest.raises(CredentialError):
        wrong.get("openai_api_key")
    assert wrong.opens() is False
    assert [(item.label, item.readable) for item in wrong.items()] == [("", False)] * 2
    wrong.close()
    assert store.path.read_bytes() == before
    assert new_store().opens() is True


def _garbage(path: Path) -> None:
    path.write_bytes(b"isto nao e um banco " * 400)


def _overwritten(path: Path) -> None:
    data = path.read_bytes()
    path.write_bytes(data[:4096] + b"\xff" * (len(data) - 4096))


def _cut(path: Path) -> None:
    path.write_bytes(path.read_bytes()[:5000])


def _foreign(path: Path) -> None:
    path.unlink()
    edit(path, ("CREATE TABLE fotos (id)",))


def _trigger(path: Path) -> None:
    edit(path, ("CREATE TRIGGER t AFTER DELETE ON credentials BEGIN SELECT 1; END",))


def _columns(path: Path) -> None:
    edit(path, ("ALTER TABLE credentials DROP COLUMN service",))


def _newer(path: Path) -> None:
    edit(path, ("PRAGMA user_version = 2",))


@pytest.mark.parametrize(
    "damage", [_garbage, _overwritten, _cut, _foreign, _trigger, _columns, _newer]
)
def test_damaged_file_is_kept_and_the_app_opens(make_services, damage, messages):
    services = make_services()
    services.settings.set_secret("deepseek_api_key", AI_KEY)
    for number in range(20):
        services.credentials.add_other(f"n{number}", "x" * 500)
    services.tool_context("snippets").data.add("snippets", {"title": "Guardado"})
    path = services.paths.credentials
    services.shutdown()
    damage(path)
    before = path.read_bytes()

    services = make_services()
    assert not services.credentials.available
    assert services.settings.get_secret("deepseek_api_key") is None
    assert len(services.tool_context("snippets").data.items("snippets")) == 1
    expected = "mais nova" if damage is _newer else "danificado"
    with pytest.raises(CredentialError, match=expected):
        services.settings.set_secret("deepseek_api_key", AI_KEY)
    with pytest.raises(CredentialError, match=expected):
        services.credentials.items()
    assert expected in services.credentials.problem and path.read_bytes() == before

    kept = services.credentials.start_over()
    assert kept.read_bytes() == before and kept != path and services.credentials.available
    services.settings.set_secret("deepseek_api_key", AI_KEY)
    services.shutdown()
    assert make_services().settings.get_secret("deepseek_api_key") == AI_KEY
    assert AI_KEY not in "".join(messages)


def test_starting_over_does_not_apply_the_old_journal(store):
    _garbage(store.path)
    assert not store.available
    journal = store.path.with_name(store.path.name + "-journal")
    journal.write_bytes(b"resto")
    kept = store.start_over()
    assert not journal.exists() and kept.with_name(kept.name + "-journal").read_bytes() == b"resto"
    store.put("openai_api_key", AI_KEY)
    assert store.get("openai_api_key") == AI_KEY


def test_good_or_busy_file_is_never_set_aside(store, monkeypatch):
    monkeypatch.setattr(credentials, "_WAIT", 0.05)
    store.put("openai_api_key", AI_KEY)
    with pytest.raises(CredentialError):
        store.start_over()
    other = sqlite3.connect(store.path, isolation_level=None)
    other.execute("BEGIN EXCLUSIVE")
    second = CredentialStore(store.path, Cipher(KEY))
    assert not second.available
    for action in (second.start_over, lambda: second.put("openai_api_key", "x")):
        with pytest.raises(CredentialError, match="Outro programa"):
            action()
    other.execute("ROLLBACK")
    other.close()
    assert second.available and second.get("openai_api_key") == AI_KEY
    second.close()


def test_two_threads_and_two_instances_lose_nothing(new_store, monkeypatch):
    # O SQLite não faz fila: num disco lento, com 120 gravações em disputa, uma delas pode passar
    # do prazo do app. Aqui interessa que nada se perca; o prazo tem o teste acima.
    monkeypatch.setattr(credentials, "_WAIT", 60.0)
    stores = [new_store(), new_store()]
    errors, start = [], threading.Barrier(4)

    def work(number: int) -> None:
        try:
            start.wait()
            for turn in range(15):
                stores[number % 2].put(f"t{number}-{turn}", f"valor {number} {turn}")
                stores[number % 2].put("comum", str(number))
        except Exception as error:
            errors.append(error)

    threads = [threading.Thread(target=work, args=(number,)) for number in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors
    for store in (*stores, new_store()):
        assert len(store.items()) == 61
        assert all(store.get(f"t{n}-{t}") == f"valor {n} {t}" for n in range(4) for t in range(15))


def test_failed_write_keeps_the_old_values(store, monkeypatch):
    store.put("a", "1")
    seal = CredentialStore._seal

    def fail(self, id, *args):
        if id == "b":
            raise sqlite3.OperationalError("disco cheio")
        return seal(self, id, *args)

    monkeypatch.setattr(CredentialStore, "_seal", fail)
    with pytest.raises(CredentialError):
        store.put_all({"a": "2", "b": "3"})
    assert store.get("a") == "1" and store.get("b") is None


def test_closed_store_does_not_reopen(store):
    store.put("a", "1")
    store.close()
    with pytest.raises(CredentialError):
        store.get("a")
    assert not store.available


def test_log_hides_the_keys_of_every_service():
    tail = "abcdefghij0123456789ABCDEFGHIJ01234"
    for prefix in ("AIza", "sk-", "sk-proj-", "sk-ant-api03-", "sk-or-v1-", "GOCSPX-"):
        assert tail[:12] not in redact(f"falhou com {prefix}{tail} no pedido")


# -- ligação ao app -------------------------------------------------------------
def test_old_profile_keeps_everything_without_doing_anything(make_services, messages):
    root = old_profile(make_services)
    services = make_services()
    assert {name: services.settings.get_secret(name) for name in OLD} == OLD
    assert {name: services.credentials.get(name) for name in OLD} == OLD
    assert leftovers(services) == []
    assert len(services.tool_context("snippets").data.items("snippets")) == 1
    services.shutdown()
    assert_absent(root, *OLD.values())
    again = make_services()
    assert {name: again.settings.get_secret(name) for name in OLD} == OLD
    text = "".join(messages)
    assert "arquivo próprio: 3" in text and not any(value in text for value in OLD.values())


CHILD = """
import os, sqlite3, sys
from pathlib import Path
from featherbox.core import credentials
from featherbox.core.crypto import Cipher
from featherbox.core.db import Database

root, key, limit = Path(sys.argv[1]), sys.argv[2].encode(), int(sys.argv[3])
steps = 0

def step():
    global steps
    steps += 1
    if steps == limit:
        os._exit(77)

class Counted(sqlite3.Connection):
    def execute(self, *args):
        step()
        return super().execute(*args)

connect, run = sqlite3.connect, Database.execute
db = Database(root / "featherbox.duckdb")
sqlite3.connect = lambda *a, **k: connect(*a, factory=Counted, **k)

def execute(self, *args):
    step()
    return run(self, *args)

Database.execute = execute
cipher = Cipher(key)
credentials.migrate(db, cipher, credentials.CredentialStore(root / "chaves.sqlite3", cipher))
step()
os._exit(0)
"""


@pytest.mark.parametrize("part", range(4))
def test_crash_before_any_step_loses_and_repeats_nothing(make_services, tmp_path, part):
    """O processo morre de verdade antes de cada comando, nos dois bancos, até não faltar nenhum."""
    old = old_profile(make_services, "antigo")
    key = FakeProtector().unprotect((old / "chave-dados.dpapi").read_bytes()).decode()
    script = tmp_path / "migrar.py"
    script.write_text(CHILD, "utf-8")
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).parents[1])}
    crashes, limit = 0, part + 1
    while True:
        name = f"queda-{limit}"
        shutil.copytree(old, tmp_path / name)
        command = [sys.executable, str(script), str(tmp_path / name), key, str(limit)]
        done = subprocess.run(command, env=env, capture_output=True, timeout=60)
        assert done.returncode in (0, 77), done.stderr.decode(errors="replace")
        services = make_services(name)
        assert {n: services.settings.get_secret(n) for n in OLD} == OLD, limit
        assert sorted(item.id for item in services.credentials.items()) == sorted(OLD), limit
        assert leftovers(services) == [], limit
        services.shutdown()
        assert_absent(tmp_path / name, *OLD.values())
        if done.returncode == 0:
            break
        crashes += 1
        limit += 4
    assert crashes >= 5


@pytest.mark.parametrize("failure", ["danificado", "não grava", "relê outra coisa"])
def test_when_the_new_file_fails_the_old_place_still_answers(make_services, monkeypatch, failure):
    root = old_profile(make_services)
    with monkeypatch.context() as patch:
        if failure == "danificado":
            _garbage(root / "chaves.sqlite3")
        elif failure == "não grava":
            patch.setattr(CredentialStore, "_seal", _refuse)
        else:
            patch.setattr(CredentialStore, "get", lambda self, id: None)
        services = make_services()
        assert {name: services.settings.get_secret(name) for name in OLD} == OLD
        assert leftovers(services) == sorted(f"secret.{name}" for name in OLD)
        if failure != "relê outra coisa":
            with pytest.raises(CredentialError):
                services.settings.set_secret("deepseek_api_key", "nova")
            assert services.settings.get_secret("deepseek_api_key") == AI_KEY
        services.shutdown()
    if failure == "danificado":
        (root / "chaves.sqlite3").unlink()
    services = make_services()
    assert {name: services.credentials.get(name) for name in OLD} == OLD
    assert leftovers(services) == []


def _refuse(*args):
    raise sqlite3.OperationalError("disco cheio")


def test_changing_a_key_that_could_not_be_moved_is_final(make_services, monkeypatch):
    old_profile(make_services)
    with monkeypatch.context() as patch:
        patch.setattr(context, "migrate", _refuse)
        services = make_services()
    services.settings.set_secret("deepseek_api_key", "nova")
    services.settings.set_secret("google_token", None)
    services.shutdown()
    services = make_services()
    assert services.settings.get_secret("deepseek_api_key") == "nova"
    assert services.settings.get_secret("google_token") is None
    assert services.settings.get_secret("backup_key") == DERIVED


def test_unreadable_old_secret_stays_and_does_not_stop_the_others(make_services):
    old_profile(make_services)
    services = make_services("dados")
    write_old(services, OLD)
    services.db.execute(
        "UPDATE config SET value = 'estragado' WHERE key = 'secret.deepseek_api_key'"
    )
    services.credentials.delete("deepseek_api_key")
    services.shutdown()
    services = make_services()
    assert leftovers(services) == ["secret.deepseek_api_key"]
    assert services.settings.get_secret("deepseek_api_key") is None
    assert services.settings.get_secret("google_token") == TOKEN
    services.settings.set_secret("deepseek_api_key", AI_KEY)
    assert services.settings.get_secret("deepseek_api_key") == AI_KEY and not leftovers(services)


def test_key_typed_in_the_old_version_wins(make_services):
    old_profile(make_services)
    services = make_services()
    write_old(services, {"deepseek_api_key": "digitada-na-antiga"})
    services.shutdown()
    services = make_services()
    assert services.credentials.get("deepseek_api_key") == "digitada-na-antiga"
    assert services.credentials.get("google_token") == TOKEN and leftovers(services) == []


@pytest.mark.parametrize("with_database", [True, False])
@pytest.mark.parametrize("damage", ["ausente", "de outro perfil", "ilegível"])
def test_only_credentials_and_no_right_key(make_services, damage, with_database):
    services = make_services()
    services.settings.set_secret("deepseek_api_key", AI_KEY)
    paths, other = services.paths, make_services("outro").paths.key_file
    services.shutdown()
    if not with_database:
        paths.database.unlink()
    original = paths.key_file.read_bytes()
    if damage == "ausente":
        paths.key_file.unlink()
    else:
        paths.key_file.write_bytes(other.read_bytes() if damage == "de outro perfil" else b"lixo")

    def content():
        return {file.name: file.read_bytes() for file in paths.root.iterdir() if file.is_file()}

    before = content()
    for _ in range(2):
        with pytest.raises(KeyUnavailableError) as caught:
            make_services()
        assert str(caught.value)
    assert content() == before
    paths.key_file.write_bytes(original)
    assert make_services().settings.get_secret("deepseek_api_key") == AI_KEY


@pytest.mark.parametrize("with_database", [True, False])
def test_starting_over_only_the_credentials_opens_the_app_again(make_services, with_database):
    services = make_services()
    services.settings.set_secret("deepseek_api_key", AI_KEY)
    paths, other = services.paths, make_services("outro").paths.key_file
    services.shutdown()
    if not with_database:
        paths.database.unlink()
    paths.key_file.write_bytes(other.read_bytes())
    before = paths.credentials.read_bytes()
    with pytest.raises(context.CredentialsUnreadableError):
        make_services()
    kept = context.start_over_credentials(paths.root, FakeProtector())
    assert kept.read_bytes() == before and kept.parent == paths.root
    services = make_services()
    assert services.credentials.items() == [] and services.credentials.available
    services.settings.set_secret("deepseek_api_key", "nova")
    assert services.settings.get_secret("deepseek_api_key") == "nova"


def test_other_data_with_the_wrong_key_does_not_offer_to_start_over(make_services):
    services = make_services()
    services.settings.set_secret("deepseek_api_key", AI_KEY)
    services.tool_context("snippets").data.add("snippets", {"title": "Guardado"})
    paths, other = services.paths, make_services("outro").paths.key_file
    services.shutdown()
    paths.key_file.write_bytes(other.read_bytes())
    with pytest.raises(KeyUnavailableError) as caught:
        make_services()
    assert not isinstance(caught.value, context.CredentialsUnreadableError)
    paths.key_file.unlink()
    with pytest.raises(KeyUnavailableError):
        context.start_over_credentials(paths.root, FakeProtector())
    assert not paths.key_file.exists() and paths.credentials.exists()


def test_second_instance_does_not_disturb_the_first(make_services, tmp_path):
    services = make_services()
    services.settings.set_secret("deepseek_api_key", AI_KEY)
    code = (
        "import sys\nfrom conftest import FakeProtector, make_env\n"
        "from featherbox.core.context import create_services\n"
        "create_services(sys.argv[1], protector=FakeProtector(), env=make_env())\n"
    )
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).parents[1])}
    command = [sys.executable, "-c", code, str(services.paths.root)]
    done = subprocess.run(command, env=env, capture_output=True, timeout=60)
    assert done.returncode == 1 and AI_KEY.encode() not in done.stderr
    services.settings.set_secret("deepseek_api_key", "outra-chave")
    assert services.settings.get_secret("deepseek_api_key") == "outra-chave"


def test_backup_has_no_credentials_and_restoring_keeps_the_local_ones(make_services):
    origin, target = make_services("origem"), make_services("destino")
    for services in (origin, target):
        for service in SERVICES:
            services.settings.set_secret(service.id, f"{service.id}-de-{services.paths.root.name}")
        services.credentials.add_other("Nome livre", AI_KEY)
    manager = BackupManager(origin)
    manager.set_password("senha de teste longa", n=2**12)
    derived = origin.settings.get_secret("backup_key")
    data, collected = manager.export(), json.dumps(manager._collect())
    for text in (derived, AI_KEY, "Nome livre", *(f"{s.id}-de-origem" for s in SERVICES)):
        assert text not in collected and not any(form in data for form in forms(text))

    BackupManager(target).restore(data, "senha de teste longa")
    for service in SERVICES:
        expected = derived if service.id == "backup_key" else f"{service.id}-de-destino"
        assert target.settings.get_secret(service.id) == expected
    assert [i.label for i in target.credentials.items() if i.service == "outra"] == ["Nome livre"]


# -- de onde vem o valor em uso ---------------------------------------------------
def test_priority_is_app_then_environment_then_env_files(tmp_path, monkeypatch):
    for service in SERVICES:
        monkeypatch.delenv(service.env or "SEM_NOME", raising=False)
    root, program = tmp_path / "dados", tmp_path / "programa"
    root.mkdir()
    program.mkdir()
    monkeypatch.setattr(context, "install_dir", lambda: program)
    monkeypatch.setattr("featherbox.core.env.install_dir", lambda: program)
    names = [service for service in SERVICES if service.env]

    def resolved() -> set:
        services = create_services(root, protector=FakeProtector())
        try:
            assert services.resolve("google_token") == services.resolve("backup_key") == ("", "")
            return {services.resolve(service.id) for service in names}
        finally:
            services.shutdown()

    def write(folder: Path, value: str) -> None:
        (folder / ".env").write_text("".join(f"{s.env}={value}\n" for s in names), "utf-8")

    assert resolved() == {("", "")}
    write(program, "do-programa")
    assert resolved() == {("do-programa", ".env")}
    write(root, "dos-dados")
    assert resolved() == {("dos-dados", ".env")}
    for service in names:
        monkeypatch.setenv(service.env, "do-ambiente")
    assert resolved() == {("do-ambiente", "ambiente")}
    services = create_services(root, protector=FakeProtector())
    for service in names:
        services.settings.set_secret(service.id, "do-app")
    services.shutdown()
    assert resolved() == {("do-app", "app")}


def test_google_client_can_come_from_the_app(make_services):
    services = make_services()
    drive = gdrive.GoogleDrive(services)
    assert not drive.is_configured
    with pytest.raises(gdrive.NotConfiguredError) as caught:
        drive._client_config()
    assert "Chaves e tokens" in str(caught.value) and ".env" in str(caught.value)
    services.settings.set_secret("google_client_id", "id-inventado")
    services.settings.set_secret("google_client_secret", "segredo-inventado")
    installed = drive._client_config()["installed"]
    assert drive.is_configured
    assert (installed["client_id"], installed["client_secret"]) == (
        "id-inventado",
        "segredo-inventado",
    )


def test_google_reports_when_the_token_cannot_be_kept(make_services):
    services = make_services(google_client_id="x", google_client_secret="y")
    services.settings.set_secret("google_token", TOKEN)
    path = services.paths.credentials
    services.shutdown()
    _garbage(path)
    services = make_services(google_client_id="x", google_client_secret="y")

    class Credentials:
        refresh_token, token, granted_scopes = "r", "t", gdrive.SCOPES

    class Flow:
        def run_local_server(self, **kwargs):
            return Credentials()

    drive = gdrive.GoogleDrive(services, flow_factory=lambda *args: Flow())
    for action in (drive.connect, drive.disconnect):
        with pytest.raises(gdrive.DriveError, match="danificado"):
            action()


def test_shutdown_releases_the_file(tmp_path):
    services = create_services(tmp_path / "d", protector=FakeProtector(), env=make_env())
    services.settings.set_secret("openai_api_key", AI_KEY)
    services.shutdown()
    services.paths.credentials.unlink()
