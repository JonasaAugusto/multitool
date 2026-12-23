"""Análise do espaço ocupado por uma pasta, só para leitura.

Nada aqui apaga, move, altera ou abre arquivos: só lista pastas e lê os atributos.
"""

from __future__ import annotations

import ctypes
import functools
import heapq
import os
import stat
import threading
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

LARGEST_PER_FOLDER = 20
LARGEST_FILES = 500
MAX_ERRORS = 200
_CHECK_EVERY = 256  # itens entre as consultas ao cancelamento
_WINDOWS = os.name == "nt"
_REPARSE_POINT = 0x400
_NAME_SURROGATE = 0x20000000  # a entrada só aponta para outro lugar (junção, link)
_RECALL_ON_OPEN = 0x40000  # só existe na nuvem: até abrir já baixaria dados
_ONLINE_ONLY = 0x1000 | _RECALL_ON_OPEN | 0x400000  # fora do disco, no todo ou em parte
_SPARSE_OR_COMPRESSED = 0x200 | 0x800
_HARD_LINK_MIN = 1024**2  # perguntar por links físicos é lento: só nos arquivos que pesam
_CLUSTER = 4096  # quando o volume não informa o dele
_UNITS = ("KB", "MB", "GB", "TB", "PB")
_JOINERS = "\u200c\u200d"  # usados em emojis e em alguns idiomas; não mudam a ordem do texto


class DiskError(ValueError):
    """Erro com mensagem pronta para o usuário."""


def format_size(value: int) -> str:
    """Tamanho em múltiplos de 1024, como no Explorer: ``1,5 GB``."""
    if value < 1024:
        return "1 byte" if value == 1 else f"{value} bytes"
    size = float(value)
    for unit in _UNITS:
        size /= 1024
        if round(size, 1) < 1024 or unit == _UNITS[-1]:
            break
    return f"{size:.1f} {unit}".replace(".", ",")


def visible(text: str) -> str:
    """Troca caracteres de controle e de inversão de texto por marcas como ``<U+202E>``.

    Sem isso, um nome poderia parecer ter outra extensão ou mexer no terminal.
    """
    if text.isascii() and text.isprintable():
        return text
    return "".join(
        f"<U+{ord(char):04X}>"
        if unicodedata.category(char) in ("Cc", "Cf", "Cs", "Zl", "Zp") and char not in _JOINERS
        else char
        for char in text
    )


@dataclass(frozen=True, slots=True)
class FileItem:
    name: str
    allocated: int  # bytes ocupados no disco
    logical: int  # tamanho do conteúdo
    online_only: bool  # o conteúdo está na nuvem, não aqui


class Folder:
    """Pasta com as somas de tudo o que há nela, subpastas inclusive."""

    __slots__ = (
        "name",
        "parent",
        "allocated",
        "logical",
        "file_count",
        "folders",
        "largest",
        "other_files",
        "other_allocated",
        "partial",
    )

    def __init__(self, name: str, parent: Folder | None = None) -> None:
        self.name = name  # na raiz, o caminho inteiro
        self.parent = parent
        self.allocated = 0
        self.logical = 0
        self.file_count = 0
        self.folders: list[Folder] = []
        self.largest: list[FileItem] = []  # os maiores arquivos diretos
        self.other_files = 0  # arquivos diretos fora de ``largest``
        self.other_allocated = 0
        self.partial = False  # aqui ou numa subpasta, algo não pôde ser lido

    def path(self) -> str:
        names = []
        folder: Folder | None = self
        while folder is not None:
            names.append(folder.name)
            folder = folder.parent
        return os.path.join(*reversed(names))


@dataclass
class Progress:
    """Andamento, atualizado pela varredura e lido por outra thread."""

    files: int = 0
    folders: int = 0
    allocated: int = 0
    current: str = ""


@dataclass(frozen=True)
class Report:
    root: Folder
    largest_files: tuple[tuple[str, FileItem], ...]  # (caminho, arquivo), do maior ao menor
    errors: tuple[str, ...]  # as primeiras mensagens; o total está em ``error_count``
    error_count: int
    links_skipped: int
    online_only_logical: int  # conteúdo que está só na nuvem
    cancelled: bool  # parou no meio: as somas são só do que já tinha sido lido


def scan(root: Path, progress: Progress, cancel: threading.Event) -> Report:
    """Soma o que há em ``root``. Links e junções são contados, mas nunca percorridos.

    Um arquivo com vários nomes (link físico) entra uma vez só, a partir de 1 MB; os menores podem
    contar em dobro. Com ``cancel`` acionado, para logo e devolve o que já somou.
    """
    return _Scan(_checked_root(root), progress, cancel).run()


def largest_folders(report: Report, limit: int = 200) -> list[Folder]:
    """As pastas que mais ocupam, da maior para a menor, sem a raiz.

    Cada uma inclui as subpastas, então a soma da lista passa do total.
    """

    def walk() -> Iterator[Folder]:
        pending = [report.root]
        while pending:
            folder = pending.pop()
            yield from folder.folders
            pending.extend(folder.folders)

    return heapq.nlargest(limit, walk(), key=lambda folder: folder.allocated)


