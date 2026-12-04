"""Banco DuckDB embarcado. Todo acesso passa por uma trava (a conexão é compartilhada)."""

from __future__ import annotations

import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import duckdb
from loguru import logger

from featherbox.core.paths import PACKAGE_DIR

SCHEMA_VERSION = 1

_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS meta (key VARCHAR PRIMARY KEY, value VARCHAR NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS config (
        key VARCHAR PRIMARY KEY,
        value VARCHAR NOT NULL,
        updated_at TIMESTAMP NOT NULL DEFAULT current_timestamp
    )""",
    """CREATE TABLE IF NOT EXISTS tool_data (
        tool_id VARCHAR NOT NULL,
        collection VARCHAR NOT NULL,
        item_id VARCHAR NOT NULL,
        payload VARCHAR NOT NULL,
        created_at DOUBLE NOT NULL,
        updated_at DOUBLE NOT NULL,
        PRIMARY KEY (tool_id, collection, item_id)
    )""",
    """CREATE TABLE IF NOT EXISTS artifacts (
        id VARCHAR PRIMARY KEY,
        tool_id VARCHAR NOT NULL,
        details VARCHAR NOT NULL,
        status VARCHAR NOT NULL,
        size BIGINT NOT NULL,
        created_at DOUBLE NOT NULL
    )""",
    # Vetores da busca inteligente (só texto público dos manifestos; ver smart_search).
    """CREATE TABLE IF NOT EXISTS embeddings (
        owner VARCHAR NOT NULL,
        item_id VARCHAR NOT NULL,
        model VARCHAR NOT NULL,
        vector FLOAT[] NOT NULL,
        PRIMARY KEY (owner, item_id, model)
    )""",
]

VSS_FILENAME = "vss.duckdb_extension"


def bundled_vss_path() -> Path | None:
    """Extensão vss baixada no build por scripts/baixar_vss.py (nunca baixada em execução)."""
    base = PACKAGE_DIR.parent / "vendor" / "duckdb_extensions"
    if not base.exists():
        base = PACKAGE_DIR / "vendor" / "duckdb_extensions"
    version = f"v{duckdb.__version__}"
    matches = sorted(base.glob(f"{version}/*/{VSS_FILENAME}"))
    return matches[0] if matches else None


class Database:
    def __init__(self, path: Path | str, extensions_dir: Path | None = None) -> None:
        config: dict[str, Any] = {
            "threads": 1,
            "memory_limit": "128MB",
            "autoinstall_known_extensions": False,
            "autoload_known_extensions": False,
        }
        if extensions_dir is not None:
            config["extension_directory"] = str(extensions_dir)
        self.path = str(path)
        self._lock = threading.RLock()
        self._conn = duckdb.connect(self.path, config=config)
        self._vss_loaded = False
        self._migrate()

    def _migrate(self) -> None:
        with self.transaction():
            for statement in _SCHEMA:
                self.execute(statement)
            self.execute(
                "INSERT INTO meta VALUES ('schema_version', ?) ON CONFLICT (key) DO NOTHING",
                [str(SCHEMA_VERSION)],
            )

    def execute(self, sql: str, params: Sequence[Any] | None = None) -> list[tuple]:
        with self._lock:
            if self._conn is None:
                raise RuntimeError("Banco de dados já foi fechado")
            return self._conn.execute(sql, list(params or [])).fetchall()

    @contextmanager
    def transaction(self) -> Iterator[Database]:
        with self._lock:
            self.execute("BEGIN TRANSACTION")
            try:
                yield self
            except BaseException:
                self.execute("ROLLBACK")
                raise
            else:
                self.execute("COMMIT")

    def load_vss(self) -> bool:
        """Carrega a extensão vss (índice HNSW) sob demanda. Retorna False se indisponível.

        Sem ela, use list_cosine_similarity do próprio DuckDB, suficiente para poucos milhares
        de itens.
        """
        if self._vss_loaded:
            return True
        path = bundled_vss_path()
        if path is None:
            return False
        try:
            location = path.as_posix().replace("'", "''")
            self.execute(f"LOAD '{location}'")
        except duckdb.Error as error:
            logger.warning("Extensão vss indisponível: {}", error)
            return False
        self._vss_loaded = True
        return True

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None
