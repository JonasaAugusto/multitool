"""Leitura dos arquivos e prévia dos nomes novos. Nada é renomeado aqui.

Só nomes e atributos são lidos, nunca o conteúdo: numa pasta do OneDrive, abrir um arquivo o
baixaria.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import names

MAX_ITEMS = 5000
CHANGES, SAME, BLOCKED = "muda", "igual", "bloqueado"
_HIDDEN_OR_SYSTEM = 0x2 | 0x4
_REPARSE_POINT = 0x400
_NAME_SURROGATE = 0x20000000  # a entrada só aponta para outro lugar (junção, link)
_RECALL_ON_OPEN = 0x40000  # só existe na nuvem: até consultar já poderia baixar
_WARNINGS = {
    "missing": ("1 item não foi encontrado.", "{} itens não foram encontrados."),
    "unreadable": ("1 pasta não pôde ser lida.", "{} pastas não puderam ser lidas."),
    "link": ("1 atalho ou junção ficou de fora.", "{} atalhos ou junções ficaram de fora."),
    "folder": ("1 subpasta ficou de fora.", "{} subpastas ficaram de fora."),
    "hidden": (
        "1 item oculto ou do sistema ficou de fora.",
        "{} itens ocultos ou do sistema ficaram de fora.",
    ),
    "cloud": (
        "1 item que só está na nuvem ficou de fora.",
        "{} itens que só estão na nuvem ficaram de fora.",
    ),
    "other": (
        "1 item que não é arquivo comum ficou de fora.",
        "{} itens que não são arquivos comuns ficaram de fora.",
    ),
}
_scandir = os.scandir


@dataclass(frozen=True)
class Item:
    """Um arquivo como estava na leitura; ``modified`` é em nanossegundos."""

    path: Path
    volume: int
    file_id: int
    size: int
    modified: int


@dataclass(frozen=True)
class Row:
    """Uma linha da prévia. ``reason`` explica o bloqueio ou avisa de algo que mudou no pedido."""

    item: Item
    new_name: str
    status: str
    reason: str = ""


@dataclass(frozen=True)
class Plan:
    rows: tuple[Row, ...]

    @property
    def changes(self) -> int:
        return sum(row.status == CHANGES for row in self.rows)

    @property
    def ready(self) -> bool:
        """Se há o que renomear e nenhuma linha impede."""
        return self.changes > 0 and all(row.status != BLOCKED for row in self.rows)


def collect(paths: Sequence[Path], *, recursive: bool = False) -> tuple[list[Item], list[str]]:
    """Lê os arquivos escolhidos e os de dentro das pastas escolhidas, em ordem natural.

    Devolve os arquivos e avisos sobre o que ficou de fora. As subpastas só entram com
    ``recursive``; atalhos e junções nunca são seguidos.
    """
    reader = _Reader(recursive)
    for path in paths:
        reader.choose(Path(os.path.abspath(path)))
    return reader.items, reader.warnings()


def build(
    items: Iterable[Item], new_names: Mapping[Path, str], *, allow_extension: bool = False
) -> Plan:
    """Monta a prévia de ``items``, lidos por ``collect``.

    Arquivo sem nome em ``new_names`` fica como está e continua ocupando o nome dele. Trocas entre
    arquivos do lote (A vira B e B vira A) são permitidas.
    Sem ``allow_extension``, a extensão atual é mantida, até nas maiúsculas, e a linha avisa.
    """
    rows = [_row(item, new_names.get(item.path), allow_extension) for item in items]
    by_folder: dict[Path, list[int]] = {}
    for index, row in enumerate(rows):
        by_folder.setdefault(row.item.path.parent, []).append(index)
    for folder, indexes in by_folder.items():
        _check_folder(rows, indexes, _entries(folder))
    return Plan(tuple(rows))


def _row(item: Item, wanted: str | None, allow_extension: bool) -> Row:
    """A linha sem olhar os outros arquivos."""
    current = item.path.name
    if wanted is None or wanted == current:
        return Row(item, current, SAME)
    new = names.normal(wanted)
    if reason := names.problem(new):
        return Row(item, new, BLOCKED, reason)
    extension = names.split_name(current)[1]
    if extension and names.same_name(new, extension):
        return Row(item, new, BLOCKED, "O nome ficou vazio: sobrou só a extensão.")
    notice = ""
    if not allow_extension:
        kept = _keep_extension(new, extension)
        if current.startswith(".") and not extension and kept != new:
            reason = "O nome todo deste arquivo conta como extensão; permita mudá-la para renomear."
            return Row(item, new, BLOCKED, reason)
        if kept != new:
            notice = "A extensão original foi mantida."
        new = kept
    elif not names.same_name(names.split_name(new)[1], extension):
        notice = "A extensão vai mudar, e o arquivo pode não abrir com o programa de sempre."
    if new == current:
        return Row(item, current, SAME, notice)
    if reason := names.problem(new) or names.path_problem(item.path, new):
        return Row(item, new, BLOCKED, reason)
    return Row(item, new, CHANGES, notice)


def _keep_extension(new: str, extension: str) -> str:
    """``new`` com a extensão original no lugar da que ele trouxe, se trouxe alguma."""
    cut = len(new) - len(extension)
    if extension and names.same_name(new[cut:], extension):
        return new[:cut] + names.normal(extension)
    stem, other = names.split_name(new)
    if extension and other[1:].isdecimal():  # "ata v1.2": o final faz parte do nome
        stem = new
    return stem + names.normal(extension)


def _check_folder(rows: list[Row], indexes: list[int], listing: Iterable[str] | None) -> None:
    """Bloqueia, em ``rows``, os conflitos entre os arquivos ``indexes``, todos de uma pasta."""

    def block(index: int, reason: str) -> None:
        rows[index] = replace(rows[index], status=BLOCKED, reason=reason)

    present = set(listing or ())
    for index in indexes:
        if listing is None:
            block(index, "A pasta não pôde ser lida.")
        elif rows[index].item.path.name not in present:
            block(index, "O arquivo não está mais na pasta.")

    wanted: dict[str, list[int]] = {}
    for index in indexes:
        if rows[index].status == CHANGES:
            wanted.setdefault(names.key(rows[index].new_name), []).append(index)
    for rivals in wanted.values():
        for position, index in enumerate(rivals if len(rivals) > 1 else ()):
            other = names.visible(rows[rivals[position == 0]].item.path.name)
            block(index, f'"{other}" receberia o mesmo nome.')

    leaving = {rows[index].item.path.name for index in indexes if rows[index].status == CHANGES}
    staying = [name for name in present if name not in leaving]
    in_batch = {rows[index].item.path.name for index in indexes}
    # Cada linha bloqueada continua ocupando o nome atual, o que pode bloquear a seguinte.
    while staying:
        name = staying.pop()
        for index in wanted.get(names.key(name), ()):
            if rows[index].status == CHANGES:
                why = ", que não vai mudar de nome" if name in in_batch else ""
                block(index, f'O nome já é de "{names.visible(name)}"{why}.')
                staying.append(rows[index].item.path.name)

    keys = {names.key(name) for name in present}
    for index in indexes:
        row = rows[index]
        # Um nome curto do Windows (ARQUIV~1.TXT) não aparece na listagem, mas está ocupado.
        if row.status == CHANGES and "~" in row.new_name and names.key(row.new_name) not in keys:
            if os.path.lexists(row.item.path.with_name(row.new_name)):
                block(index, "O nome já é usado pelo Windows como nome curto de outro arquivo.")


@dataclass
class _Reader:
    recursive: bool
    items: list[Item] = field(default_factory=list)
    _left_out: dict[str, set[Path]] = field(default_factory=dict)
    _over_limit: int = 0
    _unfinished: bool = False  # parou antes de abrir todas as subpastas
    _listings: dict[Path, dict[str, os.DirEntry] | None] = field(default_factory=dict)
    _folders: dict[tuple[int, int], Path] = field(default_factory=dict)
    _visited: set[Path] = field(default_factory=set)
    _seen: set[tuple[Path, str]] = field(default_factory=set)

    def choose(self, path: Path) -> None:
        if path.parent == path:  # raiz de um disco
            self._walk(path)
            return
        listing = self._list(path.parent)
        if listing is None:
            self._skip("unreadable", path.parent)
            return
        entry = _find(listing, path.name)
        if entry is None:
            self._skip("missing", path)
        elif _is_folder(entry):
            self._walk(path)
        else:
            self._add([entry], path.parent)

    def warnings(self) -> list[str]:
        found = []
        for kind, (one, many) in _WARNINGS.items():
            if count := len(self._left_out.get(kind, ())):
                found.append(one if count == 1 else many.format(_thousands(count)))
        if self._over_limit:
            count = _thousands(self._over_limit)
            if self._unfinished:
                count = f"pelo menos {count}"
            limit = _thousands(MAX_ITEMS)
            found.append(f"O limite é de {limit} arquivos por vez; ficaram de fora: {count}.")
        return found

    def _walk(self, root: Path) -> None:
        pending = [root]
        while pending:
            if len(self.items) >= MAX_ITEMS and self._over_limit:
                self._unfinished = True
                return
            folder = pending.pop()
            listing = self._list(folder)
            try:
                folder = self._same_folder(folder)
            except OSError:
                listing = None
            if listing is None:
                self._skip("unreadable", folder)
                continue
            if folder in self._visited:
                continue
            self._visited.add(folder)
            files, subfolders = [], []
            for name in sorted(listing, key=names.natural_key):
                if not _is_folder(listing[name]):
                    files.append(listing[name])
                elif self.recursive:
                    subfolders.append(folder / name)
                else:
                    self._skip("folder", folder / name)
            self._add(files, folder)
            pending.extend(reversed(subfolders))

    def _add(self, entries: Iterable[os.DirEntry], folder: Path) -> None:
        try:
            folder = self._same_folder(folder)
        except OSError:
            self._skip("unreadable", folder)
            return
        for entry in entries:
            path = folder / entry.name
            if (folder, entry.name) in self._seen:
                continue
            self._seen.add((folder, entry.name))
            if reason := _refusal(entry):
                self._skip(reason, path)
                continue
            if len(self.items) >= MAX_ITEMS:
                self._over_limit += 1
                continue
            try:
                # No Windows, o que a listagem traz não inclui o identificador do arquivo.
                info = os.lstat(path)
            except OSError:
                self._skip("missing", path)
                continue
            self.items.append(Item(path, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns))

    def _list(self, folder: Path) -> dict[str, os.DirEntry] | None:
        if folder not in self._listings:
            self._listings[folder] = _entries(folder)
        return self._listings[folder]

    def _same_folder(self, folder: Path) -> Path:
        """A primeira grafia usada para esta pasta: ``C:\\X`` e ``c:\\x`` são uma só."""
        info = os.stat(folder)
        return self._folders.setdefault((info.st_dev, info.st_ino), folder)

    def _skip(self, kind: str, path: Path) -> None:
        self._left_out.setdefault(kind, set()).add(path)


def _entries(folder: Path) -> dict[str, os.DirEntry] | None:
    try:
        with _scandir(folder) as found:
            return {entry.name: entry for entry in found}
    except OSError:
        return None


def _find(listing: dict[str, os.DirEntry], name: str) -> os.DirEntry | None:
    """O item com este nome, que o usuário pode ter escrito com outras maiúsculas."""
    if name in listing or os.name != "nt":
        return listing.get(name)
    return next((entry for entry in listing.values() if entry.name.lower() == name.lower()), None)


def _is_folder(entry: os.DirEntry) -> bool:
    """Se é uma pasta em que se pode entrar. O que não é passa por ``_add``, que avisa."""
    return entry.is_dir(follow_symlinks=False) and not _refusal(entry)


def _refusal(entry: os.DirEntry) -> str:
    """Por que o item fica de fora (uma chave de ``_WARNINGS``), ou ``""``."""
    try:
        info = entry.stat(follow_symlinks=False)
        if entry.is_symlink() or entry.is_junction():
            return "link"
    except OSError:
        return "missing"
    attributes = getattr(info, "st_file_attributes", 0)
    if attributes & _REPARSE_POINT and getattr(info, "st_reparse_tag", 0) & _NAME_SURROGATE:
        return "link"
    if attributes & _HIDDEN_OR_SYSTEM or (os.name != "nt" and entry.name.startswith(".")):
        return "hidden"
    if attributes & _RECALL_ON_OPEN:
        return "cloud"
    return "" if stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode) else "other"


def _thousands(value: int) -> str:
    return f"{value:,}".replace(",", ".")
