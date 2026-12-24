"""Aplica a prévia, desfaz e recupera um lote interrompido.

Todo lote passa por duas fases: primeiro cada arquivo ganha um nome provisório, depois o final.
Assim as trocas em círculo e as mudanças só de maiúsculas não precisam de cuidado especial. Se
algo falha, os passos dados são desfeitos na ordem inversa, e o destino nunca é substituído.
"""

from __future__ import annotations

import contextlib
import os
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

from featherbox_kit.files import FileError, exclusive, patiently

from . import moves, names, plan
from .journal import DONE, LOST, RUNNING, UNDONE, Batch, Entry, Journal, RenameError, new_batch

ORIGINAL, TEMPORARY, NEW, MISSING = "original", "provisório", "novo", "sumiu"
_SECOND_LOOK = 0.5  # segundos até conferir de novo um arquivo em uso (pode ser o antivírus)
_TURN = 1.0  # segundos de espera por outro programa que esteja renomeando
_LISTED = 5  # quantos arquivos citar numa mensagem
_NEW_PREVIEW = "Nada foi renomeado; faça a prévia de novo."
_NOT_FOUND = "não encontrado na pasta"
_REFUSED = "O sistema recusou a mudança de nome."

Progress = Callable[[float], None]


@dataclass(frozen=True)
class Found:
    """Onde um arquivo do lote está agora; ``name`` é ``""`` se ele não foi encontrado."""

    entry: Entry
    place: str
    name: str


@dataclass(frozen=True)
class Outcome:
    """O que aconteceu. ``complete`` diz se o pedido foi atendido por inteiro.

    ``renamed`` é quantos arquivos mudaram de nome, ``undone`` diz se todos estão com o nome
    original e ``failed`` traz (nome, motivo) dos que não ficaram como pedido.
    """

    renamed: int
    undone: bool
    message: str
    failed: tuple[tuple[str, str], ...] = ()
    complete: bool = False


@dataclass(frozen=True)
class _Move:
    entry: Entry
    source: str
    target: str


class _Stopped(Exception):
    """Um passo falhou ou o usuário cancelou; os anteriores já foram desfeitos."""

    def __init__(self, reason: str, name: str = "") -> None:
        super().__init__(reason)
        self.name = name


def rename(
    preview: plan.Plan,
    journal: Journal,
    *,
    cancel: threading.Event | None = None,
    on_progress: Progress | None = None,
) -> Outcome:
    """Renomeia o lote inteiro ou nada.

    Levanta ``RenameError`` se a pasta mudou depois da prévia ou se há lote pendente, e
    ``FileError`` se o diário não puder ser gravado: nos dois casos, nenhum arquivo foi tocado.
    """
    if not preview.ready:
        raise RenameError("A prévia não tem mudanças ou tem linhas bloqueadas.")
    with _alone():
        _set_aside_lost(journal)
        batch = new_batch(_checked(preview))
        journal.begin(batch)
        wanted = [_Move(entry, entry.old, entry.new) for entry in batch.entries]
        try:
            _shift(wanted, cancel, on_progress)
        except _Stopped as stop:
            return _after_failed_rename(batch, journal, stop)
        except BaseException:  # Ctrl+C ou defeito: os nomes já voltaram, ou o lote fica pendente
            if all(item.place == ORIGINAL for item in inspect(batch)):
                with contextlib.suppress(Exception):
                    journal.forget(batch)
            raise
        total = len(batch.entries)
        message = f"{_files(total)} {_plural(total, 'renomeado', 'renomeados')}."
        return Outcome(total, False, message + _record(journal, batch, DONE), complete=True)


