"""Criptografa arquivos com senha. O original só é lido, e nada é entregue sem conferência."""

from __future__ import annotations

import errno
import hashlib
import os
import shutil
import stat
import threading
from collections.abc import Callable, Iterable, Iterator
from contextlib import AbstractContextManager
from pathlib import Path
from typing import BinaryIO

from featherbox_kit.files import FileError, same_file, saving_to

from .age_format import CHUNK, DEFAULT_LOG_N, AgeError, Reader, Writer, decrypting, encrypting

SUFFIX = ".age"
_HEADER = 512  # folga para o cabeçalho, que tem uns 200 bytes
Saving = Callable[..., AbstractContextManager[Path]]  # saving_to, do kit ou de ctx.files


class CryptoFileError(AgeError):
    """Falha ao ler ou gravar arquivos. A mensagem pode ser mostrada ao usuário."""


class Cancelled(CryptoFileError):
    def __init__(self) -> None:
        super().__init__("Cancelado. Nada foi salvo.")


class Job:
    """Pedido de cancelamento e andamento de uma operação, para acompanhar de outra thread.

    ``state`` é (etapa, fração de 0 a 1 dentro dela).
    """

    def __init__(self) -> None:
        self.cancel = threading.Event()
        self.state = ("", 0.0)

    def step(self, stage: str, done: int = 0, total: int = 0) -> None:
        if self.cancel.is_set():
            raise Cancelled
        self.state = (stage, min(done / total, 1.0) if total else 0.0)


class Sink:
    """Cifra o que recebe e guarda o resumo do conteúdo, para a conferência."""

    def __init__(self, writer: Writer, job: Job, total: int) -> None:
        self._writer = writer
        self._job = job
        self._total = total
        self._digest = hashlib.sha256()
        self.size = 0

    def write(self, data: bytes) -> int:
        self._job.step("Criptografando", self.size, self._total)
        self._writer.write(data)
        self._digest.update(data)
        self.size += len(data)
        return len(data)

    def tell(self) -> int:
        return self.size

    def digest(self) -> bytes:
        return self._digest.digest()


def encrypted_name(source: Path) -> str:
    return f"{Path(source).name}{SUFFIX}"


def decrypted_name(source: Path) -> str:
    source = Path(source)
    if source.suffix.lower() == SUFFIX:
        return source.stem.rstrip(" .") or "decifrado"
    return f"{source.stem}-decifrado{source.suffix}"


def save_encrypted(
    source: Path,
    destination: Path,
    password: str,
    *,
    replace: bool = False,
    saving: Saving = saving_to,
    job: Job | None = None,
    log_n: int = DEFAULT_LOG_N,
) -> None:
    """Cifra ``source`` em ``destination``, que só passa a existir se tudo der certo."""
    refuse_same(source, destination)
    with saving(destination, replace=replace) as partial:
        encrypt_file(source, partial, password, job=job, log_n=log_n)


def save_decrypted(
    source: Path,
    destination: Path,
    password: str,
    *,
    replace: bool = False,
    saving: Saving = saving_to,
    job: Job | None = None,
    allow_high_cost: bool = False,
) -> None:
    """Decifra ``source`` em ``destination``, que só passa a existir se ele estiver inteiro."""
    refuse_same(source, destination)
    with saving(destination, replace=replace) as partial:
        decrypt_file(source, partial, password, job=job, allow_high_cost=allow_high_cost)


def encrypt_file(
    source: Path,
    partial: Path,
    password: str,
    *,
    job: Job | None = None,
    log_n: int = DEFAULT_LOG_N,
) -> None:
    """Cifra ``source`` em ``partial``, um arquivo novo que quem chama apaga em caso de erro."""
    with open_source(source) as original:
        before = os.fstat(original.fileno())

        def copy(sink: Sink) -> None:
            # Para um byte depois do tamanho inicial: um arquivo que só cresce não teria fim.
            while data := original.read(min(CHUNK, before.st_size + 1 - sink.size)):
                sink.write(data)
            check_unchanged(source, before, os.fstat(original.fileno()), sink.size)

        seal(partial, password, copy, before.st_size, job=job, log_n=log_n)


def decrypt_file(
    source: Path,
    partial: Path,
    password: str,
    *,
    job: Job | None = None,
    allow_high_cost: bool = False,
) -> None:
    """Decifra ``source`` em ``partial``, um arquivo novo que quem chama apaga em caso de erro."""
    job = job or Job()
    with open_source(source) as sealed:
        total = content_size(sealed)
        check_space(partial.parent, total)
        reader = unlock(sealed, password, job, allow_high_cost=allow_high_cost)
        write_checked(
            partial,
            _blocks(reader, job, total),
            lambda done, size: job.step("Conferindo", done, size),
        )
        reader.finish()  # sem ele, um arquivo cortado poderia passar por inteiro


def unlock(sealed: BinaryIO, password: str, job: Job, *, allow_high_cost: bool = False) -> Reader:
    job.step("Conferindo a senha")
    reader = decrypting(sealed, password, allow_high_cost=allow_high_cost)
    job.step("Descriptografando")
    return reader


def _blocks(reader: Reader, job: Job, total: int) -> Iterator[bytes]:
    done = 0
    while data := reader.read(CHUNK):
        job.step("Descriptografando", done, total)
        yield data
        done += len(data)


