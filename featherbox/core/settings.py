"""Configurações do usuário, guardadas na tabela config do DuckDB.

Dois espaços de nomes:
- setting.*: preferências visíveis na tela de Configurações (entram no backup);
- state.*:  estado interno deste computador (sessão, ID do arquivo no Drive etc.).

Os segredos ficam em chaves.sqlite3 (NUNCA entram no backup). Um secret.* aqui é de uma versão
antiga e ainda não foi levado para lá.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any, Literal

from loguru import logger
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from featherbox.core.credentials import LEGACY, CredentialError, CredentialStore
from featherbox.core.crypto import Cipher, CryptoError
from featherbox.core.db import Database
from featherbox.core.events import Event


class AppSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ping_interval_minutes: int = Field(10, ge=1, le=1440)
    trash_retention_days: int = Field(7, ge=1, le=365)
    login_enabled: bool = True
    sidebar_expanded: bool = True
    theme_style: Literal["fluent", "material"] = "fluent"
    theme_mode: Literal["dark", "light"] = "dark"


class SettingsService:
    def __init__(self, db: Database, cipher: Cipher, credentials: CredentialStore) -> None:
        self._db = db
        self._cipher = cipher
        self._credentials = credentials
        self.changed = Event()  # emit(set_de_chaves_alteradas)
        self._values = self._load()

    @property
    def values(self) -> AppSettings:
        return self._values

    def reload(self) -> None:
        before = self._values.model_dump()
        self._values = self._load()
        keys = {k for k, v in self._values.model_dump().items() if before[k] != v}
        if keys:
            self.changed.emit(keys)

    def _load(self) -> AppSettings:
        stored: dict[str, Any] = {}
        for key, value in self._db.execute(
            "SELECT key, value FROM config WHERE key LIKE 'setting.%'"
        ):
            name = key.removeprefix("setting.")
            if name in AppSettings.model_fields:
                stored[name] = json.loads(value)
        valid: dict[str, Any] = {}
        for name, value in stored.items():
            try:
                AppSettings(**{name: value})
            except ValidationError:
                logger.warning("Configuração inválida ignorada: {}", name)
            else:
                valid[name] = value
        return AppSettings(**valid)

    def update(self, **changes: Any) -> set[str]:
        """Valida, grava e notifica. Levanta pydantic.ValidationError se algo for inválido."""
        current = self._values.model_dump()
        updated = AppSettings(**{**current, **changes})
        keys = {k for k, v in updated.model_dump().items() if current[k] != v}
        if not keys:
            return set()
        with self._db.transaction():
            for name in keys:
                self._write(f"setting.{name}", json.dumps(getattr(updated, name)))
        self._values = updated
        self.changed.emit(keys)
        return keys

    # -- segredos -----------------------------------------------------------
    def get_secret(self, name: str) -> str | None:
        pending = self._read(LEGACY + name)
        if pending is not None:  # a migração não pôde ser feita nesta abertura
            try:
                return self._cipher.decrypt(pending)
            except (CryptoError, ValueError):
                logger.warning("Segredo antigo ilegível com a chave atual: {}", name)
        try:
            return self._credentials.get(name)
        except CredentialError as error:
            logger.warning("Segredo indisponível ({}): {}", name, error)
            return None

    def set_secret(self, name: str, value: str | None) -> None:
        """Levanta CredentialError, com a mensagem para mostrar, se não der para gravar."""
        self._credentials.put(name, value or "")
        self._delete(LEGACY + name)  # senão o valor antigo venceria na próxima abertura

    def set_secrets(self, values: Mapping[str, str]) -> None:
        """Grava todos ou nenhum: serve ao que só funciona junto, como o cliente do Google."""
        self._credentials.put_all(values)
        for name in values:
            self._delete(LEGACY + name)

    # -- estado interno -----------------------------------------------------
    def get_state(self, name: str, default: Any = None) -> Any:
        raw = self._read(f"state.{name}")
        return default if raw is None else json.loads(raw)

    def set_state(self, name: str, value: Any) -> None:
        if value is None:
            self._delete(f"state.{name}")
        else:
            self._write(f"state.{name}", json.dumps(value))

    # -- baixo nível --------------------------------------------------------
    def _read(self, key: str) -> str | None:
        rows = self._db.execute("SELECT value FROM config WHERE key = ?", [key])
        return rows[0][0] if rows else None

    def _write(self, key: str, value: str) -> None:
        self._db.execute(
            "INSERT INTO config (key, value, updated_at) VALUES (?, ?, now()::TIMESTAMP) "
            "ON CONFLICT (key) DO UPDATE SET value = excluded.value, "
            "updated_at = excluded.updated_at",
            [key, value],
        )

    def _delete(self, key: str) -> None:
        self._db.execute("DELETE FROM config WHERE key = ?", [key])