def finish(
    batch: Batch,
    journal: Journal,
    *,
    cancel: threading.Event | None = None,
    on_progress: Progress | None = None,
) -> Outcome:
    """Leva um lote interrompido até os nomes novos, ou deixa tudo como estava."""
    if batch.state != RUNNING:
        raise RenameError("Só um lote interrompido pode ser concluído.")
    with _alone():
        found = inspect(batch)
        lost = [item for item in found if item.place == MISSING]
        if lost:
            message = "Não dá para concluir: há arquivos que não foram encontrados. Nada mudou."
            return Outcome(0, False, message, tuple((item.entry.old, _NOT_FOUND) for item in lost))
        moving = [_Move(item.entry, item.name, item.entry.new) for item in found]
        moving = [move for move in moving if move.source != move.target]
        journal.mark(batch, RUNNING)  # pode ter sido apagado do diário
        try:
            _shift(moving, cancel, on_progress)
        except _Stopped as stop:
            return _after_failed_resume(batch, journal, found, stop, RUNNING)
        message = "O lote foi concluído." + _record(journal, batch, DONE)
        return Outcome(len(moving), False, message, complete=True)


def undo(
    batch: Batch,
    journal: Journal,
    *,
    only_possible: bool = False,
    cancel: threading.Event | None = None,
    on_progress: Progress | None = None,
) -> Outcome:
    """Devolve os nomes originais, também depois de uma queda ou de um desfazer parcial.

    Se algum arquivo não puder voltar, nada muda; com ``only_possible``, os outros voltam. Só é
    tocado o arquivo cujo identificador é o do diário.
    """
    with _alone():
        found = inspect(batch)
        interrupted = batch.state == RUNNING or any(item.place == TEMPORARY for item in found)
        failed = _cannot_return(found)
        if failed and not only_possible:
            message = "Nada foi desfeito: há arquivos que não podem voltar ao nome original."
            return Outcome(0, False, message, tuple(failed.values()))
        moving = [
            _Move(item.entry, item.name, item.entry.old)
            for item in found
            if item.place in (TEMPORARY, NEW) and item.entry not in failed
        ]
        if moving:
            # Gravado antes de mexer: uma queda daqui em diante deixa o lote pendente.
            batch = journal.mark(batch, RUNNING)
            try:
                _shift(moving, cancel, on_progress)
            except _Stopped as stop:
                state = RUNNING if interrupted else DONE
                return _after_failed_resume(batch, journal, found, stop, state)
        places = {item.place for item in inspect(batch)}
        # Quem ficou com o nome novo ainda pode voltar depois; com o provisório, precisa voltar.
        state = RUNNING if TEMPORARY in places else DONE if NEW in places else UNDONE
        note = _record(journal, batch, state) if state != batch.state else ""
        if failed:
            message = f"{_returned(len(moving))}; {_files(len(failed))} não."
        elif moving:
            message = f"{_returned(len(moving))}."
        else:
            message = "Não havia o que desfazer: os arquivos já estão com o nome original."
        return Outcome(
            len(moving), not failed, message + note, tuple(failed.values()), complete=not failed
        )


def inspect(batch: Batch) -> list[Found]:
    """Onde está cada arquivo do lote agora, sem mudar nada.

    O arquivo só é reconhecido na pasta de antes, com um dos três nomes do diário e com o
    identificador anotado. Movido ou trocado por outro, consta como "sumiu".
    """
    listings: dict[Path, set[str]] = {}
    return [_locate(entry, listings) for entry in batch.entries]


def _locate(entry: Entry, listings: dict[Path, set[str]]) -> Found:
    if entry.folder not in listings:
        listings[entry.folder] = _listing(entry.folder)
    options = ((TEMPORARY, entry.temporary), (NEW, entry.new), (ORIGINAL, entry.old))
    for place, name in options:
        # A listagem diz as maiúsculas de verdade; consultar "Foto.jpg" também acharia "foto.JPG".
        if name in listings[entry.folder]:
            with contextlib.suppress(OSError):
                if _is(entry, os.lstat(moves.native(entry.folder / name))):
                    return Found(entry, place, name)
    return Found(entry, MISSING, "")


