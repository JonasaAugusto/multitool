"""Pastas em um tar cifrado. O que entra segue as mesmas regras que a extração exige."""

from __future__ import annotations

import contextlib
import os
import re
import secrets
import shutil
import stat
import tarfile
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from featherbox_kit.files import patiently, saving_to

from . import logic
from .age_format import CHUNK, DEFAULT_LOG_N, AgeError, Reader
from .logic import CryptoFileError, Job, Saving, Sink

SUFFIX = ".tar.age"
MAX_ITEMS = 200_000
MAX_DEPTH = 100
_LISTING = "Listando a pasta"
_READING = "Descriptografando"
_MAX_HEADER = 1 << 20  # um cabeçalho de tar vai inteiro para a memória
_BLOCK = tarfile.BLOCKSIZE
_KEEP_TAR = "Se confiar na origem, salve só o arquivo .tar, sem extrair."
_INVALID = re.compile(r'[<>:"\\|?*\x00-\x1f\ud800-\udfff]')
_RESERVED = re.compile(r"(con|prn|aux|nul|conin\$|conout\$|(com|lpt)[1-9¹²³])", re.IGNORECASE)


class UnsafeName(CryptoFileError):
    """O nome não pode ser criado com segurança em qualquer computador."""


class UnsafeFolder(CryptoFileError):
    """O arquivo abre, mas a pasta que ele traz é recusada por inteiro."""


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


# -- extrair ------------------------------------------------------------------------
def is_folder(source: Path) -> bool:
    """Pelo nome: o conteúdo só é conhecido depois da senha."""
    return Path(source).name.lower().endswith(SUFFIX)


def decrypted_name(source: Path) -> str:
    source = Path(source)
    if is_folder(source):
        return source.name[: -len(SUFFIX)].rstrip(" .") or "pasta"
    return source.stem.rstrip(" .") or "pasta"


def free_path(path: Path) -> Path:
    """``path`` ou, se já existir, o primeiro "nome-2", "nome-3"… livre."""
    path, number, found = Path(path), 2, Path(path)
    while os.path.lexists(found):
        found, number = path.with_name(f"{path.name}-{number}"), number + 1
    return found


def save_decrypted(
    source: Path,
    destination: Path,
    password: str,
    *,
    job: Job | None = None,
    allow_high_cost: bool = False,
) -> None:
    """Extrai a pasta cifrada em ``destination``, que não pode existir.

    Tudo vai para uma pasta parcial ao lado, que só recebe o nome final se o arquivo estiver inteiro
    e todos os itens forem aceitos.
    """
    job, destination = job or Job(), Path(destination)
    _refuse_existing(destination)
    with logic.open_source(source) as sealed:
        total = logic.content_size(sealed)
        logic.check_space(destination.parent, total)
        reader = logic.unlock(sealed, password, job, allow_high_cost=allow_high_cost)
        partial = destination.with_name(f".parcial-{secrets.token_hex(8)}")
        partial.mkdir()
        try:
            _extract(reader, partial, job, total)
            job.step(_READING, 1, 1)
            _refuse_existing(destination)
            # O antivírus pode segurar a pasta por um instante.
            patiently(lambda: os.rename(partial, destination), destination)
        except BaseException as error:
            _discard(partial, error)
            raise


def _refuse_existing(destination: Path) -> None:
    if os.path.lexists(destination):
        raise CryptoFileError(f"{destination} já existe. Escolha outro nome para a pasta.")


def _discard(partial: Path, error: BaseException) -> None:
    deadline = time.monotonic() + 1
    while partial.exists():
        shutil.rmtree(partial, ignore_errors=True)
        if time.monotonic() > deadline:
            raise CryptoFileError(
                f"{logic.explain(error)} A pasta {partial} não pôde ser apagada e tem conteúdo "
                "decifrado: apague-a."
            ) from None
        time.sleep(0.02)


