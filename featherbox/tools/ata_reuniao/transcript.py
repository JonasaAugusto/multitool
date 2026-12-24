"""Leitura da transcrição num formato único: falas numeradas, com horário quando há.

O arquivo é de terceiros. Fala nenhuma some em silêncio: o que não dá para entender como
horário continua no texto, e o que é deixado de fora aparece em `warnings`, com a linha.
"""

import html
import math
import re
import unicodedata
from collections import Counter, defaultdict, deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace

MAX_CHARS = 5_000_000
MAX_BYTES = 4 * MAX_CHARS
MAX_LINES = 200_000
# As marcas de horário alongam o texto: o que coube na leitura tem de caber na edição.
MAX_EDIT_CHARS = MAX_CHARS + 20 * MAX_LINES
MAX_WARNINGS = 20
MAX_SECONDS = 1000 * 3600
NO_TIME = "sem horário"
NO_SPEAKER = "não identificado"
MIN_MENTIONS = 2  # "Obs:" aparece uma vez; quem participa costuma falar mais de uma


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
_TEXT_TIME = r"(?:[0-9]{1,3}:)?[0-9]{1,3}:[0-9]{2}(?:[.,][0-9]{1,3})?"
_BRACKETS = re.compile(
    rf"[\[(]\s*({_TEXT_TIME})(?:\s*(?:-->|[-–—])\s*({_TEXT_TIME}))?\s*[\])](?:\s*[-–—](?=\s))?(.*)",
    re.DOTALL,
)
# Sem colchetes, só hh:mm:ss: "14:30 - almoço" é hora do dia, não ponto da gravação.
_BARE = re.compile(
    r"([0-9]{1,3}:[0-9]{2}:[0-9]{2}(?:[.,][0-9]{1,3})?)(?:\s*[-–—](?=\s|$)|(?=\s|$))(.*)", re.DOTALL
)
_ALMOST_TIME = re.compile(r"[\[(]\s*[0-9]+:[0-9a-zA-Z:.,]*\s*[\])|]|[0-9]+:[0-9]+:[0-9]+")
# Horário do formato editável; a pessoa, quando há, vai dentro dos colchetes.
_MARK = re.compile(
    rf"\[({NO_TIME}|{_TEXT_TIME})(?:\s*\|\s*([^\[\]]*))?\](.*)", re.DOTALL | re.IGNORECASE
)
_NUMBER = re.compile(r"[0-9]{1,9}")
_SRT_SETTING = re.compile(r"[XY][12]:-?[0-9]+")
_VTT_SETTING = re.compile(r"(?:vertical|line|position|size|align|region):\S+")
_VTT_HEADER = re.compile(r"(?:Kind|Language)\s*:.*|X-TIMESTAMP-MAP\s*=.*", re.IGNORECASE)
_VTT_TAG = re.compile(
    r"</?(?:[ibuc]|ruby|rt|lang)(?:\.[^\s<>]*)?(?:\s[^<>]*)?>|<(?:[0-9]+:)?[0-9]+:[0-9]{2}\.[0-9]{3}>"
)
_VTT_VOICE = re.compile(r"<v(?:\.[^\s<>]*)?(?:\s([^<>]*))?>|</v>")
_ENTITY = re.compile(r"&(?:#[0-9]{1,7}|#[xX][0-9a-fA-F]{1,6}|[A-Za-z][A-Za-z0-9]{1,31});")
_SRT_TAG = re.compile(r"</?(?:[ibu]|font(?:\s[^<>]*)?)>|\{\\[^{}]*\}", re.IGNORECASE)
# Começos de linha que parecem nome e não são. Sem acento e em minúsculas.
_NOT_PEOPLE = frozenset(
    """
    acao acoes agenda anexo anexos assunto atencao aviso conclusao contexto data decisao decisoes
    definicao detalhe duvida encaminhamento encaminhamentos exemplo fim fonte hora horario
    importante inicio item link local meta motivo nota notas objetivo objetivos obs observacao
    observacoes opcao participantes pauta pendencia pendencias pergunta perguntas ponto pontos
    prazo prazos presentes problema projeto proximo proximos questao resposta resultado resumo
    responsavel responsaveis reuniao risco riscos solucao tarefa tarefas tema titulo topico total
    transcricao valor
    """.split()
)
_LINKS = frozenset({"da", "das", "de", "do", "dos", "e"})
_CONTROL = re.compile(r"[\x01-\x08\x0e-\x1b\x7f]")


def clock(seconds: float | None) -> str:
    if seconds is None:
        return NO_TIME
    total = int(seconds)
    return f"{total // 3600:02}:{total // 60 % 60:02}:{total % 60:02}"


