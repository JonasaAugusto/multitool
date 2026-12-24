"""Erro comum de arquivos, gravação que não deixa arquivo pela metade e trava entre programas."""

from __future__ import annotations

import contextlib
import errno
import os
import random
import secrets
import stat
import time
from collections.abc import Callable, Iterator
from pathlib import Path

if os.name == "nt":
    import msvcrt
else:
    import fcntl

_BRIEF = 1.0  # segundos de espera por recusas passageiras do Windows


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


@contextlib.contextmanager
def exclusive(target: Path, *, timeout: float = 5.0) -> Iterator[None]:
    """Um programa (ou thread) de cada vez mexendo em ``target``, que não precisa existir.

    Só vale entre quem usa esta função. Passado ``timeout``, levanta ``FileError``. A trava é do
    sistema operacional, sobre ``.<nome>.trava``, um arquivo sempre vazio na mesma pasta: se o
    programa morrer, ela é liberada, e o arquivo que sobrar não atrapalha.

    Não protege pastas sincronizadas (OneDrive, Dropbox) abertas em dois computadores: a trava não
    chega ao outro. Em pasta de rede, depende de o servidor repassar travas.
    """
    lock = target.with_name(f".{target.name}.trava")
    handle = _acquire(lock, target, timeout)
    try:
        yield
    finally:
        _release(handle, lock)


def flush_to_disk(path: Path) -> None:
    """Espera ``path`` chegar ao disco: antes disso, uma queda de energia pode deixá-lo vazio."""
    # Aberto para escrita porque o Windows só descarrega assim; o conteúdo não muda.
    with open(path, "rb+") as file:
        os.fsync(file.fileno())


def patiently[T](action: Callable[[], T], path: Path) -> T:
    """Executa ``action``, insistindo por um instante se o Windows negar o acesso a ``path``.

    Lá, a troca de um arquivo falha enquanto outro programa o lê (até o antivírus), e vice-versa.
    """
    deadline = time.monotonic() + _BRIEF
    while True:
        try:
            return action()
        except PermissionError:
            if os.name != "nt" or time.monotonic() >= deadline or _never_writable(path):
                raise
        time.sleep(0.01)


def _never_writable(path: Path) -> bool:
    """Pasta ou arquivo só leitura: esperar não adianta."""
    try:
        mode = os.stat(path).st_mode
    except OSError:
        return False
    return stat.S_ISDIR(mode) or not mode & stat.S_IWRITE


def _acquire(lock: Path, target: Path, timeout: float) -> int:
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    deadline = time.monotonic() + timeout
    refused = None  # desde quando o sistema nega abrir o arquivo da trava
    while True:
        try:
            handle = os.open(lock, flags, 0o600)
        except OSError as error:
            # No Windows, a recusa é passageira enquanto outro programa apaga o arquivo.
            refused = refused or time.monotonic()
            passing = os.name == "nt" and isinstance(error, PermissionError)
            if not passing or time.monotonic() - refused >= _BRIEF:
                raise FileError(
                    f"Não foi possível criar a trava para gravar em {target}. Nada foi gravado."
                ) from error
        else:
            refused = None
            taken = False
            try:
                taken = _try_lock(handle) and _still_there(handle, lock)
            except OSError as error:
                raise FileError(
                    f"A pasta de {target} não permite travar arquivos. Nada foi gravado; use uma "
                    "pasta deste computador."
                ) from error
            finally:
                if not taken:
                    os.close(handle)
            if taken:
                return handle
        if time.monotonic() >= deadline:
            raise FileError(
                f"Outro programa está usando {target} e não terminou a tempo. Nada foi gravado; "
                "tente de novo."
            )
        time.sleep(random.uniform(0.002, 0.02))


def _try_lock(handle: int) -> bool:
    try:
        if os.name == "nt":
            msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        if error.errno in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK):
            return False
        raise
    return True


def _still_there(handle: int, lock: Path) -> bool:
    """Em POSIX, quem tinha a trava pode ter apagado o arquivo entre a abertura e a trava."""
    if os.name == "nt":
        return True  # um arquivo aberto assim não pode ser apagado
    try:
        return os.path.samestat(os.fstat(handle), os.stat(lock))
    except FileNotFoundError:
        return False


def _release(handle: int, lock: Path) -> None:
    """Solta a trava e apaga o arquivo dela, se ninguém mais o estiver usando."""
    try:
        ours = os.fstat(handle).st_size == 0  # com conteúdo, é arquivo de outra pessoa
        if os.name != "nt":
            if ours:  # antes de soltar: depois, o arquivo já pode ser de outro programa
                with contextlib.suppress(OSError):
                    os.unlink(lock)
            fcntl.flock(handle, fcntl.LOCK_UN)
        else:
            msvcrt.locking(handle, msvcrt.LK_UNLCK, 1)
    finally:
        os.close(handle)
    if os.name == "nt" and ours:
        with contextlib.suppress(OSError):  # falha se outro programa já o abriu
            os.unlink(lock)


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