def _extract(reader: Reader, folder: Path, job: Job, total: int) -> None:
    source = _TarSource(reader)
    tree, dates, end = Tree(), [], 0
    source.start_header()  # open() já lê o primeiro cabeçalho
    with _tar_errors():
        tar = tarfile.open(fileobj=source, mode="r|", encoding="utf-8")
    while True:
        job.step(_READING, source.position, total)
        source.start_header()
        with _tar_errors():
            info = tar.next()
        if info is None:
            break
        source.end_header()
        end = info.offset_data + (-(-info.size // _BLOCK) * _BLOCK if info.isreg() else 0)
        _check_member(info, folder, total)
        name = info.name.removeprefix("./")
        if info.isdir() and name in (".", ""):
            continue
        try:
            for new in tree.add(name, info.isdir()):
                (folder / new).mkdir()
            if not info.isdir():
                logic.write_checked(
                    folder / name,
                    _content(tar, info),
                    lambda *_: job.step(_READING, source.position, total),
                )
        except UnsafeName as error:
            raise UnsafeFolder(f"{error} Nada foi extraído. {_KEEP_TAR}") from None
        except FileExistsError:  # o disco acha iguais dois nomes que passaram pela conferência
            raise UnsafeFolder(f"Nome repetido: {_shown(name)} Nada foi extraído.") from None
        dates.append((folder / name, info.mtime))
    source.check_end(end)
    for path, date in reversed(dates):  # de trás para a frente: gravar muda a data da pasta
        with contextlib.suppress(OSError, ValueError, OverflowError):
            os.utime(path, (date, date))


def _check_member(info: tarfile.TarInfo, folder: Path, total: int) -> None:
    sparse = info.issparse() or any(key.startswith("GNU.sparse") for key in info.pax_headers)
    plain = info.type in (tarfile.REGTYPE, tarfile.AREGTYPE) and not sparse
    if not (plain or info.isdir()):
        raise UnsafeFolder(
            f"A pasta tem um link ou um item especial: {_shown(info.name)}. Nada foi extraído. "
            f"{_KEEP_TAR}"
        )
    if not 0 <= info.size <= total + _BLOCK:
        raise UnsafeFolder(f"Tamanho impossível: {_shown(info.name)}. Nada foi extraído.")
    try:
        tarfile.data_filter(info, os.fspath(folder))
    except (tarfile.FilterError, ValueError, OSError):
        raise UnsafeFolder(
            f"Um item sairia da pasta de destino: {_shown(info.name)}. Nada foi extraído. "
            f"{_KEEP_TAR}"
        ) from None


def _content(tar: tarfile.TarFile, info: tarfile.TarInfo) -> Iterator[bytes]:
    left = info.size
    with _tar_errors():
        file = tar.extractfile(info)
    while left:
        with _tar_errors():
            data = file.read(min(left, CHUNK))
        if not data:
            raise UnsafeFolder("A pasta está incompleta. Nada foi extraído.")
        yield data
        left -= len(data)


@contextlib.contextmanager
def _tar_errors() -> Iterator[None]:
    """O tarfile levanta exceções de vários tipos quando o cabeçalho é inválido."""
    try:
        yield
    except (AgeError, OSError, MemoryError):
        raise
    except Exception:
        raise UnsafeFolder(
            "O conteúdo não é uma pasta em formato tar, ou o tar está danificado. Nada foi "
            "extraído. Descriptografe-o como arquivo."
        ) from None


class _TarSource:
    """Entrega o conteúdo ao tarfile, limita os cabeçalhos e confere o que vem depois do fim.

    O tarfile para no primeiro bloco que não entende, sem avisar, e não lê o resto.
    """

    def __init__(self, reader: Reader) -> None:
        self._reader = reader
        self._last = b""  # o tarfile pode ainda ter parte deste bloco por usar
        self._header: bytearray | None = None
        self.position = 0

    def read(self, size: int) -> bytes:
        data = self._reader.read(size)
        self.position += len(data)
        self._last = data
        if self._header is not None:
            self._header += data
            if len(self._header) > _MAX_HEADER:
                raise UnsafeFolder("A pasta tem um cabeçalho grande demais. Nada foi extraído.")
        return data

    def start_header(self) -> None:
        if self._header is None:
            self._header = bytearray(self._last)

    def end_header(self) -> None:
        self._header = None

    def check_end(self, end: int) -> None:
        """De ``end`` até o final só pode haver zeros, e ao menos um bloco deles."""
        rest = bytes(self._header[end - (self.position - len(self._header)) :])
        size = 0
        while rest:
            size += len(rest)
            if rest.strip(b"\0"):
                raise UnsafeFolder(
                    "Há dados depois do fim da pasta, ou ela está danificada. Nada foi extraído. "
                    f"{_KEEP_TAR}"
                )
            rest = self._reader.read(CHUNK)
        self._reader.finish()  # sem ele, um arquivo cortado poderia passar por inteiro
        if size < _BLOCK:
            raise UnsafeFolder("A pasta está incompleta: falta o final. Nada foi extraído.")