def seal(
    partial: Path,
    password: str,
    produce: Callable[[Sink], None],
    total: int,
    *,
    job: Job | None = None,
    log_n: int = DEFAULT_LOG_N,
) -> None:
    """Cifra o que ``produce`` escrever, força a gravação no disco e relê tudo com a senha.

    ``total`` é o tamanho previsto, para o andamento e para conferir o espaço em disco.
    """
    job = job or Job()
    check_space(partial.parent, total + (total // CHUNK + 1) * 16 + _HEADER)
    job.step("Preparando a senha")
    with open(partial, "xb") as out:
        with encrypting(out, password, log_n=log_n) as writer:
            sink = Sink(writer, job, total)
            produce(sink)
        flush_to_disk(out)
    _verify(partial, password, sink, job)


def _verify(partial: Path, password: str, expected: Sink, job: Job) -> None:
    """O usuário pode apagar o original confiando no resultado: ele precisa abrir, e inteiro."""
    job.step("Conferindo")
    digest, size = hashlib.sha256(), 0
    try:
        with open(partial, "rb") as sealed:
            reader = decrypting(sealed, password)
            while data := reader.read(CHUNK):
                digest.update(data)
                size += len(data)
                job.step("Conferindo", size, expected.size)
    except Cancelled:
        raise
    except AgeError as error:
        if type(error) is AgeError:  # falta de memória: não diz nada sobre o arquivo
            raise
        size = -1
    if (size, digest.digest()) != (expected.size, expected.digest()):
        raise CryptoFileError(
            "O arquivo criado não passou na conferência e foi descartado. O original está intacto. "
            "O disco pode estar com defeito."
        )


def open_source(path: Path) -> BinaryIO:
    if not stat.S_ISREG(os.stat(path).st_mode):
        raise CryptoFileError(f"{path} não é um arquivo comum.")
    return open(path, "rb")


def content_size(sealed: BinaryIO) -> int:
    """Tamanho aproximado do conteúdo, nunca acima do real."""
    size = os.fstat(sealed.fileno()).st_size
    binary = sealed.read(1) == b"a"  # "age-encryption…"; a armadura de texto ocupa um terço a mais
    sealed.seek(0)
    return max(size - size // 4096 - _HEADER, 0) if binary else size * 7 // 10


def check_space(folder: Path, needed: int) -> None:
    free = shutil.disk_usage(folder).free
    if needed > free:
        raise CryptoFileError(
            f"Falta espaço em {folder}: são necessários {_megabytes(needed)} e há "
            f"{_megabytes(free)} livres."
        )


def _megabytes(size: int) -> str:
    return f"{size / 1_000_000:,.1f} MB".translate(str.maketrans(",.", ".,"))


def refuse_same(source: Path, destination: Path) -> None:
    if same_file(source, destination):
        raise CryptoFileError("O destino é o próprio original, que nunca é alterado. Mude o nome.")


def check_unchanged(
    path: Path | str, before: os.stat_result, after: os.stat_result, read: int
) -> None:
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns) or (
        read != before.st_size
    ):
        raise CryptoFileError(f"{path} mudou durante a leitura. Feche o que o usa e repita.")


def flush_to_disk(out: BinaryIO) -> None:
    out.flush()
    os.fsync(out.fileno())


def write_checked(path: Path, blocks: Iterable[bytes], reread: Callable[[int, int], None]) -> int:
    """Grava num arquivo novo, força a gravação no disco e relê para conferir.

    ``reread(feito, total)`` é chamada a cada bloco relido e pode levantar ``Cancelled``.
    """
    digest, size = hashlib.sha256(), 0
    with open(path, "xb") as out:
        for data in blocks:
            out.write(data)
            digest.update(data)
            size += len(data)
        flush_to_disk(out)
    written, done = hashlib.sha256(), 0
    with open(path, "rb") as file:
        while data := file.read(CHUNK):
            written.update(data)
            done += len(data)
            reread(done, size)
    if written.digest() != digest.digest():
        raise CryptoFileError(
            "O que foi gravado não confere com o que foi lido e foi descartado. O disco pode estar "
            "com defeito."
        )
    return size


def leftovers(folder: Path) -> list[Path]:
    """Sobras ``.parcial-*`` de uma queda, que podem ter conteúdo decifrado. Só lista."""
    try:
        return sorted(path for path in Path(folder).iterdir() if path.name.startswith(".parcial-"))
    except OSError:  # a operação em si dirá o que há de errado com a pasta
        return []


def explain(error: Exception) -> str:
    """Mensagem para o usuário. De um erro inesperado, só diz que houve um."""
    if isinstance(error, AgeError | FileError):
        return str(error)
    if isinstance(error, FileExistsError):
        return f"{error.filename or 'O destino'} já existe. Nada foi alterado."
    if isinstance(error, OSError):
        place = f": {error.filename}" if error.filename else "."
        if error.errno in (errno.ENOSPC, errno.EDQUOT, errno.EFBIG):
            return (
                "O espaço do disco acabou, ou ele não aceita arquivos deste tamanho (pen drives em "
                "FAT32 param em 4 GB). Nada foi salvo."
            )
        if isinstance(error, PermissionError):
            return f"Sem permissão, ou em uso por outro programa{place}"
        if isinstance(error, FileNotFoundError):
            return f"Não encontrado{place}"
        return f"Não foi possível ler ou gravar{place}"
    return "Erro inesperado. Nada foi salvo."
