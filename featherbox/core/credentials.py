"""Chaves e tokens do usuário, num SQLite próprio (chaves.sqlite3) e fora do backup.

O valor e o nome livre ficam cifrados e autenticados com uma chave derivada da chave de dados. O
identificador e o serviço ficam legíveis, mas entram na autenticação: trocar o conteúdo de duas
linhas é detectado. O arquivo só é criado quando há algo para guardar.

A v0.1 guardava os segredos no DuckDB (``secret.*``); ``migrate`` os traz para cá.
"""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import threading
import time
import uuid
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

from cryptography.exceptions import InvalidTag
from loguru import logger

from featherbox.core.crypto import Cipher, CryptoError
from featherbox.core.db import Database

FORMAT = 1
OTHER = "outra"
LEGACY = "secret."  # prefixo na tabela config do DuckDB
_LABEL = b"featherbox-credenciais-v1"
_NONCE = 12
_WAIT = 5.0  # segundos à espera de outra instância que esteja gravando
_TABLE = """CREATE TABLE IF NOT EXISTS credentials (
    id TEXT NOT NULL PRIMARY KEY,
    service TEXT NOT NULL,
    value BLOB NOT NULL,
    updated_at REAL NOT NULL
) WITHOUT ROWID"""

_DAMAGED = "O arquivo de chaves e tokens está danificado. Nada foi apagado."
_NEWER = "O arquivo de chaves e tokens é de uma versão mais nova do Featherbox. Atualize o app."
_BUSY = "Outro programa está usando o arquivo de chaves e tokens. Tente de novo."
_REFUSED = "Não foi possível usar o arquivo de chaves e tokens. Confira o espaço e as permissões."
_UNREADABLE = "Esta credencial não pode ser lida neste computador. Informe-a de novo."


class CredentialError(Exception):
    """Mensagem segura para mostrar ao usuário; nunca traz o valor."""


@dataclass(frozen=True)
class Service:
    id: str
    name: str
    secret: bool  # se a tela esconde o valor
    env: str  # variável de ambiente ou nome no .env; vazio se não houver
    used_by: str  # quem usa no app; vazio se fica só guardada


SERVICES = (
    Service("deepseek_api_key", "DeepSeek", True, "DEEPSEEK_API_KEY", "ferramentas com IA"),
    Service("openai_api_key", "OpenAI", True, "OPENAI_API_KEY", ""),
    Service("anthropic_api_key", "Anthropic", True, "ANTHROPIC_API_KEY", ""),
    Service("gemini_api_key", "Google Gemini", True, "GEMINI_API_KEY", ""),
    Service("openrouter_api_key", "OpenRouter", True, "OPENROUTER_API_KEY", ""),
    Service("google_client_id", "ID do cliente Google", False, "GOOGLE_CLIENT_ID", "backup"),
    Service(
        "google_client_secret", "Segredo do cliente Google", True, "GOOGLE_CLIENT_SECRET", "backup"
    ),
    Service("google_token", "Conta Google", True, "", "backup"),
    Service("backup_key", "Senha de recuperação do backup", True, "", "backup"),
)


@dataclass(frozen=True)
class Credential:
    """O que a tela lista. O valor só sai por ``CredentialStore.get``."""

    id: str
    service: str
    label: str
    updated_at: float
    readable: bool = True


