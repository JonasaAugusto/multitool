"""Staging e Lixeira: nada que o app gera é persistente até o usuário salvar.

Ciclo de vida de um artefato:
    gerado (status "pendente", em %LOCALAPPDATA%/Featherbox/staging/<id>/)
      -> salvar/restaurar: copiado para o destino escolhido; a cópia interna é apagada
      -> descartar / expirar pelo prazo de retenção: apagado de vez
"""

from __future__ import annotations

import contextlib
import json
import re
import shutil
import tempfile
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from loguru import logger

from featherbox.core.crypto import Cipher, CryptoError
from featherbox.core.db import Database
from featherbox.core.events import Event
from featherbox_kit.files import FileError, flush_to_disk, saving_to

PENDING = "pendente"
SAVED = "salvo"
_ORPHAN_GRACE_SECONDS = 3600
# Nomes que o próprio app cria. A limpeza automática não toca em mais nada: a pasta de dados pode
# ser redirecionada (FEATHERBOX_DATA_DIR) para um lugar que já tenha "tmp" ou "staging".
_ARTIFACT_FOLDER = re.compile(r"[0-9a-f]{32}")
_TEMP_PREFIX = "fb-"
_TEMP_FOLDER = re.compile(rf"{_TEMP_PREFIX}[a-z0-9_]+-[a-z0-9_]{{8}}")
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10))} | {
    f"lpt{i}" for i in range(1, 10)
}


class StagingError(FileError):
    pass


@dataclass(frozen=True)
class Artifact:
    id: str
    tool_id: str
    name: str
    path: Path
    size: int
    created_at: float
    status: str = PENDING

    @property
    def is_pending(self) -> bool:
        return self.status == PENDING


def safe_filename(name: str, fallback: str = "arquivo") -> str:
    name = Path(str(name).replace("\\", "/")).name
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    if not name:
        return fallback
    stem, suffix = Path(name).stem, Path(name).suffix
    if stem.lower() in _RESERVED:
        stem = f"_{stem}"
    return stem[: 150 - len(suffix[:20])] + suffix[:20]