def _listing(folder: Path) -> set[str]:
    try:
        return set(os.listdir(moves.native(folder)))
    except OSError:
        return set()


def _is(entry: Entry, info: os.stat_result) -> bool:
    """Se é o arquivo do diário. O conteúdo pode ter sido editado, se houver identificador."""
    if info.st_dev != entry.volume:
        return False
    if entry.file_id:
        return info.st_ino == entry.file_id
    return (info.st_size, info.st_mtime_ns) == (entry.size, entry.modified)


# -- antes de começar -------------------------------------------------------


@contextlib.contextmanager
def _alone() -> Iterator[None]:
    """Um lote por vez neste computador: sem isso, um programa desfaria o que outro ainda faz."""
    # Na pasta temporária, para não criar nada na pasta do usuário nem depender do diário.
    target = Path(tempfile.gettempdir()) / "renomear_lote"
    with contextlib.ExitStack() as stack:
        try:
            stack.enter_context(exclusive(target, timeout=_TURN))
        except FileError as error:
            raise RenameError(
                "Outra janela ou programa ainda está renomeando arquivos. Espere terminar e tente "
                "de novo."
            ) from error
        yield


def _set_aside_lost(journal: Journal) -> None:
    """Um lote pendente de outra máquina, vindo de um backup, não pode impedir os daqui."""
    pending = journal.pending()
    if pending and all(item.place == MISSING for item in inspect(pending)):
        journal.mark(pending, LOST)


def _checked(preview: plan.Plan) -> list[Entry]:
    """O que vai para o diário, depois de conferir que nada mudou desde a prévia."""
    changing = [row for row in preview.rows if row.status == plan.CHANGES]
    listings: dict[Path, set[str]] = {}
    for row in changing:
        folder, name = row.item.path.parent, row.item.path.name
        if folder not in listings:
            listings[folder] = _listing(folder)
        if name not in listings[folder] or not _untouched(row.item):
            raise RenameError(f'"{names.visible(name)}" mudou depois da prévia. {_NEW_PREVIEW}')
        try:
            name.encode()
        except UnicodeEncodeError:
            raise RenameError(
                f'O nome "{names.visible(name)}" tem um caractere inválido e não poderia ser '
                "anotado para desfazer. Nada foi renomeado; tire esse arquivo do lote."
            ) from None
    again = plan.build(
        [row.item for row in preview.rows],
        {row.item.path: row.new_name for row in changing},
        allow_extension=True,
    )
    for row in again.rows:
        if row.status == plan.BLOCKED:
            name = names.visible(row.item.path.name)
            raise RenameError(
                f'A pasta mudou depois da prévia. "{name}": {row.reason} {_NEW_PREVIEW}'
            )
    stable = _openable([row.item.path for row in changing])
    entries = []
    seen: dict[tuple[int, ...], str] = {}
    for row in changing:
        item = row.item
        file_id = item.file_id if stable[item.path] else 0
        name = names.visible(item.path.name)
        mark = (item.volume, file_id) if file_id else (item.volume, 0, item.size, item.modified)
        if mark in seen:
            why = (
                "são o mesmo arquivo com dois nomes"
                if file_id
                else "têm o mesmo tamanho e a mesma data, e este disco não permite distingui-los"
            )
            raise RenameError(
                f'"{seen[mark]}" e "{name}" {why}. Nada foi renomeado; deixe só um deles no lote.'
            )
        seen[mark] = name
        entries.append(
            Entry(
                item.path.parent,
                item.path.name,
                "",
                row.new_name,
                item.volume,
                file_id,
                item.size,
                item.modified,
            )
        )
    return entries


def _untouched(item: plan.Item) -> bool:
    try:
        info = os.lstat(moves.native(item.path))
    except OSError:
        return False
    now = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
    return now == (item.volume, item.file_id, item.size, item.modified)