def speaker_name(line: Line) -> str:
    """Nome para mostrar; sem marca nem confirmação, "não identificado"."""
    return line.speaker or NO_SPEAKER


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
    cues = _read_txt(rows, warnings) if kind == "txt" else _read_cues(rows, kind, warnings)
    lines = _number(cues, warnings)
    if not lines:
        raise TranscriptError("Não encontrei nenhuma fala neste arquivo.")
    speakers, confirmed = _people(lines)
    return Transcript(lines, name, kind, speakers, confirmed, warnings.result())


def from_segments(segments: Sequence[tuple[float, float, str]]) -> Transcript:
    """Falas do Whisper. O áudio não diz quem falou: nenhuma vem com pessoa."""
    warnings = _Warnings()
    cues = []
    for row, (start, end, text) in enumerate(segments, 1):
        first = _valid(start)
        last = _valid(end)
        if first is None or (last is not None and last < first):
            last = None
        cues.append(_Cue(row, first, last, [text]))
    return Transcript(_number(cues, warnings), "", "audio", warnings=warnings.result())


def to_editable(transcript: Transcript) -> str:
    """Uma fala por linha: "[hh:mm:ss] texto" ou "[hh:mm:ss | Pessoa] texto"."""
    return "\n".join(
        f"[{clock(line.start)}{f' | {line.speaker}' if line.speaker else ''}] {line.text}"
        for line in transcript.lines
    )


def from_editable(text: str, original: Transcript | None = None) -> Transcript:
    """Lê o texto editado. Linha sem marca entra sem horário; texto vazio dá zero falas.

    A marca só tem segundos. Com `original`, a fala que mantém a marca recupera os
    milésimos e o fim. O `original` não muda: serve para desfazer a edição.
    """
    if len(text) > MAX_EDIT_CHARS:
        raise TranscriptError(_too_big())
    warnings = _Warnings()
    cues = [_edited_cue(number, row, warnings) for number, row in enumerate(_rows(text), 1) if row]
    lines = _number([cue for cue in cues if cue.parts[0]], warnings)
    if original is not None:
        lines = _with_times(lines, original.lines)
    speakers, confirmed = _people(lines)
    if original is not None and not confirmed:
        said = {_prefix(line.text)[0] for line in lines}
        kept = (name for name in original.speakers if name in said)
        speakers = tuple(dict.fromkeys((*kept, *speakers)))
    return Transcript(
        lines,
        original.source if original else "",
        original.kind if original else "txt",
        speakers,
        confirmed,
        warnings.result(),
    )


def with_speakers(transcript: Transcript, confirmed: bool) -> Transcript:
    """Aplica a resposta do usuário sobre `speakers`.

    Confirmado, "Ana: oi" vira a fala "oi" de Ana. Sem confirmação, o nome fica (ou volta)
    no texto e ninguém é apontado como autor.
    """
    names = set(transcript.speakers)
    lines = []
    for line in transcript.lines:
        name, rest = _prefix(line.text)
        if not confirmed and line.speaker:
            line = replace(line, text=f"{line.speaker}: {line.text}", speaker="")
        elif confirmed and not line.speaker and rest and name in names:
            line = replace(line, text=rest, speaker=name)
        lines.append(line)
    return replace(transcript, lines=tuple(lines), speakers_confirmed=confirmed and bool(names))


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


def _unescape(text: str) -> str:
    return _ENTITY.sub(lambda match: html.unescape(match[0]), text)


def _person(name: str) -> str:
    """Nome numa linha só e sem os sinais que o formato editável usa em volta dele."""
    return _clean(name.translate(str.maketrans("[]:", "()-")))


def _people(lines: Iterable[Line]) -> tuple[tuple[str, ...], bool]:
    """Pessoas marcadas, já confirmadas; sem nenhuma marca, só sugestões tiradas do texto."""
    lines = tuple(lines)
    marked = tuple(dict.fromkeys(line.speaker for line in lines if line.speaker))
    if marked:
        return marked, True
    mentions = Counter(
        name for name, rest in (_prefix(line.text) for line in lines) if rest and _is_name(name)
    )
    return tuple(name for name, count in mentions.items() if count >= MIN_MENTIONS), False


def _prefix(text: str) -> tuple[str, str]:
    """Separa "Ana: oi" em nome e fala; sem dois-pontos seguidos de espaço, nada."""
    name, colon, rest = text.partition(": ")
    return (name, rest) if colon else ("", "")


def _is_name(text: str) -> bool:
    words = text.split()
    if len(text) > 60 or not 1 <= len(words) <= 6:
        return False
    plain = unicodedata.normalize("NFD", words[0].lower())
    if "".join(char for char in plain if char.isalpha()) in _NOT_PEOPLE:
        return False
    return words[0][0].isupper() and all(
        word in _LINKS or word.isdigit() or (word[0].isupper() and _is_word(word)) for word in words
    )