class TrashService:
    def __init__(self, db: Database, cipher: Cipher, staging_dir: Path, temp_dir: Path) -> None:
        self._db = db
        self._cipher = cipher
        self.staging_dir = Path(staging_dir)
        self.temp_root = Path(temp_dir)
        self.staging_dir.mkdir(parents=True, exist_ok=True)
        self.temp_root.mkdir(parents=True, exist_ok=True)
        self.changed = Event()  # emit()

    # -- criação ------------------------------------------------------------
    def create(self, tool_id: str, filename: str, data: bytes) -> Artifact:
        with self.writing(tool_id, filename) as path:
            path.write_bytes(data)
        return self.get(path.parent.name)

    @contextmanager
    def writing(self, tool_id: str, filename: str) -> Iterator[Path]:
        """Entrega um caminho no staging; o artefato é registrado se o bloco terminar bem."""
        artifact_id = uuid.uuid4().hex
        folder = self.staging_dir / artifact_id
        folder.mkdir(parents=True)
        path = folder / safe_filename(filename)
        try:
            yield path
            if not path.is_file():
                raise StagingError("A ferramenta não gerou o arquivo esperado")
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        self._insert(artifact_id, tool_id, path)

    def adopt(self, tool_id: str, source: Path, filename: str | None = None) -> Artifact:
        """Move um arquivo intermediário (ex.: saída de um subprocesso) para o staging."""
        source = Path(source)
        with self.writing(tool_id, filename or source.name) as path:
            shutil.move(source, path)
        return self.get(path.parent.name)

    @contextmanager
    def temp_dir(self, tool_id: str) -> Iterator[Path]:
        """Pasta para intermediários de processamento, apagada ao sair do bloco."""
        self.temp_root.mkdir(parents=True, exist_ok=True)
        folder = Path(tempfile.mkdtemp(prefix=f"{_TEMP_PREFIX}{tool_id}-", dir=self.temp_root))
        try:
            yield folder
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def _insert(self, artifact_id: str, tool_id: str, path: Path) -> None:
        details = self._cipher.encrypt(json.dumps({"name": path.name}))
        self._db.execute(
            "INSERT INTO artifacts VALUES (?, ?, ?, ?, ?, ?)",
            [artifact_id, tool_id, details, PENDING, path.stat().st_size, time.time()],
        )
        self.changed.emit()

    # -- consulta -----------------------------------------------------------
    def get(self, artifact_id: str) -> Artifact:
        rows = self._db.execute("SELECT * FROM artifacts WHERE id = ?", [artifact_id])
        if not rows:
            raise StagingError("Arquivo não encontrado na Lixeira")
        return self._artifact(rows[0])

    def list_pending(self, tool_id: str | None = None) -> list[Artifact]:
        sql = "SELECT * FROM artifacts WHERE status = ?"
        params: list = [PENDING]
        if tool_id:
            sql += " AND tool_id = ?"
            params.append(tool_id)
        rows = self._db.execute(sql + " ORDER BY created_at DESC", params)
        return [self._artifact(row) for row in rows]

    def count_pending(self) -> int:
        return self._db.execute("SELECT count(*) FROM artifacts WHERE status = ?", [PENDING])[0][0]

    def _artifact(self, row: tuple) -> Artifact:
        artifact_id, tool_id, encrypted, status, size, created_at = row
        try:
            details = json.loads(self._cipher.decrypt(encrypted))
        except (CryptoError, ValueError):
            details = {"name": "ilegivel"}
        if status == SAVED and details.get("saved_path"):
            path = Path(details["saved_path"])
        else:
            path = self.staging_dir / artifact_id / details["name"]
        return Artifact(artifact_id, tool_id, details["name"], path, size, created_at, status)

    # -- promoção e descarte ------------------------------------------------
    def save_to(self, artifact_id: str, destination: Path | str) -> Path:
        """Promove a salvo: copia para o destino escolhido e libera o staging."""
        artifact = self.get(artifact_id)
        destination = Path(destination)
        if destination.resolve().is_relative_to(self.staging_dir.resolve()):
            raise StagingError("Escolha um destino fora da área temporária do app")
        if not artifact.path.is_file():
            raise StagingError("O arquivo não existe mais")
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.resolve() != artifact.path.resolve():
            # A cópia interna é apagada em seguida: a nova precisa estar inteira, e no disco.
            with saving_to(destination, replace=True) as partial:
                shutil.copy2(artifact.path, partial)
                with contextlib.suppress(PermissionError):  # original só leitura
                    flush_to_disk(partial)
        if artifact.is_pending:
            details = self._cipher.encrypt(
                json.dumps({"name": artifact.name, "saved_path": str(destination)})
            )
            self._db.execute(
                "UPDATE artifacts SET status = ?, details = ? WHERE id = ?",
                [SAVED, details, artifact_id],
            )
            shutil.rmtree(self.staging_dir / artifact_id, ignore_errors=True)
            self.changed.emit()
        return destination

    def discard(self, artifact_id: str) -> None:
        """Exclui definitivamente a cópia interna (nunca apaga um arquivo já salvo)."""
        self._remove(artifact_id)
        self.changed.emit()

    def empty(self) -> int:
        pending = self.list_pending()
        for artifact in pending:
            self._remove(artifact.id)
        if pending:
            self.changed.emit()
        return len(pending)

    def cleanup(self, retention_days: int, now: float | None = None) -> int:
        """Remove o que passou do prazo (pendentes e registros de já salvos) e pastas órfãs."""
        now = time.time() if now is None else now
        limit = now - retention_days * 86400
        expired = self._db.execute("SELECT id FROM artifacts WHERE created_at < ?", [limit])
        for (artifact_id,) in expired:
            self._remove(artifact_id)
        known = {row[0] for row in self._db.execute("SELECT id FROM artifacts")}
        for folder in self.staging_dir.iterdir():
            if (
                _ARTIFACT_FOLDER.fullmatch(folder.name)
                and folder.name not in known
                and folder.is_dir()
                and now - folder.stat().st_mtime > _ORPHAN_GRACE_SECONDS
            ):
                shutil.rmtree(folder, ignore_errors=True)
        for artifact in self.list_pending():
            # Pela pasta, e não pelo nome: um nome ilegível não quer dizer que o arquivo sumiu.
            folder = self.staging_dir / artifact.id
            if not (folder.is_dir() and any(folder.iterdir())):
                self._remove(artifact.id)
        if expired:
            logger.info("Limpeza da Lixeira: {} item(ns) removido(s)", len(expired))
            self.changed.emit()
        return len(expired)

    def purge_temp(self) -> None:
        """Chamado na inicialização: sobras de execuções interrompidas."""
        for entry in self.temp_root.iterdir():
            if _TEMP_FOLDER.fullmatch(entry.name) and entry.is_dir():
                shutil.rmtree(entry, ignore_errors=True)

    def _remove(self, artifact_id: str) -> None:
        folder = self.staging_dir / artifact_id
        shutil.rmtree(folder, ignore_errors=True)
        if folder.exists():
            logger.warning("Arquivo em uso; será removido numa próxima limpeza")
            return
        self._db.execute("DELETE FROM artifacts WHERE id = ?", [artifact_id])