def _openable(paths: Iterable[Path]) -> dict[Path, bool]:
    """Confere que todos podem mudar de nome; o valor diz se o identificador é estável."""
    stable: dict[Path, bool] = {}
    refused: dict[Path, OSError] = {}
    for path in paths:
        try:
            stable[path] = moves.stable_ids(path)
        except OSError as error:
            refused[path] = error
    if refused:
        time.sleep(_SECOND_LOOK)
        for path in list(refused):
            with contextlib.suppress(OSError):
                stable[path] = moves.stable_ids(path)
                del refused[path]
    if refused:
        first = next(iter(refused.values()))
        listed = _quoted([path.name for path in refused])
        if all(moves.in_use(error) for error in refused.values()):
            raise RenameError(
                f"Em uso por outro programa: {listed}. Nada foi renomeado; feche o programa e "
                "tente de novo."
            ) from first
        raise RenameError(f"O sistema não deixa renomear: {listed}. Nada foi renomeado.") from first
    return stable


# -- as duas fases ----------------------------------------------------------


def _shift(
    wanted: Sequence[_Move], cancel: threading.Event | None, on_progress: Progress | None
) -> None:
    """Leva cada arquivo de ``source`` a ``target``, passando pelo nome provisório.

    Levanta ``_Stopped`` depois de desfazer o que deu, e qualquer outra exceção também só sai
    depois disso.
    """
    steps = [
        _Move(move.entry, move.source, move.entry.temporary)
        for move in wanted
        if move.source != move.entry.temporary
    ]
    steps += [_Move(move.entry, move.entry.temporary, move.target) for move in wanted]
    try:
        with moves.held(move.entry.folder / move.source for move in wanted):
            _take(steps, cancel, on_progress)
    except OSError as error:  # só ao segurar os arquivos: nenhum nome mudou
        raise _Stopped("Um arquivo do lote está em uso por outro programa.") from error


def _take(steps: list[_Move], cancel: threading.Event | None, on_progress: Progress | None) -> None:
    """Dá os passos em ordem. Se algo falhar, desfaz os já dados, ainda com os arquivos seguros."""
    tried: list[_Move] = []
    try:
        for step in steps:
            if cancel is not None and cancel.is_set():
                raise _Stopped("Cancelado.")
            tried.append(step)  # antes: uma interrupção pode chegar logo depois da troca
            _step(step)
            if on_progress is not None:
                on_progress(len(tried) / len(steps))
    except BaseException as error:
        _step_back(tried)
        if isinstance(error, OSError | moves.Changed) and tried:
            raise _Stopped(_reason(error, tried[-1]), tried[-1].entry.old) from error
        raise


def _step(step: _Move) -> None:
    source, target = step.entry.folder / step.source, step.entry.folder / step.target
    patiently(lambda: moves.move(source, target, lambda info: _is(step.entry, info)), source)


def _step_back(tried: list[_Move]) -> None:
    """Desfaz o que for possível; quem chamou confere depois onde cada arquivo ficou."""
    for step in reversed(tried):
        # O último passo pode não ter acontecido: aí o arquivo não está no destino.
        with contextlib.suppress(OSError, moves.Changed):
            _step(_Move(step.entry, step.target, step.source))


def _reason(error: Exception, step: _Move) -> str:
    if isinstance(error, moves.Changed):
        return "Outro programa trocou o arquivo durante o trabalho."
    if isinstance(error, FileExistsError):
        return f'Outro programa criou "{names.visible(step.target)}" durante o trabalho.'
    if isinstance(error, FileNotFoundError):
        return "O arquivo sumiu durante o trabalho."
    if isinstance(error, OSError) and moves.in_use(error):
        return "O arquivo está em uso por outro programa."
    return _REFUSED


# -- depois de uma falha ----------------------------------------------------


