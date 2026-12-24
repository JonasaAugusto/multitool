"""Backup portátil: um zip cifrado com a senha de recuperação do usuário.

Conteúdo do zip:
    manifest.json  formato, versão e parâmetros do scrypt (inclusive o sal)
    dados.enc      configurações e dados das ferramentas, cifrados (Fernet) com a chave
                   derivada da senha

Não entram: chave de dados local, chave da DeepSeek, tokens do Google, estado deste computador
e arquivos da Lixeira. Como nada é cifrado com a chave local, o backup abre em outro PC.
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import threading
import time
import zipfile
from functools import partial
from pathlib import Path
from typing import Any

from loguru import logger
from pydantic import ValidationError

from featherbox import __version__
from featherbox.core.context import AppServices
from featherbox.core.credentials import CredentialError
from featherbox.core.crypto import SCRYPT_N, SCRYPT_P, SCRYPT_R, Cipher, CryptoError, derive_key
from featherbox.core.events import Event
from featherbox.core.settings import AppSettings
from featherbox.core.threads import run_in_daemon
from featherbox.services.gdrive import GoogleDrive

FORMAT = "featherbox-backup"
VERSION = 1
MIN_PASSWORD = 10
MAX_SIZE = 100 * 1024 * 1024
MAX_FILE_SIZE = MAX_SIZE + 1024 * 1024  # o zip não comprime: é o conteúdo e os cabeçalhos
# O app grava sem compressão; um zip refeito à mão costuma usar deflate. Os demais métodos podem
# expandir muito além do tamanho declarado.
_COMPRESSION = (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
_CORRUPT = "Arquivo de backup corrompido."
_BATCH = 200  # registros por comando de gravação
_KEY = "backup_key"
_SALT = "backup.salt"
_N = "backup.scrypt_n"


class BackupError(Exception):
    """Mensagem segura para mostrar ao usuário."""


class WrongPasswordError(BackupError):
    pass


class PasswordNotKeptError(BackupError):
    """O backup foi restaurado; só a senha de recuperação não pôde ser guardada."""


class BackupManager:
    def __init__(self, services: AppServices, drive: GoogleDrive | None = None) -> None:
        self.app = services
        self.drive = drive or GoogleDrive(services)
        self._lock = threading.Lock()

    # -- senha --------------------------------------------------------------
    @property
    def has_password(self) -> bool:
        settings = self.app.settings
        return bool(settings.get_state(_SALT) and settings.get_secret(_KEY))

    def set_password(self, password: str, n: int = SCRYPT_N) -> None:
        """A senha não é guardada; só a chave derivada, cifrada com a chave local."""
        if len(password) < MIN_PASSWORD:
            raise BackupError(f"Use uma senha de pelo menos {MIN_PASSWORD} caracteres.")
        salt = os.urandom(16)
        try:
            self._remember(derive_key(password, salt, n=n), salt, n)
        except CredentialError as error:
            raise BackupError(f"A senha não foi guardada: {error}") from error

    def _remember(self, key: bytes, salt: bytes, n: int) -> None:
        self.app.settings.set_secret(_KEY, key.decode("ascii"))
        self.app.settings.set_state(_SALT, base64.b64encode(salt).decode("ascii"))
        self.app.settings.set_state(_N, n)

    # -- exportação ---------------------------------------------------------
    def export(self) -> bytes:
        if not self.has_password:
            raise BackupError("Defina a senha de recuperação antes de fazer backup.")
        key = self.app.settings.get_secret(_KEY).encode("ascii")
        manifest = {
            "format": FORMAT,
            "version": VERSION,
            "app_version": __version__,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "kdf": {
                "name": "scrypt",
                "n": self.app.settings.get_state(_N, SCRYPT_N),
                "r": SCRYPT_R,
                "p": SCRYPT_P,
                "salt": self.app.settings.get_state(_SALT),
            },
        }
        data = json.dumps(self._collect(), ensure_ascii=False).encode("utf-8")
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as archive:
            archive.writestr("manifest.json", json.dumps(manifest, indent=2))
            archive.writestr("dados.enc", Cipher(key).encrypt_bytes(data))
        return buffer.getvalue()

    def export_to(self, path: Path | str) -> Path:
        path = Path(path)
        data = self.export()
        partial = path.with_name(path.name + ".part")
        partial.write_bytes(data)
        os.replace(partial, path)
        return path

    def _collect(self) -> dict[str, Any]:
        rows = self.app.db.execute(
            "SELECT tool_id, collection, item_id, payload, created_at, updated_at "
            "FROM tool_data ORDER BY tool_id, collection, created_at, item_id"
        )
        records = []
        for tool_id, collection, item_id, payload, created, updated in rows:
            try:
                value = json.loads(self.app.cipher.decrypt(payload))
            except (CryptoError, ValueError):
                logger.warning("Registro ilegível fora do backup (ferramenta {})", tool_id)
                continue
            records.append([tool_id, collection, item_id, value, created, updated])
        return {"settings": self.app.settings.values.model_dump(), "tool_data": records}

    # -- restauração --------------------------------------------------------
    def restore(self, data: bytes, password: str) -> int:
        """Substitui configurações e dados das ferramentas. Retorna o número de registros.

        ``PasswordNotKeptError`` também significa restaurado: falta só guardar a senha.
        """
        manifest, encrypted = self._open(data)
        try:
            kdf = manifest["kdf"]
            n = int(kdf["n"])
            if kdf["name"] != "scrypt" or (kdf["r"], kdf["p"]) != (SCRYPT_R, SCRYPT_P):
                raise ValueError("kdf")
            if n not in {2**e for e in range(12, 19)}:
                raise ValueError("custo")
            salt = base64.b64decode(kdf["salt"], validate=True)
        except (KeyError, TypeError, ValueError, OverflowError) as error:
            raise BackupError("Backup com parâmetros inválidos.") from error
        key = derive_key(password, salt, n=n)
        try:
            payload = json.loads(Cipher(key).decrypt_bytes(encrypted))
        except CryptoError as error:
            raise WrongPasswordError("Senha de recuperação incorreta.") from error
        except (ValueError, RecursionError) as error:
            raise BackupError("Conteúdo do backup inválido.") from error
        records, settings = self._validate(payload)
        self._apply(records, settings)
        problem = None
        try:
            self._remember(key, salt, n)
        except CredentialError as error:  # os dados já foram trocados: as telas precisam saber
            problem = error
        self.drive.mark_restored(data)
        self.app.settings.reload()
        self.app.hub.data_restored.emit()
        if problem:
            raise PasswordNotKeptError(
                f"Backup restaurado ({len(records)} registro(s)). Só a senha de recuperação não "
                f"foi guardada: {problem} Depois de resolver, defina-a de novo para voltar a "
                "fazer backup com ela."
            ) from problem
        return len(records)

    def _open(self, data: bytes) -> tuple[dict, bytes]:
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                members = {i.filename: i for i in archive.infolist()}
                if set(members) != {"manifest.json", "dados.enc"}:
                    raise BackupError("Este arquivo não é um backup do Featherbox.")
                if sum(i.file_size for i in members.values()) > MAX_SIZE:
                    raise BackupError("Backup grande demais.")
                if any(
                    i.compress_type not in _COMPRESSION or i.flag_bits & 0x1
                    for i in members.values()
                ):
                    raise BackupError(_CORRUPT)
                manifest = json.loads(archive.read("manifest.json"))
                encrypted = archive.read("dados.enc")
        except BackupError:
            raise
        except Exception as error:  # um zip adulterado provoca erros de tipos muito variados
            raise BackupError(_CORRUPT) from error
        if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
            raise BackupError("Este arquivo não é um backup do Featherbox.")
        if manifest.get("version") != VERSION:
            raise BackupError("Backup de uma versão não suportada. Atualize o Featherbox.")
        return manifest, encrypted

    @staticmethod
    def _validate(payload: Any) -> tuple[list[list], dict]:
        try:
            records = payload["tool_data"]
            settings = dict(payload["settings"])
            for record in records:
                tool_id, collection, item_id, _value, created, updated = record
                if not all(isinstance(v, str) for v in (tool_id, collection, item_id)):
                    raise TypeError("identificador")
                float(created), float(updated)
                # Texto que o JSON aceita, mas que não pode ser gravado (metade de um par).
                json.dumps(record, ensure_ascii=False).encode("utf-8")
        except (KeyError, TypeError, ValueError, OverflowError) as error:
            raise BackupError("Conteúdo do backup inválido.") from error
        valid = {}
        for name, value in settings.items():
            if name in AppSettings.model_fields:
                try:
                    AppSettings(**{name: value})
                except ValidationError:
                    continue
                valid[name] = value
        return records, valid

    def _apply(self, records: list[list], settings: dict) -> None:
        db = self.app.db
        # Um registro repetido no arquivo vale pela última vez em que aparece.
        rows: dict[tuple[str, str, str], list] = {}
        for tool_id, collection, item_id, value, created, updated in records:
            encrypted = self.app.cipher.encrypt(json.dumps(value, ensure_ascii=False))
            rows[(tool_id, collection, item_id)] = [encrypted, float(created), float(updated)]
        restored = list(rows)
        with db.transaction():
            existing = set(db.execute("SELECT tool_id, collection, item_id FROM tool_data"))
            # Em blocos: gravados um a um, 3 mil registros levavam 7 s com a janela parada.
            for start in range(0, len(restored), _BATCH):
                keys = restored[start : start + _BATCH]
                db.execute(
                    f"INSERT INTO tool_data VALUES {', '.join(['(?, ?, ?, ?, ?, ?)'] * len(keys))} "
                    "ON CONFLICT (tool_id, collection, item_id) DO UPDATE SET "
                    "payload = excluded.payload, created_at = excluded.created_at, "
                    "updated_at = excluded.updated_at",
                    [value for key in keys for value in (*key, *rows[key])],
                )
            for key in existing - rows.keys():
                db.execute(
                    "DELETE FROM tool_data WHERE tool_id=? AND collection=? AND item_id=?",
                    list(key),
                )
            for name, value in settings.items():
                db.execute(
                    "INSERT INTO config (key, value) VALUES (?, ?) "
                    "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                    [f"setting.{name}", json.dumps(value)],
                )

    # -- Drive --------------------------------------------------------------
    @property
    def drive_ready(self) -> bool:
        return self.drive.is_configured and self.drive.is_connected and self.has_password

    def backup_to_drive(self, only_linked: bool = False) -> str:
        """Bloqueante; chame fora da thread da interface. only_linked: veja GoogleDrive.upload."""
        with self._lock:
            file_id = self.drive.upload(self.export(), only_linked=only_linked)
            self.app.settings.set_state("backup.last_ok", time.time())
            logger.info("Backup enviado ao Google Drive")
            return file_id

    def download_from_drive(self) -> bytes:
        with self._lock:
            return self.drive.download()


class AutoBackup:
    """Agrupa mudanças confirmadas próximas e envia um backup só."""

    def __init__(self, manager: BackupManager, delay: float = 5.0) -> None:
        self.manager = manager
        self.delay = delay
        self.finished = Event()  # emit(ok: bool, mensagem: str)
        self._timer: asyncio.TimerHandle | None = None
        self._lock = asyncio.Lock()
        self._tasks: set[asyncio.Task] = set()

    def request(self) -> None:
        """Chamado em toda mudança confirmada; não faz nada se o backup não estiver ativo."""
        if not self.manager.drive_ready:
            return
        loop = asyncio.get_event_loop()
        if self._timer:
            self._timer.cancel()
        self._timer = loop.call_later(self.delay, self._fire)

    def _fire(self) -> None:
        self._timer = None
        task = asyncio.get_event_loop().create_task(self.run())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    @property
    def running(self) -> bool:
        """Se há um envio em andamento."""
        return self._lock.locked()

    @property
    def pending(self) -> bool:
        return self._timer is not None

    async def run(self, replace: bool = False) -> bool:
        """replace: o usuário pediu o envio; vale substituir um backup feito em outro lugar."""
        if self._timer:
            self._timer.cancel()
            self._timer = None
        if not self.manager.drive_ready:
            return False
        async with self._lock:
            try:
                await run_in_daemon(partial(self.manager.backup_to_drive, only_linked=not replace))
            except Exception as error:
                logger.warning("Backup falhou: {}", error)
                self.finished.emit(False, str(error))
                return False
        self.finished.emit(True, "Backup enviado ao Google Drive.")
        return True
