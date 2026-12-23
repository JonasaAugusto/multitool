"""Criptografa arquivos com senha. O original só é lido, e nada é entregue sem conferência."""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Callable, Iterable, Iterator
from contextlib import AbstractContextManager
from pathlib import Path
from typing import BinaryIO

from featherbox_kit.files import same_file, saving_to

from .age_format import CHUNK, DEFAULT_LOG_N, AgeError, Reader, Writer, decrypting, encrypting

SUFFIX = ".age"
Saving = Callable[..., AbstractContextManager[Path]]  # saving_to, do kit ou de ctx.files


class CryptoFileError(AgeError):
    """Falha ao ler ou gravar arquivos. A mensagem pode ser mostrada ao usuário."""


class Sink:
    """Cifra o que recebe e guarda o resumo do conteúdo, para a conferência."""

    def __init__(self, writer: Writer) -> None:
        self._writer = writer
        self._digest = hashlib.sha256()
        self.size = 0

    def write(self, data: bytes) -> int:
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
    log_n: int = DEFAULT_LOG_N,
) -> None:
    """Cifra ``source`` em ``destination``, que só passa a existir se tudo der certo."""
    refuse_same(source, destination)
    with saving(destination, replace=replace) as partial:
        encrypt_file(source, partial, password, log_n=log_n)


def save_decrypted(
    source: Path,
    destination: Path,
    password: str,
    *,
    replace: bool = False,
    saving: Saving = saving_to,
    allow_high_cost: bool = False,
) -> None:
    """Decifra ``source`` em ``destination``, que só passa a existir se ele estiver inteiro."""
    refuse_same(source, destination)
    with saving(destination, replace=replace) as partial:
        decrypt_file(source, partial, password, allow_high_cost=allow_high_cost)


def encrypt_file(source: Path, partial: Path, password: str, *, log_n: int = DEFAULT_LOG_N) -> None:
    """Cifra ``source`` em ``partial``, um arquivo novo que quem chama apaga em caso de erro."""
    with open_source(source) as original:
        before = os.fstat(original.fileno())

        def copy(sink: Sink) -> None:
            # Para um byte depois do tamanho inicial: um arquivo que só cresce não teria fim.
            while data := original.read(min(CHUNK, before.st_size + 1 - sink.size)):
                sink.write(data)
            check_unchanged(source, before, os.fstat(original.fileno()), sink.size)

        seal(partial, password, copy, log_n=log_n)


def decrypt_file(
    source: Path, partial: Path, password: str, *, allow_high_cost: bool = False
) -> None:
    """Decifra ``source`` em ``partial``, um arquivo novo que quem chama apaga em caso de erro."""
    with open_source(source) as sealed:
        reader = decrypting(sealed, password, allow_high_cost=allow_high_cost)
        write_checked(partial, _blocks(reader))
        reader.finish()  # sem ele, um arquivo cortado poderia passar por inteiro


def _blocks(reader: Reader) -> Iterator[bytes]:
    while data := reader.read(CHUNK):
        yield data


def seal(
    partial: Path, password: str, produce: Callable[[Sink], None], *, log_n: int = DEFAULT_LOG_N
) -> None:
    """Cifra o que ``produce`` escrever, força a gravação no disco e relê tudo com a senha."""
    with open(partial, "xb") as out:
        with encrypting(out, password, log_n=log_n) as writer:
            sink = Sink(writer)
            produce(sink)
        flush_to_disk(out)
    _verify(partial, password, sink)


def _verify(partial: Path, password: str, expected: Sink) -> None:
    """O usuário pode apagar o original confiando no resultado: ele precisa abrir, e inteiro."""
    digest, size = hashlib.sha256(), 0
    try:
        with open(partial, "rb") as sealed:
            reader = decrypting(sealed, password)
            while data := reader.read(CHUNK):
                digest.update(data)
                size += len(data)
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


def write_checked(path: Path, blocks: Iterable[bytes]) -> int:
    """Grava num arquivo novo, força a gravação no disco e relê para conferir."""
    digest, size = hashlib.sha256(), 0
    with open(path, "xb") as out:
        for data in blocks:
            out.write(data)
            digest.update(data)
            size += len(data)
        flush_to_disk(out)
    with open(path, "rb") as written:
        same = hashlib.file_digest(written, "sha256").digest() == digest.digest()
    if not same:
        raise CryptoFileError(
            "O que foi gravado não confere com o que foi lido e foi descartado. O disco pode estar "
            "com defeito."
        )
    return size