def _after_failed_rename(batch: Batch, journal: Journal, stop: _Stopped) -> Outcome:
    away = _not_at(inspect(batch), {entry: entry.old for entry in batch.entries})
    if away:
        return _stuck(stop, away)
    note = ""
    try:
        journal.forget(batch)
    except Exception:  # o diário pode ser de qualquer tipo, e os arquivos já estão certos
        note = " O histórico não pôde ser atualizado, e o lote aparece como pendente: desfaça-o."
    return Outcome(0, True, f"{_why(stop)} Nenhum nome mudou.{note}", _blamed(stop))


def _after_failed_resume(
    batch: Batch, journal: Journal, before: list[Found], stop: _Stopped, state: str
) -> Outcome:
    away = _not_at(inspect(batch), {item.entry: item.name for item in before if item.name})
    if away:
        return _stuck(stop, away)
    note = _record(journal, batch, state) if state != RUNNING else ""
    return Outcome(0, False, f"{_why(stop)} Tudo ficou como estava antes.{note}", _blamed(stop))


def _not_at(found: list[Found], expected: dict[Entry, str]) -> tuple[tuple[str, str], ...]:
    return tuple(
        (item.entry.old, f'está como "{names.visible(item.name)}"' if item.name else _NOT_FOUND)
        for item in found
        if item.entry in expected and item.name != expected[item.entry]
    )


def _stuck(stop: _Stopped, away: tuple[tuple[str, str], ...]) -> Outcome:
    message = (
        f"{_why(stop)} Nem todos os nomes puderam voltar agora. O lote continua pendente: resolva "
        "o motivo e desfaça-o."
    )
    return Outcome(0, False, message, away)


def _why(stop: _Stopped) -> str:
    return f'"{names.visible(stop.name)}": {stop}' if stop.name else str(stop)


def _blamed(stop: _Stopped) -> tuple[tuple[str, str], ...]:
    return ((stop.name, str(stop)),) if stop.name else ()


def _record(journal: Journal, batch: Batch, state: str) -> str:
    """Grava o estado final. A falha vira aviso: os arquivos já estão certos."""
    try:
        journal.mark(batch, state)
    except Exception:  # o diário pode ser de qualquer tipo
        return (
            " O histórico não pôde ser atualizado, e o lote aparece como pendente: conclua-o ou "
            "desfaça-o."
        )
    return ""


# -- desfazer ---------------------------------------------------------------


def _cannot_return(found: list[Found]) -> dict[Entry, tuple[str, str]]:
    """Os arquivos que não podem voltar ao nome original, com o motivo."""
    failed = {item.entry: (item.entry.old, _NOT_FOUND) for item in found if item.place == MISSING}
    by_folder: dict[Path, list[Found]] = {}
    for item in found:
        if item.place != MISSING:
            by_folder.setdefault(item.entry.folder, []).append(item)
    for folder, items in by_folder.items():
        returning = {item.name: item for item in items if item.place != ORIGINAL}
        waiting = {os.path.normcase(item.entry.old): item for item in returning.values()}
        staying = [name for name in _listing(folder) if name not in returning]
        # Quem não volta continua ocupando o nome atual, o que pode impedir outro.
        while staying:
            name = staying.pop()
            item = waiting.pop(os.path.normcase(name), None)
            if item is not None:
                why = f'o nome original agora é de "{names.visible(name)}"'
                failed[item.entry] = (item.entry.old, why)
                staying.append(item.name)
    return failed


# -- textos -----------------------------------------------------------------


def _plural(count: int, one: str, many: str) -> str:
    return one if count == 1 else many


def _files(count: int) -> str:
    return f"{count:,} {_plural(count, 'arquivo', 'arquivos')}".replace(",", ".")


def _returned(count: int) -> str:
    return f"{_files(count)} {_plural(count, 'voltou', 'voltaram')} ao nome original"


def _quoted(found: list[str]) -> str:
    listed = ", ".join(f'"{names.visible(name)}"' for name in found[:_LISTED])
    return listed + (f" e mais {len(found) - _LISTED}" if len(found) > _LISTED else "")