def _is_word(word: str) -> bool:
    return all(char.isalnum() or char in "'’.-" for char in word)


def _seconds(mark: str) -> float | None:
    """Segundos de "[h:]mm:ss[.mmm]", ou None se minuto ou segundo não existe."""
    whole, _, fraction = mark.replace(",", ".").partition(".")
    *hours, minutes, seconds = (int(part) for part in whole.split(":"))
    if seconds > 59 or (hours and minutes > 59):
        return None
    total = (hours[0] if hours else 0) * 3600 + minutes * 60 + seconds
    return total + int(fraction.ljust(3, "0")) / 1000 if fraction else float(total)


def _valid(seconds: float) -> float | None:
    seconds = float(seconds)
    return seconds if math.isfinite(seconds) and 0 <= seconds < MAX_SECONDS else None


def _edited_cue(number: int, row: str, warnings: _Warnings) -> _Cue:
    mark = _MARK.fullmatch(row)
    if mark is None:
        if _ALMOST_TIME.match(row):
            warnings.add(f"Linha {number}: não entendi o horário; a fala ficou sem horário.")
        return _Cue(number, None, None, [row])
    speaker, text = _person(mark[2] or ""), mark[3].strip()
    if mark[1].lower() == NO_TIME:
        return _Cue(number, None, None, [text], speaker)
    start = _seconds(mark[1])
    if start is None:
        warnings.add(f"Linha {number}: esse horário não existe; a fala ficou sem horário.")
        return _Cue(number, None, None, [row])
    return _Cue(number, start, None, [text], speaker)


def _with_times(lines: tuple[Line, ...], originals: tuple[Line, ...]) -> tuple[Line, ...]:
    """Devolve a cada fala o tempo exato da original: primeiro a igual, depois a da mesma marca."""
    same: defaultdict[tuple[str, str], deque[Line]] = defaultdict(deque)
    for line in originals:
        same[clock(line.start), line.text].append(line)
    found: dict[int, Line] = {}
    used: set[int] = set()
    for line in lines:
        options = same.get((clock(line.start), line.text))
        if options:
            found[line.id] = options.popleft()
            used.add(found[line.id].id)
    left: defaultdict[str, deque[Line]] = defaultdict(deque)
    for line in originals:
        if line.start is not None and line.id not in used:
            left[clock(line.start)].append(line)
    for line in lines:
        options = left.get(clock(line.start))
        if line.id not in found and options:
            found[line.id] = options.popleft()
    return tuple(
        replace(line, start=found[line.id].start, end=found[line.id].end)
        if line.id in found
        else line
        for line in lines
    )


def _kind(rows: list[str], name: str) -> str:
    first = next(row for row in rows if row)
    if first.split(None, 1)[0] == "WEBVTT" or name.lower().endswith(".vtt"):
        return "vtt"
    if name.lower().endswith(".srt") or any(_TIMING.fullmatch(row) for row in rows):
        return "srt"
    return "txt"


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


def _read_txt(rows: list[str], warnings: _Warnings) -> list[_Cue]:
    """Cada linha é uma fala; horário sozinho na linha vale para a fala seguinte."""
    cues: list[_Cue] = []
    waiting: tuple[int, float | None, float | None] | None = None
    unused = 0
    for number, row in enumerate(rows, 1):
        if not row:
            continue
        start, end, speaker, text, found = _split_time(row, number, warnings)
        if found and not text:
            unused += waiting is not None
            waiting = (number, start, end)
            continue
        if waiting is not None:
            if found:
                unused += 1
            else:
                _, start, end = waiting
            waiting = None
        cues.append(_Cue(number, start, end, [text], speaker))
    unused += waiting is not None
    if unused:
        warnings.add(f"Horários sem nenhum texto, deixados de fora: {unused}.")
    return cues


def _split_time(
    row: str, number: int, warnings: _Warnings
) -> tuple[float | None, float | None, str, str, bool]:
    """Começo, fim, pessoa, texto e se havia horário no começo da linha."""
    mark = _MARK.fullmatch(row)
    if mark is not None and (mark[2] is not None or mark[1].lower() == NO_TIME):
        start = None if mark[1].lower() == NO_TIME else _seconds(mark[1])
        if start is not None or mark[1].lower() == NO_TIME:
            return start, None, _person(mark[2] or ""), mark[3].strip(), True
    timed = _BRACKETS.fullmatch(row)
    if timed is not None:
        start, end, text = _seconds(timed[1]), _seconds(timed[2] or timed[1]), timed[3]
        if start is not None:
            if timed[2] is None:
                end = None
            elif end is None or end < start:
                warnings.add(f"Linha {number}: o fim da fala não é válido; mantive só o começo.")
                end = None
            return start, end, "", text.strip(), True
    bare = _BARE.fullmatch(row)
    if bare is not None:
        start = _seconds(bare[1])
        if start is not None:
            return start, None, "", bare[2].strip(), True
    if _ALMOST_TIME.match(row):
        warnings.add(f"Linha {number}: não entendi o horário; a fala ficou sem horário.")
    return None, None, "", row, False


