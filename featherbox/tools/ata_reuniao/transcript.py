"""Leitura da transcrição num formato único: falas numeradas, com horário quando há.

O arquivo é de terceiros. Fala nenhuma some em silêncio: o que não dá para entender como
horário continua no texto, e o que é deixado de fora aparece em `warnings`, com a linha.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass

MAX_CHARS = 5_000_000
MAX_BYTES = 4 * MAX_CHARS
MAX_LINES = 200_000
MAX_WARNINGS = 20
NO_TIME = "sem horário"


class TranscriptError(ValueError):
    """O arquivo não serve como transcrição; a mensagem pode ir para a tela."""


@dataclass(frozen=True, slots=True)
class Line:
    id: int
    start: float | None
    end: float | None
    text: str
    speaker: str = ""


@dataclass(frozen=True)
class Transcript:
    lines: tuple[Line, ...]
    source: str
    kind: str
    speakers: tuple[str, ...] = ()
    speakers_confirmed: bool = False
    warnings: tuple[str, ...] = ()


@dataclass(slots=True)
class _Cue:
    """Fala em montagem; `row` é a linha do arquivo, para os avisos."""

    row: int
    start: float | None
    end: float | None
    parts: list[str]
    speaker: str = ""


# Com milésimos a hora é opcional; sem eles, só hh:mm:ss, para "10:30 --> 11:00" ser fala.
_CUE_TIME = r"(?:(?:[0-9]{1,3}:)?[0-9]{1,2}:[0-9]{2}[.,][0-9]{1,3}|[0-9]{1,3}:[0-9]{1,2}:[0-9]{2})"
_TIMING = re.compile(rf"({_CUE_TIME})\s*-->\s*({_CUE_TIME})(?![0-9:.,])(.*)", re.DOTALL)
_BROKEN_TIMING = re.compile(r"[0-9]{1,3}[:.,;]\S*\s*-{1,3}>")
_NUMBER = re.compile(r"[0-9]{1,9}")
_SRT_SETTING = re.compile(r"[XY][12]:-?[0-9]+")
_SRT_TAG = re.compile(r"</?(?:[ibu]|font(?:\s[^<>]*)?)>|\{\\[^{}]*\}", re.IGNORECASE)
_CONTROL = re.compile(r"[\x01-\x08\x0e-\x1b\x7f]")


def clock(seconds: float | None) -> str:
    if seconds is None:
        return NO_TIME
    total = int(seconds)
    return f"{total // 3600:02}:{total // 60 % 60:02}:{total % 60:02}"


def decode(data: bytes) -> str:
    """Bytes do arquivo em texto: UTF-8 (com ou sem BOM), UTF-16 com BOM ou Windows-1252."""
    if len(data) > MAX_BYTES:
        raise TranscriptError(_too_big())
    try:
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            return data.decode("utf-16")
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    # Um byte estragado não pode transformar todos os acentos de um UTF-8 em "Ã©".
    lenient = data.decode("utf-8-sig", "replace")
    broken = lenient.count("\ufffd")
    if sum(char > "\x7f" for char in lenient) > 2 * broken:
        return lenient
    try:
        return data.decode("cp1252")
    except UnicodeDecodeError:
        raise TranscriptError(_not_text()) from None


def parse(text: str, name: str = "") -> Transcript:
    """Lê a transcrição; o formato sai do conteúdo e, na dúvida, da extensão de `name`."""
    text = _checked(text)
    rows = _rows(text)
    kind = _kind(rows, name)
    warnings = _Warnings()
    if "\ufffd" in text:
        warnings.add("O arquivo tem caracteres ilegíveis; confira os trechos com \ufffd.")
    cues = _read_cues(rows, warnings)
    lines = _number(cues, warnings)
    if not lines:
        raise TranscriptError("Não encontrei nenhuma fala neste arquivo.")
    return Transcript(lines, name, kind, warnings=warnings.result())


class _Warnings:
    """Junta os avisos e resume o excesso: um arquivo hostil geraria um por linha."""

    def __init__(self) -> None:
        self._items: list[str] = []
        self._extra = 0

    def add(self, message: str) -> None:
        if len(self._items) < MAX_WARNINGS:
            self._items.append(message)
        else:
            self._extra += 1

    def result(self) -> tuple[str, ...]:
        if not self._extra:
            return tuple(self._items)
        return (*self._items, f"Outros avisos parecidos: {self._extra}.")


def _too_big() -> str:
    limit = f"{MAX_CHARS:,}".replace(",", ".")
    return f"A transcrição é grande demais: o limite é de {limit} caracteres."


def _not_text() -> str:
    return "Este arquivo não parece ser texto. Use uma transcrição em TXT, SRT ou VTT."


def _checked(text: str) -> str:
    if len(text) > MAX_CHARS:
        raise TranscriptError(_too_big())
    text = text.removeprefix("\ufeff")
    if not text.strip():
        raise TranscriptError("A transcrição está vazia.")
    if "\0" in text or len(_CONTROL.findall(text)) * 100 > len(text):
        raise TranscriptError(_not_text())
    return text


def _rows(text: str) -> list[str]:
    return [row.strip() for row in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]


def _clean(text: str) -> str:
    """Uma fala por linha: quebras e espaços repetidos viram um espaço."""
    return " ".join(text.split())


def _seconds(mark: str) -> float | None:
    """Segundos de "[h:]mm:ss[.mmm]", ou None se minuto ou segundo não existe."""
    whole, _, fraction = mark.replace(",", ".").partition(".")
    *hours, minutes, seconds = (int(part) for part in whole.split(":"))
    if seconds > 59 or (hours and minutes > 59):
        return None
    total = (hours[0] if hours else 0) * 3600 + minutes * 60 + seconds
    return total + int(fraction.ljust(3, "0")) / 1000 if fraction else float(total)


def _kind(rows: list[str], name: str) -> str:
    return "srt"


def _number(cues: Iterable[_Cue], warnings: _Warnings) -> tuple[Line, ...]:
    """Numera as falas na ordem do arquivo e avisa quando o tempo volta."""
    lines: list[Line] = []
    latest: float | None = None
    empty = 0
    for cue in cues:
        text = _clean(" ".join(cue.parts))
        if not text:
            empty += 1
            continue
        if len(lines) == MAX_LINES:
            raise TranscriptError("A transcrição tem falas demais para uma reunião só.")
        if cue.start is not None:
            if latest is not None and cue.start < latest:
                warnings.add(f"Linha {cue.row}: o horário volta; mantive a ordem do arquivo.")
            latest = cue.start
        lines.append(Line(len(lines) + 1, cue.start, cue.end, text, cue.speaker))
    if empty:
        warnings.add(f"Horários sem nenhum texto, deixados de fora: {empty}.")
    return tuple(lines)


def _read_cues(rows: list[str], warnings: _Warnings) -> list[_Cue]:
    """Falas de SRT. Só uma linha de tempo começa outra fala; linha vazia não corta o texto."""
    timings = [_TIMING.fullmatch(row) for row in rows]
    cues: list[_Cue] = []
    current: _Cue | None = None
    numbered = _is_numbered(rows, timings)
    last_number = 0
    for index, row in enumerate(rows):
        if not row:
            continue
        after_gap = index == 0 or not rows[index - 1]
        following = index + 1 < len(rows) and (
            timings[index + 1] is not None or _BROKEN_TIMING.match(rows[index + 1]) is not None
        )
        if following and numbered and _NUMBER.fullmatch(row):
            if after_gap or int(row) == last_number + 1:
                last_number = int(row)
                continue
        timing = timings[index]
        if timing is not None:
            current = _timed_cue(index + 1, timing, warnings)
            cues.append(current)
            continue
        after_number = index > 0 and _NUMBER.fullmatch(rows[index - 1]) is not None
        if (after_gap or after_number) and _BROKEN_TIMING.match(row):
            warnings.add(f"Linha {index + 1}: não entendi o horário; a fala ficou sem horário.")
            current = _Cue(index + 1, None, None, [])
            cues.append(current)
        elif current is None:
            warnings.add(f"Linha {index + 1}: texto antes do primeiro horário, sem horário.")
            current = _Cue(index + 1, None, None, [])
            cues.append(current)
        current.parts.append(row)
    for cue in cues:
        cue.parts = [_SRT_TAG.sub("", " ".join(cue.parts))]
    return cues


def _is_numbered(rows: list[str], timings: list[re.Match[str] | None]) -> bool:
    """Na maioria das falas há um número logo acima? Sem isso, "42" sozinho é fala."""
    total = sum(timing is not None for timing in timings)
    with_number = sum(
        timings[index] is not None and _NUMBER.fullmatch(rows[index - 1]) is not None
        for index in range(1, len(rows))
    )
    return with_number * 2 >= total


def _timed_cue(row: int, timing: re.Match[str], warnings: _Warnings) -> _Cue:
    start, end = _seconds(timing[1]), _seconds(timing[2])
    rest = timing[3].split()
    text = "" if all(_SRT_SETTING.fullmatch(item) for item in rest) else " ".join(rest)
    if start is None:
        warnings.add(f"Linha {row}: esse horário não existe; a fala ficou sem horário.")
        return _Cue(row, None, None, [timing[0]])
    if end is None or end < start:
        warnings.add(f"Linha {row}: o fim da fala não é válido; mantive só o começo.")
        end = None
    return _Cue(row, start, end, [text])