# Acesso ao sistema, em pontos que os testes trocam.
_scandir = os.scandir
_stat = os.stat


def _cluster_size(path: str) -> int:
    """Menor espaço que um arquivo ocupa no volume de ``path``."""
    if not _WINDOWS:
        return _CLUSTER
    kernel32 = _kernel32()
    volume = ctypes.create_unicode_buffer(len(path) + 2)
    sectors, sector_bytes, free, total = (ctypes.c_ulong() for _ in range(4))
    found = kernel32.GetVolumePathNameW(
        ctypes.c_wchar_p(path), volume, ctypes.c_ulong(len(volume))
    ) and kernel32.GetDiskFreeSpaceW(
        volume,
        ctypes.byref(sectors),
        ctypes.byref(sector_bytes),
        ctypes.byref(free),
        ctypes.byref(total),
    )
    return (sectors.value * sector_bytes.value if found else 0) or _CLUSTER


def _attributes(info: os.stat_result) -> int:
    return getattr(info, "st_file_attributes", 0)


def _size_on_disk(path: str) -> int | None:
    """Bytes ocupados segundo o Windows, ou None. Não lê nem baixa o conteúdo."""
    high = ctypes.c_ulong()
    ctypes.set_last_error(0)
    low = _kernel32().GetCompressedFileSizeW(path, ctypes.byref(high))
    if low == 0xFFFFFFFF and ctypes.get_last_error():
        return None
    return (high.value << 32) | low


@functools.cache
def _kernel32() -> ctypes.CDLL:
    library = ctypes.WinDLL("kernel32", use_last_error=True)
    library.GetCompressedFileSizeW.argtypes = (ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_ulong))
    library.GetCompressedFileSizeW.restype = ctypes.c_ulong
    return library


def _long(path: str) -> str:
    """Caminho absoluto que o Windows aceita com mais de 260 caracteres."""
    path = os.path.abspath(path)
    if not _WINDOWS or path.startswith(("\\\\?\\", "\\\\.\\")):
        return path
    return "\\\\?\\UNC" + path[1:] if path.startswith("\\\\") else "\\\\?\\" + path


def _shown(path: str) -> str:
    if path.startswith("\\\\?\\UNC\\"):
        return "\\" + path[7:]
    return path.removeprefix("\\\\?\\")


def _is_surrogate(info: os.stat_result) -> bool:
    """Se é só um atalho do sistema de arquivos para outro lugar.

    Arquivos da nuvem, compactados e deduplicados também são pontos de nova análise, mas têm
    conteúdo próprio: ignorar todos esconderia o OneDrive inteiro.
    """
    return bool(
        _attributes(info) & _REPARSE_POINT and getattr(info, "st_reparse_tag", 0) & _NAME_SURROGATE
    )


def _checked_root(root: Path) -> str:
    path = _long(os.fspath(root))
    shown = visible(_shown(path))
    try:
        info = os.lstat(path)
    except (OSError, ValueError) as error:
        reason = _reason(error) if isinstance(error, PermissionError) else "não existe"
        raise DiskError(f"Não foi possível analisar {shown}: {reason}.") from None
    if stat.S_ISLNK(info.st_mode) or os.path.isjunction(path) or _is_surrogate(info):
        target = visible(_shown(os.path.realpath(path)))
        raise DiskError(f"{shown} só aponta para outra pasta. Escolha a pasta real: {target}")
    if not stat.S_ISDIR(info.st_mode):
        raise DiskError(f"{shown} não é uma pasta.")
    return path


def _reason(error: OSError) -> str:
    if isinstance(error, PermissionError):
        return "sem permissão"
    if isinstance(error, FileNotFoundError):
        return "sumiu durante a análise"
    return error.strerror or type(error).__name__


