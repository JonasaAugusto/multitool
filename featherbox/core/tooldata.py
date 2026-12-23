"""Dados persistentes de uma ferramenta: valores simples e coleções de registros.

Todo payload é cifrado em repouso e entra no backup. Não crie tabelas próprias.
"""

from __future__ import annotations

import contextlib
import json
import threading
import time
import uuid
from collections.abc import Iterator
from typing import Any

from loguru import logger

from featherbox.core.crypto import Cipher, CryptoError
from featherbox.core.db import Database

_KV = "_kv"


class ToolData:
    def __init__(self, db: Database, cipher: Cipher, tool_id: str) -> None:
        self._db = db
        self._cipher = cipher
        self.tool_id = tool_id
        self._owner: int | None = None  # a thread que está em uma transação

    # -- chave/valor --------------------------------------------------------
    def get(self, key: str, default: Any = None) -> Any:
        found = self.item(_KV, key)
        return default if found is None else found

    def set(self, key: str, value: Any) -> None:
        self.put(_KV, key, value)

    def delete(self, key: str) -> None:
        self.remove(_KV, key)

    # -- coleções -----------------------------------------------------------
    def add(self, collection: str, value: Any) -> str:
        item_id = uuid.uuid4().hex
        self.put(collection, item_id, value)
        return item_id

    def put(self, collection: str, item_id: str, value: Any) -> None:
        payload = self._cipher.encrypt(json.dumps(value, ensure_ascii=False))
        now = time.time()
        self._db.execute(
            "INSERT INTO tool_data VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (tool_id, collection, item_id) DO UPDATE SET "
            "payload = excluded.payload, updated_at = excluded.updated_at",
            [self.tool_id, collection, item_id, payload, now, now],
        )

    def item(self, collection: str, item_id: str) -> Any:
        rows = self._db.execute(
            "SELECT payload FROM tool_data WHERE tool_id=? AND collection=? AND item_id=?",
            [self.tool_id, collection, item_id],
        )
        return self._decode(rows[0][0]) if rows else None

    def items(self, collection: str) -> list[tuple[str, Any]]:
        rows = self._db.execute(
            "SELECT item_id, payload FROM tool_data WHERE tool_id=? AND collection=? "
            "ORDER BY created_at, item_id",
            [self.tool_id, collection],
        )
        decoded = ((item_id, self._decode(payload)) for item_id, payload in rows)
        return [(item_id, value) for item_id, value in decoded if value is not None]

    def remove(self, collection: str, item_id: str) -> None:
        self._db.execute(
            "DELETE FROM tool_data WHERE tool_id=? AND collection=? AND item_id=?",
            [self.tool_id, collection, item_id],
        )

    @contextlib.contextmanager
    def transaction(self) -> Iterator[None]:
        """Veja ``featherbox_kit.data.DataStore``. O banco já é de um programa só."""
        if self._owner == threading.get_ident():
            yield
            return
        with self._db.transaction():
            self._owner = threading.get_ident()
            try:
                yield
            finally:
                self._owner = None

    def _decode(self, payload: str) -> Any:
        try:
            return json.loads(self._cipher.decrypt(payload))
        except (CryptoError, ValueError):
            logger.warning("Registro ilegível ignorado na ferramenta {}", self.tool_id)
            return None