class CredentialStore:
    def __init__(self, path: Path, cipher: Cipher) -> None:
        self.path = Path(path)
        self._cipher = cipher
        self._sealer = cipher.derived(_LABEL)
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        self._ready = False  # a tabela já existe
        self._problem = ""  # defeito do arquivo, que tentar de novo não resolve
        self._closed = False

    # -- estado -------------------------------------------------------------
    @property
    def problem(self) -> str:
        """Por que o arquivo não pode ser usado agora; vazio se puder."""
        try:
            with self._using() as conn:
                if conn is not None:
                    conn.execute("SELECT count(*) FROM credentials").fetchone()
        except CredentialError as error:
            return str(error)
        return ""

    @property
    def available(self) -> bool:
        return not self.problem

    @property
    def replaceable(self) -> bool:
        """Se ``start_over`` é uma saída: arquivo inutilizável ou sem nenhuma linha legível."""
        return bool(self.problem and self._problem) or self.opens() is False

    def opens(self) -> bool | None:
        """Se a chave de dados abre alguma linha; None se não há linha que responda."""
        try:
            with self._using() as conn:
                rows = _rows(conn)
        except CredentialError:
            return None
        return any(self._readable(row) for row in rows) if rows else None

    # -- leitura ------------------------------------------------------------
    def get(self, id: str) -> str | None:
        with self._using() as conn:
            row = _row(conn, id)
        return None if row is None else self._unseal(row)["value"]

    def items(self) -> list[Credential]:
        """Sem os valores. Uma linha ilegível aparece com ``readable`` falso e sem nome."""
        with self._using() as conn:
            rows = _rows(conn)
        found = []
        for row in rows:
            readable = self._readable(row)
            label = self._unseal(row)["label"] if readable else ""
            found.append(Credential(row[0], row[1], label, row[3], readable))
        return found

    # -- gravação -----------------------------------------------------------
    def put(self, id: str, value: str, label: str = "") -> None:
        """Grava ou troca; valor vazio apaga. Sem ``label``, o nome que já existe continua."""
        if value:
            self._write({id: value}, label)
        else:
            self.delete(id)

    def put_all(self, values: Mapping[str, str]) -> None:
        """Grava todos ou nenhum."""
        self._write(values, "")

    def add_other(self, label: str, value: str) -> str:
        if not label.strip() or not value:
            raise CredentialError("Informe o nome e o valor.")
        id = f"{OTHER}:{uuid.uuid4()}"
        self.put(id, value, label.strip())
        return id

    def delete(self, id: str) -> None:
        with self._using() as conn:
            if conn is not None:
                conn.execute("DELETE FROM credentials WHERE id = ?", [id])

    def start_over(self) -> Path:
        """Guarda o arquivo que não serve com outro nome, cria um vazio e devolve o nome novo.

        Só a pedido da pessoa. Recusa um arquivo bom ou apenas ocupado por outro programa.
        """
        with self._lock:
            if not self.replaceable:
                raise CredentialError(
                    self.problem or "O arquivo de chaves e tokens está bom; nada foi mudado."
                )
            self._disconnect()
            stamp = f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
            kept = self.path.with_name(f"{self.path.stem}-anterior-{stamp}{self.path.suffix}")
            try:
                os.rename(self.path, kept)
                # Um journal esquecido seria aplicado sobre o arquivo novo.
                for suffix in ("-journal", "-wal", "-shm"):
                    with contextlib.suppress(FileNotFoundError):
                        os.rename(f"{self.path}{suffix}", f"{kept}{suffix}")
            except OSError:
                raise CredentialError(_REFUSED) from None
            self._problem = ""
            self._write({}, "")
            return kept

    def close(self) -> None:
        with self._lock:
            self._disconnect()
            self._closed = True

    # -- cifra --------------------------------------------------------------
    def _seal(self, id: str, service: str, label: str, value: str) -> bytes:
        nonce = os.urandom(_NONCE)
        text = json.dumps({"label": label, "value": value}).encode("ascii")
        return nonce + self._sealer.encrypt(nonce, text, _bound(id, service))

    def _unseal(self, row: tuple) -> dict[str, str]:
        id, service, sealed, _ = row
        try:
            text = self._sealer.decrypt(sealed[:_NONCE], sealed[_NONCE:], _bound(id, service))
        except (InvalidTag, ValueError, TypeError, AttributeError):
            raise CredentialError(_UNREADABLE) from None
        return json.loads(text)

    def _readable(self, row: tuple) -> bool:
        try:
            self._unseal(row)
        except CredentialError:
            return False
        return True

    # -- arquivo ------------------------------------------------------------
    def _write(self, values: Mapping[str, str], label: str) -> None:
        if any("\0" in id for id in values):
            raise CredentialError("Identificador inválido.")
        with self._using(create=True) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(_TABLE)
            conn.execute(f"PRAGMA user_version = {FORMAT}")
            for id, value in values.items():
                name = label
                row = _row(conn, id)
                if not name and row is not None and self._readable(row):
                    name = self._unseal(row)["label"]
                service = OTHER if id.startswith(f"{OTHER}:") else id
                conn.execute(
                    "INSERT INTO credentials (id, service, value, updated_at) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT (id) DO UPDATE SET service = excluded.service, "
                    "value = excluded.value, updated_at = excluded.updated_at",
                    [id, service, self._seal(id, service, name, value), time.time()],
                )
            conn.execute("COMMIT")
            self._ready = True

    @contextlib.contextmanager
    def _using(self, *, create: bool = False) -> Iterator[sqlite3.Connection | None]:
        """Conexão com a trava. None se ainda não há nada guardado (nunca com ``create``)."""
        with self._lock:
            if self._closed:
                raise CredentialError("O arquivo de chaves e tokens já foi fechado.")
            if self._problem:
                raise CredentialError(self._problem)
            try:
                if self._conn is None and (create or self.path.exists()):
                    self._connect()
                elif self._conn is not None and not self._ready:
                    self._inspect(self._conn)  # outra instância pode ter criado a tabela
                yield self._conn if self._ready or create else None
            except sqlite3.Error as error:
                raise self._explain(error) from None
            finally:
                if self._conn is not None and self._conn.in_transaction:
                    with contextlib.suppress(sqlite3.Error):
                        self._conn.execute("ROLLBACK")

    def _connect(self) -> None:
        conn = sqlite3.connect(
            self.path, timeout=_WAIT, isolation_level=None, check_same_thread=False
        )
        # Texto adulterado vira só uma linha ilegível, sem derrubar a lista inteira.
        conn.text_factory = lambda data: data.decode("utf-8", "replace")
        try:
            conn.execute("PRAGMA trusted_schema = OFF")
            conn.execute("PRAGMA temp_store = MEMORY")
            conn.execute("PRAGMA synchronous = FULL")
            self._inspect(conn)
            conn.execute("PRAGMA secure_delete = ON")
            conn.execute("PRAGMA journal_mode = DELETE")
        except BaseException:
            conn.close()
            raise
        self._conn = conn

    def _inspect(self, conn: sqlite3.Connection) -> None:
        """Recusa, sem mudar nada, um arquivo danificado, alheio ou de versão mais nova."""
        # Numa leitura só: outra instância pode criar a tabela entre um comando e outro.
        conn.execute("BEGIN")
        try:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            objects = conn.execute("SELECT type, name FROM sqlite_master").fetchall()
            if version > FORMAT:
                self._problem = _NEWER
            elif version == 0 and not objects:
                self._ready = False
                return
            elif version != FORMAT or objects != [("table", "credentials")]:
                self._problem = _DAMAGED
            elif conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                self._problem = _DAMAGED
            else:
                try:
                    _row(conn, "")
                except sqlite3.OperationalError as error:
                    if _code(error) != sqlite3.SQLITE_ERROR:
                        raise
                    self._problem = _DAMAGED  # faltam colunas
        finally:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
        if self._problem:
            raise CredentialError(self._problem)
        self._ready = True

    def _explain(self, error: sqlite3.Error) -> CredentialError:
        code = _code(error)
        logger.warning("Arquivo de chaves e tokens indisponível (SQLite {})", code)
        if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            return CredentialError(_BUSY)
        if code in (sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_CORRUPT):
            self._problem = _DAMAGED
            return CredentialError(_DAMAGED)
        return CredentialError(_REFUSED)

    def _disconnect(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None
        self._ready = False


def migrate(db: Database, cipher: Cipher, store: CredentialStore) -> int:
    """Traz os segredos do DuckDB e devolve quantos vieram.

    Só apaga de lá depois de reler do arquivo novo: uma queda em qualquer ponto deixa cada segredo
    em pelo menos um dos dois, e a próxima abertura termina o trabalho. O que está no DuckDB vence,
    porque só uma versão antiga do app grava lá.
    """
    found: dict[str, tuple[str, str]] = {}  # nome: (como está gravado, valor)
    rows = db.execute("SELECT key, value FROM config WHERE starts_with(key, ?)", [LEGACY])
    for key, token in rows:
        with contextlib.suppress(CryptoError, ValueError):
            if value := cipher.decrypt(token):
                found[key.removeprefix(LEGACY)] = (token, value)
    if len(found) < len(rows):
        logger.warning("Credenciais antigas ilegíveis, mantidas: {}", len(rows) - len(found))
    if not found:
        return 0
    store.put_all({name: value for name, (_, value) in found.items()})
    copy = CredentialStore(store.path, cipher)
    try:
        if any(copy.get(name) != value for name, (_, value) in found.items()):
            raise CredentialError(_REFUSED)
    finally:
        copy.close()
    with db.transaction():
        for name, (token, _) in found.items():
            db.execute("DELETE FROM config WHERE key = ? AND value = ?", [LEGACY + name, token])
    logger.info("Credenciais levadas para o arquivo próprio: {}", len(found))
    db.execute("CHECKPOINT")
    return len(found)


def _bound(id: str, service: str) -> bytes:
    return b"\0".join((str(FORMAT).encode(), id.encode("utf-8"), service.encode("utf-8")))


def _code(error: sqlite3.Error) -> int:
    return getattr(error, "sqlite_errorcode", 0) & 0xFF  # sem o detalhe do código estendido


def _row(conn: sqlite3.Connection | None, id: str) -> tuple | None:
    if conn is None:
        return None
    query = "SELECT id, service, value, CAST(updated_at AS REAL) FROM credentials WHERE id = ?"
    return conn.execute(query, [id]).fetchone()


def _rows(conn: sqlite3.Connection | None) -> list[tuple]:
    if conn is None:
        return []
    query = "SELECT id, service, value, CAST(updated_at AS REAL) FROM credentials ORDER BY 4, id"
    return conn.execute(query).fetchall()
