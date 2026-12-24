"""A reunião guardada enquanto se trabalha nela, para uma queda não custar horas (sem Qt).

``Drafts`` usa um ``featherbox_kit.data.DataStore`` e guarda uma reunião por vez: a transcrição, o
texto revisado, as respostas pagas da IA e as mudanças feitas na ata. Tudo fica sem máscara; a
proteção é a do lugar em que os dados são gravados.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from featherbox_kit.data import DataStore

from . import minutes
from .edits import Edit, Overview
from .transcript import MAX_BYTES, Line, Transcript, clock, decode, parse, to_editable

NOTICE = "# Aviso: "
CUT = "Transcrição incompleta"  # começo do aviso, aqui e em audio.py
_MEETING, _REVIEW, _ANSWERS, _CHANGES = _KEYS = ("reuniao", "revisao", "respostas", "mudancas")


class SavedError(Exception):
    """O que está guardado não pôde ser lido; a mensagem pode ir para a tela."""


# -- arquivo de texto ----------------------------------------------------------
def is_cut(transcript: Transcript) -> bool:
    """A transcrição parou antes do fim da gravação?"""
    return any(warning.startswith(CUT) for warning in transcript.warnings)


def to_file(transcript: Transcript) -> str:
    """O texto editável com os avisos no começo: a transcrição cortada não pode parecer inteira."""
    notices = [NOTICE + " ".join(warning.split()) for warning in transcript.warnings]
    return "\n".join([*notices, *([""] if notices else []), to_editable(transcript)]) + "\n"


def from_text(text: str, name: str = "") -> Transcript:
    """``parse`` que devolve a ``warnings`` os avisos postos por ``to_file``."""
    rows = text.removeprefix("\ufeff").splitlines(keepends=True)
    count = 0
    while count < len(rows) and rows[count].startswith(NOTICE):
        count += 1
    if not count:
        return parse(text, name)
    found = parse("".join(rows[count:]), name)
    notices = (row.removeprefix(NOTICE).strip() for row in rows[:count])
    return with_warnings(found, notices)


def read_file(path: Path) -> Transcript:
    with path.open("rb") as file:
        data = file.read(MAX_BYTES + 1)
    return from_text(decode(data), path.name)


def with_warnings(transcript: Transcript, first: Iterable[str]) -> Transcript:
    """Põe ``first`` antes dos avisos da transcrição, sem repetir."""
    warnings = tuple(dict.fromkeys(filter(None, (*first, *transcript.warnings))))
    return replace(transcript, warnings=warnings)


# -- transcrição em JSON -------------------------------------------------------
def pack(transcript: Transcript) -> dict[str, Any]:
    return {
        "source": transcript.source,
        "kind": transcript.kind,
        "speakers": list(transcript.speakers),
        "confirmed": transcript.speakers_confirmed,
        "warnings": list(transcript.warnings),
        "lines": [[line.start, line.end, line.text, line.speaker] for line in transcript.lines],
    }


def unpack(data: Any) -> Transcript:
    try:
        lines = tuple(
            Line(number, _time(start), _time(end), _text(text), _text(speaker))
            for number, (start, end, text, speaker) in enumerate(data["lines"], 1)
        )
        return Transcript(
            lines,
            _text(data["source"]),
            _text(data["kind"]),
            tuple(map(_text, data["speakers"])),
            data["confirmed"] is True,
            tuple(map(_text, data["warnings"])),
        )
    except (KeyError, TypeError, ValueError, OverflowError):
        raise SavedError("A reunião guardada não pôde ser lida.") from None


def _text(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError
    return value


def _time(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise TypeError
    return value


# -- o que fica guardado -------------------------------------------------------
@dataclass
class Draft:
    transcript: Transcript  # a de origem, com o aviso de queda, se foi o caso
    text: str  # como está na revisão
    names: tuple[str, ...] = ()  # pessoas confirmadas pelo usuário
    request: minutes.Request | None = None
    personal: bool = True
    edits: dict[str, Edit] = field(default_factory=dict)
    overview: Overview | None = None
    problems: tuple[str, ...] = ()  # o que se perdeu


class Drafts:
    """Uma reunião por vez. Os métodos podem levantar o erro do lugar em que se grava."""

    def __init__(self, data: DataStore) -> None:
        self._data = data

    def exists(self) -> bool:
        return any(self._data.get(key) is not None for key in _KEYS)

    def title(self) -> str:
        """Nome do arquivo e até onde vai, para oferecer a retomada."""
        try:
            found = unpack(self._data.get(_MEETING))
        except SavedError:
            return ""
        return f"{found.source or 'texto colado'}, até {clock(_end(found))}"

    def start(self, transcript: Transcript, *, running: bool = False) -> None:
        """Troca a reunião guardada por esta. ``running``: ainda há áudio para transcrever."""
        with self._data.transaction():
            for key in _KEYS[1:]:
                self._data.delete(key)
            self._data.set(_MEETING, {**pack(transcript), "running": running})

    def review(self, text: str, names: Iterable[str]) -> None:
        self._data.set(_REVIEW, {"text": text, "names": list(names)})

    def answers(self, request: minutes.Request, personal: bool) -> None:
        """Guarda cada resposta paga com a transcrição exata que foi enviada."""
        sent = pack(request.transcript)
        replies = minutes.dump(request)
        self._data.set(_ANSWERS, {"sent": sent, "personal": personal, "replies": replies})

    def changes(self, edits: Mapping[str, Edit], overview: Overview | None) -> None:
        saved = {"edits": {key: asdict(edit) for key, edit in edits.items()}}
        self._data.set(_CHANGES, {**saved, "overview": overview and asdict(overview)})

    def clear(self) -> None:
        with self._data.transaction():
            for key in _KEYS:
                self._data.delete(key)

    def load(self) -> Draft | None:
        if not self.exists():
            return None
        saved = self._data.get(_MEETING)
        found = unpack(saved)
        if saved.get("running"):
            cut = (
                f"{CUT}: o programa fechou antes do fim. Vai só até "
                f"{clock(_end(found))}; para ter o resto, transcreva de novo."
            )
            found = with_warnings(found, [cut])
        draft = Draft(found, to_editable(found))
        problems = []
        review = self._data.get(_REVIEW)
        if review is not None:
            try:
                draft.text = _text(review["text"])
                draft.names = tuple(map(_text, review["names"]))
            except (KeyError, TypeError):
                problems.append("O texto revisado não pôde ser lido; voltou o da transcrição.")
        answers = self._data.get(_ANSWERS)
        if answers is not None:
            try:
                personal = answers["personal"] is not False
                request = minutes.prepare(unpack(answers["sent"]), personal=personal)
                minutes.load(request, answers["replies"])
                draft.request, draft.personal = request, personal
            except (KeyError, TypeError, SavedError, minutes.InputError):
                problems.append("As respostas da IA não puderam ser lidas.")
        changes = self._data.get(_CHANGES)
        if changes is not None and draft.request is not None:
            try:
                draft.edits, draft.overview = _read_changes(changes)
            except (KeyError, TypeError, AttributeError):
                problems.append("As suas mudanças na ata não puderam ser lidas.")
        draft.problems = tuple(problems)
        return draft


def _read_changes(changes: Any) -> tuple[dict[str, Edit], Overview | None]:
    edits = {
        _text(key): Edit(
            _text(edit["text"]), _text(edit["owner"]), _text(edit["due"]), edit["removed"] is True
        )
        for key, edit in changes["edits"].items()
    }
    found = changes["overview"]
    if found is None:
        return edits, None
    warnings = tuple(map(_text, found["warnings"]))
    return edits, Overview(_text(found["text"]), warnings, found["stale"] is True)


def _end(transcript: Transcript) -> float | None:
    times = (line.start if line.end is None else line.end for line in reversed(transcript.lines))
    return next((time for time in times if time is not None), None)
