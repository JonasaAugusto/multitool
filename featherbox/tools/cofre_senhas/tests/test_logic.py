import json

import pytest

from featherbox_kit.data import JsonData, MemoryData

from .. import vault_format as fmt
from ..logic import Entry, KdfParams, Vault, VaultDamaged, VaultError, VaultLocked, WrongPassword

MINIMUM = KdfParams(memory_kib=65_536, iterations=3, lanes=4)  # o piso: testes rápidos
PASSWORD = "senha-mestra fictícia"


def new_vault(data):
    vault = Vault(data, params=MINIMUM)
    vault.create(PASSWORD)
    return vault


def reopened(data, password=PASSWORD):
    vault = Vault(data, params=MINIMUM)
    vault.unlock(password)
    return vault


@pytest.fixture
def data(tmp_path):
    return JsonData(tmp_path / "cofre.json")


# -- criar, abrir e bloquear --------------------------------------------------------
def test_create_with_the_default_cost_and_open(data):
    vault = Vault(data)
    assert not vault.exists and not vault.is_open
    vault.create(PASSWORD)
    assert vault.exists and vault.is_open and vault.entries() == []
    assert data.get("cofre")["kdf"]["memoria_kib"] == 262_144

    other = Vault(data)
    assert other.exists and not other.is_open
    other.unlock(PASSWORD)
    assert other.is_open


def test_wrong_password_opens_nothing_and_writes_nothing(data):
    new_vault(data)
    before = data.path.read_bytes()
    vault = Vault(data)
    with pytest.raises(WrongPassword):
        vault.unlock("outra senha fictícia")
    assert not vault.is_open and data.path.read_bytes() == before


def test_wrong_password_locks_a_vault_that_was_open(data):
    vault = new_vault(data)
    with pytest.raises(WrongPassword):
        vault.unlock("outra senha fictícia")
    assert not vault.is_open


def test_locked_vault_gives_nothing(data):
    vault = new_vault(data)
    key = vault._key
    vault.lock()
    assert not vault.is_open and key == bytes(32)
    with pytest.raises(VaultLocked):
        vault.entries()
    vault.lock()  # de novo, sem efeito
    vault.unlock(PASSWORD)
    assert vault.is_open


def test_opening_what_does_not_exist():
    with pytest.raises(VaultError, match="Ainda não há"):
        Vault(MemoryData()).unlock(PASSWORD)


def test_create_never_replaces_a_vault(data):
    new_vault(data)
    before = data.path.read_bytes()
    with pytest.raises(VaultError, match="Já existe"):
        Vault(data, params=MINIMUM).create(PASSWORD)
    data.set("cofre", {})  # danificado também conta como existente
    with pytest.raises(VaultError, match="Já existe"):
        Vault(data, params=MINIMUM).create(PASSWORD)
    data.set("cofre", json.loads(before)["_kv"]["cofre"])
    assert reopened(data).is_open


def test_records_without_a_header_mean_a_damaged_vault():
    data = MemoryData()
    data.put("registros", "a" * 32, {"v": 1, "n": "", "c": ""})
    vault = Vault(data, params=MINIMUM)
    with pytest.raises(VaultDamaged):
        vault.create(PASSWORD)
    with pytest.raises(VaultDamaged):
        vault.unlock(PASSWORD)
    assert not vault.exists


def test_two_windows_creating_at_once_keep_the_first(monkeypatch):
    data = MemoryData()
    real = fmt.new_header

    def slow(password, params):
        monkeypatch.setattr(fmt, "new_header", real)
        new_vault(data)  # a outra janela termina durante a derivação desta
        return real(password, params)

    monkeypatch.setattr(fmt, "new_header", slow)
    late = Vault(data, params=MINIMUM)
    with pytest.raises(VaultError, match="Já existe"):
        late.create("outra senha fictícia")
    assert not late.is_open and reopened(data).is_open


def test_new_vault_is_checked_before_being_saved(monkeypatch):
    data = MemoryData()
    monkeypatch.setattr(fmt, "open_header", lambda *_args: bytearray(32))
    with pytest.raises(VaultError, match="Nada foi gravado"):
        Vault(data, params=MINIMUM).create(PASSWORD)
    assert data.get("cofre") is None


def test_failure_while_creating_leaves_nothing(data, monkeypatch):
    def full(*_args):
        raise OSError("disco cheio")

    vault = Vault(data, params=MINIMUM)
    with monkeypatch.context() as patch:
        patch.setattr(data, "set", full)
        with pytest.raises(OSError):
            vault.create(PASSWORD)
    assert not vault.is_open and not vault.exists
    vault.create(PASSWORD)


def test_locking_during_the_derivation_wins(data, monkeypatch):
    new_vault(data)
    vault = Vault(data, params=MINIMUM)
    real = fmt.open_header

    def slow(header, password):
        key = real(header, password)
        vault.lock()  # o bloqueio automático dispara enquanto a chave é derivada
        return key

    monkeypatch.setattr(fmt, "open_header", slow)
    with pytest.raises(VaultLocked):
        vault.unlock(PASSWORD)
    assert not vault.is_open


def test_repr_has_no_secrets(data):
    entry = Entry("1", "Banco", password="segredo-de-teste", notes="anotação-de-teste")
    assert "segredo-de-teste" not in repr(entry) and "anotação-de-teste" not in repr(entry)
    vault = new_vault(data)
    assert PASSWORD not in repr(vault) and bytes(vault._key).hex() not in repr(vault)
