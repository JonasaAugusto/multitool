"""Cópia dos dados na primeira abertura de cada versão, antes de qualquer banco ser aberto.

Se uma versão nova converter os dados e não servir, os arquivos de ``copias`` voltam ao lugar e a
versão anterior os abre. A cópia tem a mesma proteção dos originais: o que era cifrado continua.
"""

from __future__ import annotations

import errno
import hashlib
import re
import shutil
import time
from pathlib import Path

from loguru import logger

from featherbox.core.paths import AppPaths
from featherbox_kit.files import FileError, flush_to_disk, saving_to

FOLDER = "copias"
MARKER = "versao.txt"
KEEP = 2
_SPARE = 50 * 1024 * 1024
_BLOCK = 1024 * 1024
_OPENING = " abrindo"  # copiado, mas os dados ainda não foram abertos por esta versão
_COPY = re.compile(r"antes-da-.+-(\d{8}-\d{6}-\d{6})(\.parcial)?")


class VersionCopyError(Exception):
    """Mensagem segura para mostrar ao usuário. Nada foi alterado nos dados."""


def copy_before(paths: AppPaths, version: str) -> Path | None:
    """Copia os dados se esta versão ainda não os abriu. None se não havia o que fazer."""
    files = _data_files(paths)
    marker = _read_marker(paths)
    if marker == version or not (paths.database.exists() or paths.credentials.exists()):
        return None
    base = paths.root / FOLDER
    try:
        if _is_link(base):
            raise VersionCopyError("A pasta de cópias é um atalho para outro lugar.")
        # Uma abertura que falhou não copia de novo: a repetição tiraria as cópias boas da lista.
        if marker == version + _OPENING and _copies(base, version):
            return None
        needed = sum(file.stat().st_size for file in files) + _SPARE
        missing = needed - shutil.disk_usage(paths.root).free
        if missing > 0:
            raise VersionCopyError(f"Faltam {-(-missing // _BLOCK)} MB livres no disco.")
        final = base / f"antes-da-{version}-{_stamp(base)}"
        partial = final.with_name(final.name + ".parcial")
        partial.mkdir(parents=True)
        for file in files:
            _copy(file, partial / file.name)
        partial.rename(final)
        _write_marker(paths, version + _OPENING)
    except (OSError, FileError) as error:
        logger.warning("Cópia dos dados não concluída ({})", type(error).__name__)
        full = getattr(error, "errno", None) == errno.ENOSPC
        reason = "O disco encheu." if full else "Não foi possível gravar na pasta de dados."
        raise VersionCopyError(reason) from None
    _prune(base)
    logger.info("Dados copiados antes da versão {}", version)
    return final


def mark_opened(paths: AppPaths, version: str) -> None:
    """Chame depois que esta versão abriu os dados sem erro."""
    if _read_marker(paths) == version:
        return
    try:
        _write_marker(paths, version)
    except (OSError, FileError) as error:
        logger.warning("Versão dos dados não anotada ({})", type(error).__name__)


def remove_previous(root: Path) -> None:
    """Apaga a versão anterior do programa, que o instalador guardou para o caso de falha.

    ``root`` é a pasta devolvida por ``installed_root``. O que estiver em uso fica para a próxima
    abertura.
    """
    folder = Path(root) / "anterior"
    if (Path(root) / "app").is_dir():
        _remove(folder)


def _data_files(paths: AppPaths) -> list[Path]:
    database, credentials = paths.database, paths.credentials
    candidates = [
        database,
        database.with_name(database.name + ".wal"),
        credentials,
        credentials.with_name(credentials.name + "-journal"),
        paths.key_file,
    ]
    return [file for file in candidates if file.is_file()]


def _copy(source: Path, target: Path) -> None:
    digest = hashlib.sha256()
    with source.open("rb") as reader, target.open("xb") as writer:
        while block := reader.read(_BLOCK):
            digest.update(block)
            writer.write(block)
    flush_to_disk(target)
    with target.open("rb") as copied:
        if hashlib.file_digest(copied, "sha256").digest() != digest.digest():
            raise OSError(errno.EIO, "cópia diferente do original")


def _stamp(base: Path) -> str:
    """Data que nenhuma cópia tem ainda: o relógio do Windows anda aos saltos."""
    used = [folder.name for folder in base.iterdir()] if base.is_dir() else []
    while True:
        now = time.time()
        text = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
        text += f"-{int(now % 1 * 1_000_000):06}"
        if not any(text in name for name in used):
            return text
        time.sleep(0.005)


def _read_marker(paths: AppPaths) -> str:
    try:
        return (paths.root / MARKER).read_text("utf-8")[:64]
    except (OSError, ValueError):
        return ""


def _write_marker(paths: AppPaths, text: str) -> None:
    with saving_to(paths.root / MARKER, replace=True) as partial:
        partial.write_text(text, "utf-8")
        flush_to_disk(partial)


def _copies(base: Path, version: str = "") -> list[Path]:
    """As cópias terminadas, da mais antiga para a mais nova."""
    found = []
    for folder in base.iterdir() if base.is_dir() else ():
        match = _COPY.fullmatch(folder.name)
        if match and not match[2] and folder.is_dir() and not _is_link(folder):
            if folder.name.startswith(f"antes-da-{version}-" if version else ""):
                found.append((match[1], folder))
    return [folder for _, folder in sorted(found)]


def _prune(base: Path) -> None:
    """Só mexe no que tem o nome das cópias do app."""
    try:
        for folder in _copies(base)[:-KEEP]:
            _remove(folder)
        for folder in list(base.iterdir()):
            match = _COPY.fullmatch(folder.name)
            if match and match[2]:
                _remove(folder)
    except OSError as error:
        logger.warning("Cópias antigas não apagadas ({})", type(error).__name__)


def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _remove(folder: Path) -> None:
    """Apaga sem entrar em junções nem atalhos: deles, só a ligação sai."""
    if _is_link(folder):
        try:
            folder.unlink()
        except OSError:
            folder.rmdir()
    else:
        shutil.rmtree(folder, ignore_errors=True)