class _Scan:
    def __init__(self, root: str, progress: Progress, cancel: threading.Event) -> None:
        self.root = root
        self.progress = progress
        self.cancel = cancel
        self.cancelled = False
        self.cluster = _cluster_size(root)
        self.errors: list[str] = []
        self.error_count = 0
        self.links = 0
        self.online_only_logical = 0
        self.files_seen = 0
        self.hard_links: set[tuple[int, int]] = set()
        # (ocupado, desempate, pasta, arquivo): o menor fica no topo e é o primeiro a sair.
        self.largest: list[tuple[int, int, Folder, FileItem]] = []

    def run(self) -> Report:
        top = Folder(_shown(self.root))
        visited = []
        pending = [(top, self.root)]
        while pending:
            folder, path = pending.pop()
            visited.append(folder)
            if self._stopped():
                folder.partial = True
            else:
                self._read(folder, path, pending)
        for folder in reversed(visited):  # cada pasta vem depois da que a contém
            parent = folder.parent
            if parent is not None:
                parent.allocated += folder.allocated
                parent.logical += folder.logical
                parent.file_count += folder.file_count
                parent.partial |= folder.partial
        return Report(
            root=top,
            largest_files=tuple(
                (os.path.join(folder.path(), item.name), item)
                for _, _, folder, item in sorted(self.largest, reverse=True)
            ),
            errors=tuple(self.errors),
            error_count=self.error_count,
            links_skipped=self.links,
            online_only_logical=self.online_only_logical,
            cancelled=self.cancelled,
        )

    def _stopped(self) -> bool:
        self.cancelled = self.cancelled or self.cancel.is_set()
        return self.cancelled

    def _read(self, folder: Folder, path: str, pending: list[tuple[Folder, str]]) -> None:
        self.progress.current = _shown(path)
        self.progress.folders += 1
        direct: list[tuple[int, int, FileItem]] = []
        try:
            with _scandir(path) as entries:
                for number, entry in enumerate(entries, 1):
                    if number % _CHECK_EVERY == 0 and self._stopped():
                        folder.partial = True
                        break
                    try:
                        self._add(entry, folder, direct, pending)
                    except OSError as error:
                        self._failed(folder, entry.path, error)
        except OSError as error:
            self._failed(folder, path, error)
        folder.largest = [item for _, _, item in sorted(direct, reverse=True)]
        folder.other_files = folder.file_count - len(direct)
        folder.other_allocated = folder.allocated - sum(item.allocated for item in folder.largest)

    def _add(
        self,
        entry: os.DirEntry,
        folder: Folder,
        direct: list[tuple[int, int, FileItem]],
        pending: list[tuple[Folder, str]],
    ) -> None:
        info = entry.stat(follow_symlinks=False)
        # Uma junção não é link simbólico e se passa por pasta comum: só is_junction a revela.
        if entry.is_symlink() or entry.is_junction() or _is_surrogate(info):
            self.links += 1
            return
        attributes = _attributes(info)
        if entry.is_dir(follow_symlinks=False):
            child = Folder(entry.name, folder)
            folder.folders.append(child)
            if attributes & _RECALL_ON_OPEN:
                self._failed(child, entry.path, "só existe na nuvem; não foi aberta")
                folder.partial = True
            else:
                pending.append((child, entry.path))
            return
        logical = info.st_size
        online_only = bool(attributes & _ONLINE_ONLY)
        if logical >= _HARD_LINK_MIN and not online_only and self._already_counted(entry.path):
            return
        allocated = self._allocated(entry.path, info, attributes)
        if online_only:
            self.online_only_logical += logical
        folder.file_count += 1
        folder.logical += logical
        folder.allocated += allocated
        self.progress.files += 1
        self.progress.allocated += allocated
        # Só os maiores viram objeto; de milhões de arquivos, o resto fica nas somas.
        among_direct = len(direct) < LARGEST_PER_FOLDER or allocated > direct[0][0]
        among_all = len(self.largest) < LARGEST_FILES or allocated > self.largest[0][0]
        if among_direct or among_all:
            self.files_seen += 1
            order = -self.files_seen
            item = FileItem(entry.name, allocated, logical, online_only)
            if among_direct:
                _keep(direct, (allocated, order, item), LARGEST_PER_FOLDER)
            if among_all:
                _keep(self.largest, (allocated, order, folder, item), LARGEST_FILES)

    def _already_counted(self, path: str) -> bool:
        """Se é outro nome de um arquivo que já entrou na soma."""
        try:
            info = _stat(path, follow_symlinks=False)  # a listagem não traz estes campos
        except OSError:
            return False
        if info.st_nlink < 2:
            return False
        key = (info.st_dev, info.st_ino)
        if key in self.hard_links:
            return True
        self.hard_links.add(key)
        return False

    def _allocated(self, path: str, info: os.stat_result, attributes: int) -> int:
        if not _WINDOWS:
            return info.st_blocks * 512
        if attributes & _RECALL_ON_OPEN:
            return 0
        # Perguntar é lento: só quando o tamanho do conteúdo não diz quanto o arquivo ocupa.
        if attributes & (_ONLINE_ONLY | _SPARSE_OR_COMPRESSED | _REPARSE_POINT):
            size = _size_on_disk(path)
            if size is not None:
                return size
            if attributes & _ONLINE_ONLY:
                return 0
        return -(-info.st_size // self.cluster) * self.cluster

    def _failed(self, folder: Folder, path: str, error: OSError | str) -> None:
        folder.partial = True
        self.error_count += 1
        if len(self.errors) < MAX_ERRORS:
            reason = error if isinstance(error, str) else _reason(error)
            self.errors.append(f"{visible(_shown(path))}: {reason}")


def _keep(heap: list, value: tuple, limit: int) -> None:
    if len(heap) < limit:
        heapq.heappush(heap, value)
    else:
        heapq.heapreplace(heap, value)
