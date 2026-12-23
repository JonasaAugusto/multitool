"""O cofre de senhas levado de um computador para outro pelo backup do Featherbox."""

from __future__ import annotations

import base64
import io
import json
import zipfile

import pytest

from featherbox.core.crypto import Cipher, derive_key
from featherbox.services.backup import BackupManager
from featherbox.tools.cofre_senhas.logic import Entry, KdfParams, Vault, WrongPassword

RECOVERY = "recuperação fictícia"
MASTER = "mestra-ficticia-123"
OTHER = "outra-ficticia-456"
MINIMUM = KdfParams(memory_kib=65_536, iterations=3, lanes=4)
ENTRY = Entry(
    id="",
    title="Banco Inventado",
    username="fulana.ficticia",
    password="S3nh@-do-banco",
    url="https://banco.exemplo.test",
    notes="código de recuperação 987654",
)
TEXTS = (ENTRY.title, ENTRY.username, ENTRY.password, ENTRY.url, ENTRY.notes, MASTER)


def vault_of(services) -> Vault:
    return Vault(services.tool_context("cofre_senhas").data, params=MINIMUM)


@pytest.fixture
def first(make_services):
    """O computador de origem, com um item no cofre."""
    services = make_services("computador-a")
    vault = vault_of(services)
    vault.create(MASTER)
    vault.add(ENTRY)
    BackupManager(services).set_password(RECOVERY, n=2**12)
    return services


def decrypted(backup: bytes) -> str:
    """O que lê quem tem o arquivo e a senha de recuperação, mas não a senha-mestra."""
    with zipfile.ZipFile(io.BytesIO(backup)) as archive:
        kdf = json.loads(archive.read("manifest.json"))["kdf"]
        key = derive_key(RECOVERY, base64.b64decode(kdf["salt"]), n=kdf["n"])
        content = json.loads(Cipher(key).decrypt_bytes(archive.read("dados.enc")))
    return json.dumps(content, ensure_ascii=False)


def test_backup_opens_in_another_computer_with_the_master_password(first, make_services):
    second = make_services("computador-b")
    assert not vault_of(second).exists
    BackupManager(second).restore(BackupManager(first).export(), RECOVERY)

    vault = vault_of(second)
    assert vault.exists and not vault.is_open
    for wrong in (OTHER, RECOVERY):
        with pytest.raises(WrongPassword):
            vault.unlock(wrong)
    vault.unlock(MASTER)
    (entry,) = vault.entries()
    assert (entry.title, entry.username, entry.password, entry.url, entry.notes) == TEXTS[:-1]
    assert vault.unreadable == 0


def test_recovery_password_alone_reads_nothing(first):
    backup = BackupManager(first).export()
    content = decrypted(backup)
    assert "featherbox-cofre" in content  # o cofre está lá
    for text in TEXTS:
        encoded = base64.b64encode(text.encode()).decode().rstrip("=")[:-1]
        for form in (text, json.dumps(text)[1:-1], encoded):
            assert form not in content
        assert text.encode() not in backup


def test_old_backup_brings_back_the_old_master_password(first):
    old = BackupManager(first).export()
    vault = vault_of(first)
    vault.unlock(MASTER)
    vault.change_password(MASTER, OTHER)
    vault.remove(vault.entries()[0].id)

    BackupManager(first).restore(old, RECOVERY)
    vault = vault_of(first)
    with pytest.raises(WrongPassword):
        vault.unlock(OTHER)
    vault.unlock(MASTER)
    assert [entry.title for entry in vault.entries()] == [ENTRY.title]  # o excluído volta
