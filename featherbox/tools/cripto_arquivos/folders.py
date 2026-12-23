"""Pastas em um tar cifrado. O que entra segue as mesmas regras que a extração exige."""

from __future__ import annotations

import os
import re
import stat
import tarfile
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from featherbox_kit.files import saving_to

from . import logic
from .age_format import DEFAULT_LOG_N
from .logic import CryptoFileError, Job, Saving, Sink

SUFFIX = ".tar.age"
MAX_ITEMS = 200_000
MAX_DEPTH = 100
_LISTING = "Listando a pasta"
_INVALID = re.compile(r'[<>:"\\|?*\x00-\x1f\ud800-\udfff]')
_RESERVED = re.compile(r"(con|prn|aux|nul|conin\$|conout\$|(com|lpt)[1-9¹²³])", re.IGNORECASE)


class UnsafeName(CryptoFileError):
    """O nome não pode ser criado com segurança em qualquer computador."""


class Tree:
    """Os nomes de uma pasta, para que nenhum escape dela nem se passe por outro."""

    def __init__(self) -> None:
        self._seen: dict[str, tuple[str, bool]] = {}  # sem diferença de maiúsculas

    def add(self, name: str, is_dir: bool) -> list[str]:
        """Aceita ou recusa ``name``, separado por "/". Devolve as pastas ainda não vistas."""
        parts = name.split("/")
        if len(parts) > MAX_DEPTH:
            raise UnsafeName(f"Há mais de {MAX_DEPTH} pastas uma dentro da outra.")
        for part in parts:
            _check_part(part, name)
        folders = []
        for end in range(1, len(parts) + 1):
            last = end == len(parts)
            if self._enter("/".join(parts[:end]), is_dir or not last, repeatable=not last):
                folders.append("/".join(parts[:end]))
        return folders

    def _enter(self, path: str, is_dir: bool, *, repeatable: bool) -> bool:
        """Se ``path`` é uma pasta nova."""
        key = "".join(char.upper() if len(char.upper()) == 1 else char for char in path)
        known = self._seen.get(key)
        if known is None:
            if len(self._seen) >= MAX_ITEMS:
                raise CryptoFileError(f"A pasta tem mais de {MAX_ITEMS} itens, o limite.")
            self._seen[key] = (path, is_dir)
            return is_dir
        if known != (path, True) or not (is_dir or repeatable):
            raise UnsafeName(f"Nome repetido, ou que só muda em maiúsculas: {_shown(path)}")
        return False


def _check_part(part: str, name: str) -> None:
    if (
        part in ("", ".", "..")
        or part[-1] in " ."
        or len(part) > 255
        or _INVALID.search(part)
        or _RESERVED.fullmatch(part.split(".", 1)[0].rstrip())
    ):
        raise UnsafeName(f"Nome que o Windows não aceita ou que não é seguro: {_shown(name)}")


def _shown(name: str) -> str:
    text = "".join(char if char.isprintable() else "?" for char in name)
    return text if len(text) <= 120 else f"{text[:120]}…"


# -- criar --------------------------------------------------------------------------
@dataclass(frozen=True)
class _Entry:
    name: str
    path: str
    stat: os.stat_result

    @property
    def is_dir(self) -> bool:
        return stat.S_ISDIR(self.stat.st_mode)

    def identity(self) -> tuple:
        """O que não pode mudar enquanto a pasta é lida."""
        if self.is_dir:
            return self.name, None, None
        return self.name, self.stat.st_size, self.stat.st_mtime_ns


def encrypted_name(source: Path) -> str:
    return f"{Path(source).resolve().name or 'pasta'}{SUFFIX}"


def save_encrypted(
    source: Path,
    destination: Path,
    password: str,
    *,
    replace: bool = False,
    saving: Saving = saving_to,
    job: Job | None = None,
    log_n: int = DEFAULT_LOG_N,
) -> list[str]:
    """Cifra a pasta em ``destination``. Devolve o que ficou de fora: links e dispositivos."""
    if Path(destination).parent.resolve().is_relative_to(Path(source).resolve()):
        raise CryptoFileError("Escolha um destino fora da pasta que será criptografada.")
    with saving(destination, replace=replace) as partial:
        return encrypt_folder(source, partial, password, job=job, log_n=log_n)


