"""Erro comum de arquivos e gravação que não deixa arquivo pela metade."""

from __future__ import annotations

import contextlib
import errno
import os
import secrets
from collections.abc import Iterator
from pathlib import Path


class FileError(Exception):
    """Falha ao criar, ler ou salvar um arquivo. A mensagem pode ser mostrada ao usuário."""


def check_destination(destination: Path, *, replace: bool = False) -> None:
    """Confere, sem criar nada, se ``destination`` pode ser gravado.

    Útil antes de um trabalho demorado ou pago; ``saving_to`` já faz esta conferência.
    """
    destination = Path(destination)
    if not destination.parent.is_dir():
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(destination.parent))
    if not os.path.lexists(destination):
        return
    if not replace:
        raise _already_exists(destination)
    if destination.exists() and not destination.is_file():
        raise FileError(f"{destination} não é um arquivo comum e não pode ser trocado.")


def same_file(first: Path, second: Path) -> bool:
    """Se os dois caminhos são o mesmo arquivo, mesmo que um deles (ou os dois) não exista."""
    try:
        return os.path.samefile(first, second)
    except OSError:  # um dos dois não existe
        first, second = Path(first).resolve(), Path(second).resolve()
        return os.path.normcase(first) == os.path.normcase(second)


@contextlib.contextmanager
def saving_to(destination: Path, *, replace: bool = False) -> Iterator[Path]:
    """Entrega um caminho parcial, na pasta e com a extensão do destino, para gravar nele.

    Ao terminar bem, o parcial vira ``destination`` de uma vez; em erro ou interrupção ele é
    apagado e o arquivo antigo fica como estava. Sem ``replace``, um destino que já existe, ou que
    outro programa criou durante o trabalho, levanta ``FileExistsError``.
    """
    destination = Path(destination)
    check_destination(destination, replace=replace)
    partial = destination.with_name(f".parcial-{secrets.token_hex(8)}{destination.suffix}")
    try:
        yield partial
        if replace:
            # resolve(): se o destino é um atalho simbólico, troca o arquivo e não o atalho.
            os.replace(partial, destination.resolve())
        else:
            _publish(partial, destination)
    finally:
        # Quem gravava pode ter deixado o arquivo aberto; o erro original vale mais que este.
        with contextlib.suppress(OSError):
            partial.unlink(missing_ok=True)


def _publish(partial: Path, destination: Path) -> None:
    """Dá ao parcial o nome final numa operação que falha se o destino existir."""
    try:
        if os.name == "nt":
            os.rename(partial, destination)  # no Windows, nunca substitui
            return
        try:
            os.link(partial, destination)
        except FileExistsError:
            raise
        except OSError:
            # Disco sem links (FAT, algumas redes): reserva o nome e troca só o que reservou.
            destination.touch(exist_ok=False)
            os.replace(partial, destination)
    except FileExistsError:
        raise _already_exists(destination) from None


def _already_exists(destination: Path) -> FileExistsError:
    return FileExistsError(errno.EEXIST, "o arquivo já existe", str(destination))
