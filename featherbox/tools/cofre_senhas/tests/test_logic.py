import errno
import json
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from featherbox_kit import data as kit_data
from featherbox_kit.data import JsonData, MemoryData
from featherbox_kit.files import FileError

from .. import vault_format as fmt
from ..logic import Entry, KdfParams, Vault, VaultDamaged, VaultError, VaultLocked, WrongPassword

MINIMUM = KdfParams(memory_kib=65_536, iterations=3, lanes=4)  # o piso: testes rápidos
PASSWORD = "senha-mestra fictícia"
NEW_PASSWORD = "outra senha fictícia"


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
        vault.unlock(NEW_PASSWORD)
    assert not vault.is_open and data.path.read_bytes() == before


def test_wrong_password_locks_a_vault_that_was_open(data):
    vault = new_vault(data)
    with pytest.raises(WrongPassword):
        vault.unlock(NEW_PASSWORD)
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
        late.create(NEW_PASSWORD)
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


# -- itens --------------------------------------------------------------------------
BANK = Entry(
    "",
    "Banco Fictício",
    username="joana.teste",
    password="segredo-de-teste-1",
    url="https://banco.exemplo",
    notes="pergunta: açaí",
)
MAIL = Entry("", "e-mail de teste", username="joana@exemplo", password="segredo-de-teste-2")


@pytest.fixture
def vault(data):
    vault = new_vault(data)
    vault.add(BANK)
    vault.add(MAIL)
    return vault


def test_nothing_readable_reaches_the_storage(data, vault):
    stored = data.path.read_text("utf-8")
    parsed = json.dumps(json.loads(stored), ensure_ascii=False)
    for entry in (BANK, MAIL):
        for secret in (entry.title, entry.username, entry.password, entry.url, entry.notes):
            assert not secret or (secret not in stored and secret not in parsed)
    assert PASSWORD not in stored and os.listdir(data.path.parent) == [data.path.name]


def test_items_survive_reopening(data, vault):
    assert [entry.title for entry in vault.entries()] == ["Banco Fictício", "e-mail de teste"]
    bank = reopened(data).entries()[0]
    assert bank == vault.entries()[0]
    assert bank == replace(BANK, id=bank.id, updated_at=bank.updated_at)
    assert bank.id and bank.updated_at > 0


def test_update_and_remove(data, vault):
    bank, mail = vault.entries()
    changed = vault.update(replace(bank, password="segredo-de-teste-3", updated_at=0))
    assert changed.id == bank.id and changed.updated_at >= bank.updated_at
    vault.remove(mail.id)
    assert vault.entries() == [changed] == reopened(data).entries()
    for action in (lambda: vault.remove(mail.id), lambda: vault.update(mail)):
        with pytest.raises(VaultError, match="não está mais"):
            action()


@pytest.mark.parametrize(
    ("text", "titles"),
    [
        ("", ["Banco Fictício", "e-mail de teste"]),
        ("FICTICIO", ["Banco Fictício"]),
        ("joana banco", ["Banco Fictício"]),
        ("JOANA", ["Banco Fictício", "e-mail de teste"]),
        ("acai", ["Banco Fictício"]),
        ("banco.exemplo", ["Banco Fictício"]),
        ("segredo", []),
        ("inexistente", []),
    ],
)
def test_search_ignores_accents_and_never_looks_at_passwords(vault, text, titles):
    assert [entry.title for entry in vault.search(text)] == titles


def test_same_item_saved_twice_never_repeats_the_nonce(data, vault):
    bank = vault.entries()[0]
    seen = {record["n"] for _, record in data.items("registros")}
    for _ in range(50):
        bank = vault.update(bank)
        seen.add(data.item("registros", bank.id)["n"])
    assert len(seen) == 52


def test_item_without_a_title_or_with_invalid_text(data, vault):
    before = data.path.read_bytes()
    with pytest.raises(VaultError, match="título"):
        vault.add(replace(BANK, title=" "))
    with pytest.raises(VaultError) as caught:
        vault.add(replace(BANK, password="segredo\ud800"))
    assert "segredo" not in str(caught.value)
    assert data.path.read_bytes() == before and len(vault.entries()) == 2


