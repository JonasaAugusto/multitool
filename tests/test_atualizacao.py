"""O formato dos dados é o da v0.1: quem usa a versão antiga atualiza e consegue voltar.

As duas versões abrem a mesma pasta de dados. Se um teste daqui falhar, a mudança de formato exige
migração, uma versão nova de ``SCHEMA_VERSION`` ou de ``backup.VERSION`` e um caminho de volta
escrito nas notas da versão. Não troque só o valor esperado.

As chaves e os tokens são a exceção: a v0.3 os leva para chaves.sqlite3, que a antiga não lê. Quem
voltar a ela os informa de novo (ver tests/test_credenciais.py).
"""

from __future__ import annotations

import json
import tomllib
import zipfile
from pathlib import Path

from featherbox import __version__
from featherbox.core.db import SCHEMA_VERSION
from featherbox.services import backup
from featherbox.services.backup import BackupManager
from featherbox.tools.cofre_senhas.logic import Entry, KdfParams, Vault
from featherbox.tools.tech_translator import glossary

CHANGED = (
    "O formato dos dados mudou. Isso exige migração e um caminho de volta para a versão anterior: "
    "veja o começo de tests/test_atualizacao.py."
)
OLD_BACKUP = Path(__file__).parent / "dados" / "backup-v01.zip"
OLD_PASSWORD = "senha fictícia de teste"
MINIMUM = KdfParams(memory_kib=65_536, iterations=3, lanes=4)
# (tabela, coluna, tipo, aceita vazio, faz parte da chave), como a v0.1 criou
TABLES = [
    ("artifacts", "id", "VARCHAR", False, True),
    ("artifacts", "tool_id", "VARCHAR", False, False),
    ("artifacts", "details", "VARCHAR", False, False),
    ("artifacts", "status", "VARCHAR", False, False),
    ("artifacts", "size", "BIGINT", False, False),
    ("artifacts", "created_at", "DOUBLE", False, False),
    ("config", "key", "VARCHAR", False, True),
    ("config", "value", "VARCHAR", False, False),
    ("config", "updated_at", "TIMESTAMP", False, False),
    ("embeddings", "owner", "VARCHAR", False, True),
    ("embeddings", "item_id", "VARCHAR", False, True),
    ("embeddings", "model", "VARCHAR", False, True),
    ("embeddings", "vector", "FLOAT[]", False, False),
    ("meta", "key", "VARCHAR", False, True),
    ("meta", "value", "VARCHAR", False, False),
    ("tool_data", "tool_id", "VARCHAR", False, True),
    ("tool_data", "collection", "VARCHAR", False, True),
    ("tool_data", "item_id", "VARCHAR", False, True),
    ("tool_data", "payload", "VARCHAR", False, False),
    ("tool_data", "created_at", "DOUBLE", False, False),
    ("tool_data", "updated_at", "DOUBLE", False, False),
]


def _records(services) -> dict:
    rows = services.db.execute("SELECT * FROM tool_data")
    return {row[:3]: (services.cipher.decrypt(row[3]), *row[4:]) for row in rows}


def test_tables_are_the_ones_of_the_first_version(services):
    found = []
    for (table,) in services.db.execute("SELECT table_name FROM duckdb_tables() ORDER BY 1"):
        for _, name, kind, required, _, key in services.db.execute(f"PRAGMA table_info('{table}')"):
            found.append((table, name, kind, not required, bool(key)))
    assert found == TABLES, CHANGED
    assert services.db.execute("SELECT * FROM meta") == [("schema_version", "1")], CHANGED


def test_versions_of_the_formats():
    assert (SCHEMA_VERSION, backup.VERSION) == (1, 1), CHANGED
    assert backup.FORMAT == "featherbox-backup", CHANGED


def test_version_is_the_same_everywhere_and_newer_than_the_old_backup():
    project = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text("utf-8"))
    assert project["project"]["version"] == __version__
    with zipfile.ZipFile(OLD_BACKUP) as archive:
        old = json.loads(archive.read("manifest.json"))["app_version"]
    # O teste abaixo restaura esse arquivo: a versão do app não impede a restauração.
    assert [int(n) for n in __version__.split(".")] > [int(n) for n in old.split(".")]


def test_old_records_survive_the_new_tools_and_another_backup(make_services):
    first = make_services("primeiro")
    manager = BackupManager(first)
    manager.restore(OLD_BACKUP.read_bytes(), OLD_PASSWORD)
    old = _records(first)
    assert old

    vault = Vault(first.tool_context("cofre_senhas").data, params=MINIMUM)
    vault.create("mestra-ficticia-123")
    vault.add(Entry(id="", title="Banco Inventado", password="S3nh@"))
    glossary.store(first.tool_context("tech_translator").data, [glossary.Term("fila", "queue")])
    everything = _records(first)

    second = make_services("segundo")
    BackupManager(second).restore(manager.export(), OLD_PASSWORD)
    found = _records(second)
    assert found == everything
    assert {key: found[key] for key in old} == old
    vault = Vault(second.tool_context("cofre_senhas").data)
    vault.unlock("mestra-ficticia-123")
    assert [entry.password for entry in vault.entries()] == ["S3nh@"]