def encrypt_folder(
    source: Path,
    partial: Path,
    password: str,
    *,
    job: Job | None = None,
    log_n: int = DEFAULT_LOG_N,
) -> list[str]:
    """Cifra a pasta em ``partial``, um arquivo novo que quem chama apaga em caso de erro."""
    job = job or Job()
    entries, skipped = _scan(source, job)

    def write(sink: Sink) -> None:
        # Sem close() em caso de erro: ele tentaria gravar o final.
        tar = tarfile.open(fileobj=sink, mode="w", format=tarfile.PAX_FORMAT, encoding="utf-8")
        for entry in entries:
            _add(tar, entry)
        tar.close()
        again, _ = _scan(source, job)
        if [e.identity() for e in again] != [e.identity() for e in entries]:
            raise CryptoFileError("A pasta mudou durante a leitura. Feche o que a usa e repita.")

    headers = 2048 * len(entries) + tarfile.RECORDSIZE
    total = headers + sum(entry.stat.st_size for entry in entries if not entry.is_dir)
    logic.seal(partial, password, write, total, job=job, log_n=log_n)
    return skipped


def _scan(source: Path, job: Job) -> tuple[list[_Entry], list[str]]:
    """Tudo o que há na pasta, sem seguir links nem junções, e o que não pode entrar."""
    if not os.path.isdir(source):
        raise CryptoFileError(f"{source} não é uma pasta.")
    tree, entries, skipped = Tree(), [], []
    waiting = [("", os.fspath(source))]
    while waiting:
        prefix, folder = waiting.pop()
        job.step(_LISTING)
        try:
            with os.scandir(folder) as found:
                items = sorted(found, key=lambda item: item.name)
            for item in items:
                name = prefix + item.name
                info = os.lstat(item.path)  # o stat do scandir pode estar atrasado no Windows
                is_dir = stat.S_ISDIR(info.st_mode)
                if (
                    item.is_symlink()
                    or item.is_junction()
                    or not (is_dir or stat.S_ISREG(info.st_mode))
                ):
                    skipped.append(name)
                    continue
                tree.add(name, is_dir)
                entries.append(_Entry(name, item.path, info))
                if is_dir:
                    waiting.append((f"{name}/", item.path))
        except OSError as error:
            raise _unreadable(error.filename or folder) from error
    return entries, skipped


def _add(tar: tarfile.TarFile, entry: _Entry) -> None:
    # Um TarInfo novo não leva dono nem grupo: o nome do usuário do Windows iria junto.
    info = tarfile.TarInfo(entry.name)
    info.mtime = entry.stat.st_mtime
    if entry.is_dir:
        info.type, info.mode = tarfile.DIRTYPE, 0o755
        tar.addfile(info)
        return
    info.size = entry.stat.st_size
    info.mode = entry.stat.st_mode & 0o755 | 0o600
    try:
        file = open(entry.path, "rb")
    except OSError as error:
        raise _unreadable(entry.path) from error
    with file:
        original = _Original(file, entry.path)
        tar.addfile(info, original)
        logic.check_unchanged(entry.path, entry.stat, os.fstat(file.fileno()), original.size)


class _Original:
    """Separa a falha ao ler o original da falha ao gravar o destino."""

    def __init__(self, file: BinaryIO, path: str) -> None:
        self._file = file
        self._path = path
        self.size = 0

    def read(self, size: int) -> bytes:
        try:
            data = self._file.read(size)
        except OSError as error:
            raise _unreadable(self._path) from error
        self.size += len(data)
        if len(data) < size:
            raise CryptoFileError(f"{self._path} mudou durante a leitura. Nada foi salvo.")
        return data


def _unreadable(path: str) -> CryptoFileError:
    return CryptoFileError(
        f"Não foi possível ler {path}. Nada foi salvo, para que nenhum arquivo falte sem aviso."
    )