def test_locked_vault_refuses_every_operation(data, vault):
    bank = vault.entries()[0]
    before = data.path.read_bytes()
    vault.lock()
    for action in (
        lambda: vault.add(MAIL),
        lambda: vault.update(bank),
        lambda: vault.remove(bank.id),
        lambda: vault.search(""),
    ):
        with pytest.raises(VaultLocked):
            action()
    assert data.path.read_bytes() == before


def test_swapped_and_damaged_items_do_not_hide_the_others(data, vault):
    third = vault.add(replace(BANK, title="Outro"))
    first, second = (entry.id for entry in vault.entries()[:2])
    a, b = data.item("registros", first), data.item("registros", second)
    data.put("registros", first, b)
    data.put("registros", second, a)
    data.put("registros", "f" * 32, "lixo")
    before = data.path.read_bytes()
    again = reopened(data)
    assert again.entries() == [third] and again.unreadable == 3
    with pytest.raises(VaultError, match="não está mais"):
        again.remove(first)
    assert data.path.read_bytes() == before  # nada é apagado sozinho


def test_item_from_another_vault_is_refused(data, vault):
    other = MemoryData()
    foreign = new_vault(other).add(BANK)
    data.put("registros", foreign.id, other.item("registros", foreign.id))
    again = reopened(data)
    assert len(again.entries()) == 2 and again.unreadable == 1


# -- duas janelas -------------------------------------------------------------------
def test_two_windows_keep_the_items_of_both(data, vault):
    other = reopened(JsonData(data.path))
    mine = vault.add(replace(BANK, title="Da primeira"))
    theirs = other.add(replace(BANK, title="Da segunda"))
    assert {mine.id, theirs.id} <= {entry.id for entry in reopened(data).entries()}


def test_two_windows_editing_the_same_item(data, vault):
    other = reopened(JsonData(data.path))
    bank = vault.entries()[0]
    newer = other.update(replace(bank, password="segredo-de-teste-novo"))
    with pytest.raises(VaultError, match="outra janela"):
        vault.update(replace(bank, title="Atrasado"))
    assert vault.entries()[0] == newer == reopened(data).entries()[0]
    other.remove(bank.id)
    with pytest.raises(VaultError, match="outra janela"):
        vault.remove(bank.id)
    assert [entry.title for entry in vault.entries()] == ["e-mail de teste"]


# -- falhas ao gravar ---------------------------------------------------------------
STEPS = ("tempfile.mkstemp", "os.fdopen", "os.fsync", "os.replace")


