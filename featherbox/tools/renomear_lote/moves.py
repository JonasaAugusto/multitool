"""Troca de nome de um arquivo, conferindo no mesmo instante que ele é o esperado.

No Windows, o arquivo é aberto só para mudar de nome, sem ler o conteúdo. A conferência e a troca
usam a mesma abertura: se outro programa puser um arquivo diferente naquele nome, ele não é
tocado. O destino nunca é substituído, porque quem recusa é o sistema, na própria troca.
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

if os.name == "nt":
    import ctypes
    import msvcrt
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    _kernel32.CreateFileW.restype = wintypes.HANDLE
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.SetFileInformationByHandle.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
    ]
    _kernel32.SetFileInformationByHandle.restype = wintypes.BOOL
    _kernel32.GetVolumeInformationByHandleW.argtypes = [
        wintypes.HANDLE,
        wintypes.LPWSTR,
        wintypes.DWORD,
        wintypes.LPDWORD,
        wintypes.LPDWORD,
        wintypes.LPDWORD,
        wintypes.LPWSTR,
        wintypes.DWORD,
    ]
    _kernel32.GetVolumeInformationByHandleW.restype = wintypes.BOOL

_DELETE = 0x00010000
_READ_ATTRIBUTES = 0x80
_SHARE_ALL = 0x7
_OPEN_EXISTING = 3
_OPEN_ITSELF = 0x00200000 | 0x00100000  # não segue atalho e não baixa da nuvem
_FILE_RENAME_INFO = 3
_IN_USE = (32, 33)  # ERROR_SHARING_VIOLATION e ERROR_LOCK_VIOLATION

Matches = Callable[[os.stat_result], bool]


class Changed(Exception):
    """O nome agora é de outro arquivo; nada foi feito com ele."""


def native(path: Path) -> str:
    """O caminho na forma que o Windows usa ao pé da letra: sem limite de 260 nem nome ajustado."""
    text = str(path)
    if os.name != "nt" or text.startswith("\\\\?\\"):
        return text
    return "\\\\?\\UNC\\" + text[2:] if text.startswith("\\\\") else "\\\\?\\" + text


def in_use(error: OSError) -> bool:
    return getattr(error, "winerror", None) in _IN_USE


def stable_ids(path: Path) -> bool:
    """Se o identificador do arquivo continua o mesmo depois de mudar de nome.

    Abre o arquivo do mesmo jeito que a troca de nome; ``OSError`` se outro programa o prende.
    """
    if os.name != "nt":
        return True
    with _opened(path) as descriptor:
        system = ctypes.create_unicode_buffer(64)
        if not _kernel32.GetVolumeInformationByHandleW(
            msvcrt.get_osfhandle(descriptor), None, 0, None, None, None, system, len(system)
        ):
            return False
        # Em FAT, o identificador é a posição na pasta, que pode mudar junto com o nome.
        return "FAT" not in system.value.upper()


@contextlib.contextmanager
def held(paths: Iterable[Path]) -> Iterator[None]:
    """Impede que outro programa prenda estes arquivos enquanto o lote muda de nome.

    Sem isso, um arquivo aberto entre as duas fases não poderia ir adiante nem voltar. Os nomes
    podem mudar durante o bloco. ``OSError`` se algum já estiver em uso.
    """
    handles: list[int] = []
    try:
        if os.name == "nt":
            for path in paths:
                handles.append(_open(path))
        yield
    finally:
        for handle in handles:
            _kernel32.CloseHandle(handle)


def move(source: Path, destination: Path, matches: Matches) -> None:
    """Dá a ``source`` o nome ``destination``, na mesma pasta, se ``matches`` o reconhecer.

    Levanta ``Changed`` se for outro arquivo e ``FileExistsError`` se o destino existir.
    """
    if os.name != "nt":
        _link_and_unlink(source, destination, matches)
        return
    with _opened(source) as descriptor:
        if not matches(os.fstat(descriptor)):
            raise Changed(source.name)
        _rename_opened(descriptor, destination)
        if not matches(os.lstat(native(destination))):
            # Sem reconhecer o arquivo depois, não haveria como desfazer.
            _rename_opened(descriptor, source)
            raise OSError("o disco trocou o identificador do arquivo")


def _link_and_unlink(source: Path, destination: Path, matches: Matches) -> None:
    """Fora do Windows, renomear substituiria o destino; criar um link, não."""
    info = os.lstat(source)
    if not matches(info):
        raise Changed(source.name)
    try:
        os.link(source, destination, follow_symlinks=False)
    except FileExistsError:
        # O programa pode ter caído entre o link e a retirada do nome antigo.
        if not os.path.samestat(info, os.lstat(destination)):
            raise
    os.unlink(source)


def _open(path: Path) -> int:
    handle = _kernel32.CreateFileW(
        native(path),
        _DELETE | _READ_ATTRIBUTES,
        _SHARE_ALL,
        None,
        _OPEN_EXISTING,
        _OPEN_ITSELF,
        None,
    )
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    return handle


@contextlib.contextmanager
def _opened(path: Path) -> Iterator[int]:
    handle = _open(path)
    try:
        descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY)
    except BaseException:
        _kernel32.CloseHandle(handle)
        raise
    try:
        yield descriptor
    finally:
        os.close(descriptor)


def _rename_opened(descriptor: int, destination: Path) -> None:
    name = native(destination)
    length = len(name.encode("utf-16-le", "surrogatepass"))

    class RenameInfo(ctypes.Structure):
        _fields_ = [
            ("replace_if_exists", wintypes.DWORD),
            ("root", wintypes.HANDLE),
            ("length", wintypes.DWORD),
            ("name", wintypes.WCHAR * (length // 2 + 1)),
        ]

    info = RenameInfo(0, None, length, name)
    if not _kernel32.SetFileInformationByHandle(
        msvcrt.get_osfhandle(descriptor), _FILE_RENAME_INFO, ctypes.byref(info), ctypes.sizeof(info)
    ):
        raise ctypes.WinError(ctypes.get_last_error())