def _read_cues(rows: list[str], kind: str, warnings: _Warnings) -> list[_Cue]:
    """Falas de SRT e VTT. Só linha de tempo começa outra fala; linha vazia não corta o texto."""
    timings = [_TIMING.fullmatch(row) for row in rows]
    if kind == "vtt":
        rows = _without_blocks(rows, timings, warnings)
    cues: list[_Cue] = []
    current: _Cue | None = None
    setting = _VTT_SETTING if kind == "vtt" else _SRT_SETTING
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
        if following and kind == "vtt" and after_gap and not _NUMBER.fullmatch(row):
            # Pela norma é o identificador da fala, mas pode ser texto mal separado.
            if " " in row or not any(char.isdigit() for char in row):
                warnings.add(f"Linha {index + 1}: nome do trecho deixado de fora.")
            continue
        timing = timings[index]
        if timing is not None:
            current = _timed_cue(index + 1, timing, setting, warnings)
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
    if kind == "vtt":
        return [voice for cue in cues for voice in _voices(cue)]
    for cue in cues:
        cue.parts = [_SRT_TAG.sub("", " ".join(cue.parts))]
    return cues


def _without_blocks(
    rows: list[str], timings: list[re.Match[str] | None], warnings: _Warnings
) -> list[str]:
    """Esvazia cabeçalho, estilo e comentário do VTT, sem mudar o número das linhas."""
    kept = list(rows)
    block = ""
    started = False
    notes = 0
    for index, row in enumerate(rows):
        opens = index == 0 or not rows[index - 1]
        if not row:
            block = ""
        elif timings[index] is not None:
            block = ""
            started = True
        elif opens and not started and row.split(None, 1)[0] == "WEBVTT":
            block = "header"
            kept[index] = ""
        elif opens and not started and row in ("STYLE", "REGION"):
            block = "style"
        elif opens and row.split(None, 1)[0] == "NOTE":
            block = "note"
            notes += 1
        if block in ("style", "note") or (block == "header" and _VTT_HEADER.fullmatch(row)):
            kept[index] = ""
    if notes:
        warnings.add(f"Comentários do arquivo (NOTE) deixados de fora: {notes}.")
    return kept


def _voices(cue: _Cue) -> list[_Cue]:
    """Separa a fala por pessoa marcada com <v>; só essa marca diz quem falou."""
    text = _VTT_TAG.sub("", " ".join(cue.parts))
    found: list[_Cue] = []
    speaker = ""
    position = 0
    for mark in _VTT_VOICE.finditer(text):
        found.append(_Cue(cue.row, cue.start, cue.end, [text[position : mark.start()]], speaker))
        speaker = _person(_unescape(mark[1] or ""))
        position = mark.end()
    found.append(_Cue(cue.row, cue.start, cue.end, [text[position:]], speaker))
    for voice in found:
        voice.parts = [_unescape(voice.parts[0])]
    return [voice for voice in found if voice.parts[0].strip()] or found[:1]


def _is_numbered(rows: list[str], timings: list[re.Match[str] | None]) -> bool:
    """Na maioria das falas há um número logo acima? Sem isso, "42" sozinho é fala."""
    total = sum(timing is not None for timing in timings)
    with_number = sum(
        timings[index] is not None and _NUMBER.fullmatch(rows[index - 1]) is not None
        for index in range(1, len(rows))
    )
    return with_number * 2 >= total


def _timed_cue(
    row: int, timing: re.Match[str], setting: re.Pattern[str], warnings: _Warnings
) -> _Cue:
    start, end = _seconds(timing[1]), _seconds(timing[2])
    rest = timing[3].split()
    text = "" if all(setting.fullmatch(item) for item in rest) else " ".join(rest)
    if start is None:
        warnings.add(f"Linha {row}: esse horário não existe; a fala ficou sem horário.")
        return _Cue(row, None, None, [timing[0]])
    if end is None or end < start:
        warnings.add(f"Linha {row}: o fim da fala não é válido; mantive só o começo.")
        end = None
    return _Cue(row, start, end, [text])
