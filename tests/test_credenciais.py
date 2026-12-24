"""Chaves e tokens: cifra por linha, arquivo danificado, migração do DuckDB e quedas no meio."""

from __future__ import annotations

import base64
import json
import sqlite3
import threading
from pathlib import Path

import pytest
from loguru import logger

from featherbox.core import credentials
from featherbox.core.credentials import CredentialError, CredentialStore
from featherbox.core.crypto import Cipher
from featherbox.core.log import redact, setup_logging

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


def test_two_threads_and_two_instances_lose_nothing(new_store):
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