class _HalfWritten:
    """Arquivo que recebe metade do conteúdo antes de o disco encher."""

    def __init__(self, handle, mode):
        self._file = open(handle, mode)

    def __enter__(self):
        return self

    def __exit__(self, *_error):
        self._file.close()

    def write(self, content):
        self._file.write(content[: len(content) // 2])
        self._file.flush()
        raise OSError(errno.ENOSPC, "sem espaço")


def _break(monkeypatch, step):
    """O disco enche nesta etapa da gravação do JsonData."""
    module, name = step.split(".")

    def full(*_args, **_kwargs):
        raise OSError(errno.ENOSPC, "sem espaço")

    broken = _HalfWritten if name == "fdopen" else full
    monkeypatch.setattr(getattr(kit_data, module), name, broken)


@pytest.mark.parametrize("step", STEPS)
@pytest.mark.parametrize("action", ["add", "update", "remove"])
def test_full_disk_keeps_the_previous_vault(data, vault, monkeypatch, step, action):
    before, entries = data.path.read_bytes(), vault.entries()
    run = {
        "add": lambda: vault.add(MAIL),
        "update": lambda: vault.update(replace(entries[0], password="nova-de-teste")),
        "remove": lambda: vault.remove(entries[0].id),
    }[action]
    with monkeypatch.context() as patch:
        _break(patch, step)
        with pytest.raises(FileError) as caught:
            run()
    assert "nova-de-teste" not in str(caught.value) and MAIL.password not in str(caught.value)
    assert data.path.read_bytes() == before and os.listdir(data.path.parent) == [data.path.name]
    assert vault.entries() == entries == reopened(data).entries()
    run()  # com espaço de novo, a mesma operação funciona


PACKAGE = __name__.rpartition(".tests")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]
CRASH = """
import os, sys
from importlib import import_module
from featherbox_kit import data as kit_data
logic = import_module(sys.argv[1] + ".logic")
data = kit_data.JsonData(sys.argv[2])
step, action = sys.argv[3:]
vault = logic.Vault(data, params=logic.KdfParams(65536, 3, 4))
vault.unlock("senha-mestra fictícia")
module, name = step.removesuffix(" depois").split(".")
module = getattr(kit_data, module)
real = getattr(module, name)
def die(*args, **kwargs):
    if step.endswith(" depois"):
        real(*args, **kwargs)
    elif name == "fsync":  # morre com o arquivo parcial pela metade
        os.ftruncate(args[0], 100)
    os._exit(77)
setattr(module, name, die)
if action == "add":
    vault.add(logic.Entry("", "Novo", password="segredo-de-teste-9"))
elif action == "update":
    vault.update(logic.Entry(vault.entries()[0].id, "Novo", password="segredo-de-teste-9"))
else:
    vault.change_password("senha-mestra fictícia", "outra senha fictícia")
"""


def _crash(path, step, action):
    """Outro processo morre de verdade, sem limpar nada, nesta etapa."""
    done = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", CRASH, PACKAGE, str(path), step, action],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 77, done.stderr


@pytest.mark.parametrize("step", [*STEPS, "os.replace depois"])
@pytest.mark.parametrize("action", ["add", "update"])
def test_crash_while_saving_keeps_a_vault_that_opens(data, vault, step, action):
    before, entries = data.path.read_bytes(), vault.entries()
    _crash(data.path, step, action)
    after = reopened(data)
    assert after.unreadable == 0
    if step.endswith("depois"):
        assert "Novo" in [entry.title for entry in after.entries()]
    else:
        assert data.path.read_bytes() == before and after.entries() == entries
    for leftover in data.path.parent.iterdir():  # um .part abandonado também só tem texto cifrado
        assert b"segredo" not in leftover.read_bytes()


# -- trocar a senha-mestra ----------------------------------------------------------
def test_change_password(data, vault):
    records, header = data.items("registros"), data.get("cofre")
    vault.change_password(PASSWORD, NEW_PASSWORD)
    assert data.items("registros") == records  # nem os registros nem a ordem mudam
    changed = data.get("cofre")
    assert changed["id"] == header["id"]
    assert changed["kdf"]["sal"] != header["kdf"]["sal"]
    assert changed["chave"]["nonce"] != header["chave"]["nonce"]
    with pytest.raises(WrongPassword):
        reopened(data)
    assert reopened(data, NEW_PASSWORD).entries() == vault.entries()
    extra = vault.add(MAIL)  # quem trocou continua com o cofre aberto e gravando
    assert extra in reopened(data, NEW_PASSWORD).entries()


def test_change_password_needs_the_current_one(data, vault):
    before = data.path.read_bytes()
    with pytest.raises(WrongPassword):
        vault.change_password(NEW_PASSWORD, NEW_PASSWORD)
    assert data.path.read_bytes() == before and vault.is_open


def test_change_password_with_the_vault_locked(data, vault):
    vault.lock()
    vault.change_password(PASSWORD, NEW_PASSWORD)
    assert not vault.is_open
    vault.unlock(NEW_PASSWORD)
    assert len(vault.entries()) == 2


def test_locking_during_the_change_does_not_spoil_the_key(data, vault, monkeypatch):
    """O bloqueio zera a chave em uso; a nova senha não pode embrulhar uma chave zerada."""
    real, entries = fmt.rewrap, vault.entries()

    def slow(*args):
        vault.lock()
        return real(*args)

    monkeypatch.setattr(fmt, "rewrap", slow)
    vault.change_password(PASSWORD, NEW_PASSWORD)
    assert not vault.is_open and reopened(data, NEW_PASSWORD).entries() == entries


def test_new_header_is_checked_before_replacing_the_old(data, vault, monkeypatch):
    before = data.path.read_bytes()
    real = fmt.rewrap
    monkeypatch.setattr(
        fmt, "rewrap", lambda header, _key, new, params: real(header, bytes(32), new, params)
    )
    with pytest.raises(VaultError, match="Nada foi gravado"):
        vault.change_password(PASSWORD, NEW_PASSWORD)
    assert data.path.read_bytes() == before


@pytest.mark.parametrize("step", STEPS)
def test_full_disk_while_changing_keeps_the_old_password(data, vault, monkeypatch, step):
    before, entries = data.path.read_bytes(), vault.entries()
    with monkeypatch.context() as patch:
        _break(patch, step)
        with pytest.raises(FileError):
            vault.change_password(PASSWORD, NEW_PASSWORD)
    assert data.path.read_bytes() == before and reopened(data).entries() == entries
    with pytest.raises(WrongPassword):
        reopened(data, NEW_PASSWORD)
    vault.add(MAIL)  # a janela aberta continua utilizável


@pytest.mark.parametrize("step", [*STEPS, "os.replace depois"])
def test_crash_while_changing_leaves_exactly_one_password(data, vault, step):
    before, entries = data.path.read_bytes(), vault.entries()
    _crash(data.path, step, "change")
    valid, invalid = PASSWORD, NEW_PASSWORD
    if step.endswith("depois"):
        valid, invalid = invalid, valid
    else:
        assert data.path.read_bytes() == before
    assert reopened(data, valid).entries() == entries
    with pytest.raises(WrongPassword):
        reopened(data, invalid)


def test_lack_of_memory_while_changing(data, vault, monkeypatch):
    before = data.path.read_bytes()

    class Starved:
        def __init__(self, **_kwargs):
            pass

        def derive(self, _secret):
            raise MemoryError

    with monkeypatch.context() as patch:
        patch.setattr(fmt, "Argon2id", Starved)
        with pytest.raises(VaultError, match="memória"):
            vault.change_password(PASSWORD, NEW_PASSWORD)
    assert data.path.read_bytes() == before and vault.is_open


# -- cabeçalho trocado por fora -----------------------------------------------------
def _assert_refused(vault, data, action):
    before = data.path.read_bytes()
    with pytest.raises(VaultLocked, match="Nada foi gravado"):
        action()
    assert not vault.is_open and data.path.read_bytes() == before


@pytest.mark.parametrize("action", ["add", "update", "remove", "change_password"])
def test_restored_backup_blocks_the_open_vault(data, vault, action):
    bank = vault.entries()[0]
    other = MemoryData()
    new_vault(other)
    data.set("cofre", other.get("cofre"))  # outro cofre, com a mesma senha-mestra
    run = {
        "add": lambda: vault.add(MAIL),
        "update": lambda: vault.update(bank),
        "remove": lambda: vault.remove(bank.id),
        "change_password": lambda: vault.change_password(PASSWORD, NEW_PASSWORD),
    }[action]
    _assert_refused(vault, data, run)


def test_missing_header_blocks_the_open_vault(data, vault):
    data.delete("cofre")
    _assert_refused(vault, data, lambda: vault.add(MAIL))


def test_password_changed_in_another_window_blocks_this_one(data, vault):
    reopened(JsonData(data.path)).change_password(PASSWORD, NEW_PASSWORD)
    _assert_refused(vault, data, lambda: vault.add(MAIL))
    vault.unlock(NEW_PASSWORD)
    vault.add(MAIL)
    assert len(reopened(data, NEW_PASSWORD).entries()) == 3


def test_two_windows_changing_the_password_at_once(data, vault, monkeypatch):
    """A que termina por último não desfaz a troca da outra."""
    real = fmt.rewrap

    def slow(*args):
        monkeypatch.setattr(fmt, "rewrap", real)
        Vault(JsonData(data.path), params=MINIMUM).change_password(PASSWORD, NEW_PASSWORD)
        return real(*args)

    monkeypatch.setattr(fmt, "rewrap", slow)
    with pytest.raises(VaultLocked):
        vault.change_password(PASSWORD, "terceira senha fictícia")
    assert len(reopened(data, NEW_PASSWORD).entries()) == 2


# -- vários programas ao mesmo tempo --------------------------------------------------
TOGETHER = """
import sys
from importlib import import_module
from featherbox_kit.data import JsonData
logic = import_module(sys.argv[1] + ".logic")
vault = logic.Vault(JsonData(sys.argv[2], timeout=30), params=logic.KdfParams(65536, 3, 4))
if sys.argv[3] == "add":
    vault.unlock("senha-mestra fictícia")
print("pronto", flush=True)
sys.stdin.readline()
if sys.argv[3] == "add":
    try:
        for n in range(1000):
            entry = vault.add(logic.Entry("", f"Item {n}", password="segredo-de-teste"))
            print(entry.id, flush=True)  # confirmado
    except logic.VaultLocked:
        print("bloqueado", flush=True)
else:
    vault.change_password("senha-mestra fictícia", "outra senha fictícia")
"""


@pytest.mark.parametrize("attempt", range(5))
def test_password_change_while_other_programs_add_items(data, vault, attempt):
    before = {entry.id for entry in vault.entries()}
    programs = []
    try:
        for action in ("add", "add", "change"):  # um de cada vez: só uma derivação por vez
            program = subprocess.Popen(
                [sys.executable, "-X", "utf8", "-c", TOGETHER, PACKAGE, str(data.path), action],
                cwd=ROOT,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                encoding="utf-8",
            )
            programs.append(program)
            assert program.stdout.readline() == "pronto\n", program.stderr.read()
        for program in programs:
            program.stdin.write("\n")
            program.stdin.flush()
        results = [program.communicate(timeout=60) for program in programs]
    finally:
        for program in programs:
            program.kill()
            program.wait()
    assert [program.returncode for program in programs] == [0, 0, 0], results
    confirmed = set()
    for out, _ in results[:2]:
        *ids, last = out.split()
        assert last == "bloqueado"  # quem estava com a senha antiga parou de gravar
        confirmed.update(ids)
    after = reopened(data, NEW_PASSWORD)
    assert confirmed and after.unreadable == 0
    assert {entry.id for entry in after.entries()} == before | confirmed
    with pytest.raises(WrongPassword):
        reopened(data)


def test_nobody_writes_between_the_check_and_the_change(data, vault, monkeypatch):
    """Outro programa que tente gravar depois da conferência do cabeçalho tem de esperar."""
    refused, real = [], Vault._check_header

    def check(self, expected):
        real(self, expected)
        with pytest.raises(FileError, match="Outro programa"):
            JsonData(data.path, timeout=0).set("cofre", "de outro programa")
        refused.append(True)

    monkeypatch.setattr(Vault, "_check_header", check)
    bank = vault.entries()[0]
    vault.update(vault.add(MAIL))
    vault.remove(bank.id)
    vault.change_password(PASSWORD, NEW_PASSWORD)
    assert len(refused) == 5 and len(reopened(data, NEW_PASSWORD).entries()) == 2


def test_vault_in_use_by_another_program_is_not_changed(data, vault):
    data.timeout = 0
    before, entries = data.path.read_bytes(), vault.entries()
    with JsonData(data.path).transaction():
        for action in (
            lambda: vault.add(MAIL),
            lambda: vault.update(replace(entries[0], title="Outro")),
            lambda: vault.remove(entries[0].id),
            lambda: vault.change_password(PASSWORD, NEW_PASSWORD),
        ):
            with pytest.raises(FileError, match="Nada foi gravado"):
                action()
        assert vault.is_open and vault.entries() == entries
        assert reopened(JsonData(data.path)).entries() == entries  # abrir não espera
    assert data.path.read_bytes() == before
