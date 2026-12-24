"""Tarefas em arquivo de calendário iCalendar (RFC 5545), só com a biblioteca padrão.

Cada tarefa com prazo vira um evento de dia inteiro: os calendários mais usados importam eventos
(VEVENT), e nem todos importam tarefas (VTODO). Não há alarme nem convidado.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from . import logic
from .logic import Task, TaskError, due_date

FORMATS = {**logic.FORMATS, "ics": "Calendário (.ics)"}
REIMPORT_NOTE = (
    "Ao gerar de novo sem fechar a tela, cada tarefa mantém o identificador, mesmo editada. Nem "
    "todo calendário atualiza o evento ao importar: alguns criam outro ou ignoram o arquivo. "
    "Tarefa retirada daqui não é apagada de lá."
)
TIMEZONE = "America/Sao_Paulo"
_LINE_BYTES = 75  # limite da norma, sem contar o CRLF
_PRIORITIES = {"alta": 1, "média": 5, "baixa": 9}
_BREAKS = re.compile("\r\n|[\n\r\x0b\x0c\x85\u2028\u2029]")


def to_ics(tasks: Sequence[Task], *, now: datetime) -> tuple[bytes, tuple[Task, ...]]:
    """O arquivo e as tarefas que ficaram fora dele, por não terem uma data que exista.

    O mesmo UID com SEQUENCE maior ou, empatado, DTSTAMP mais novo é a versão atual do evento; se o
    calendário a troca ou cria outro ao importar, é decisão dele.

    ``now`` precisa ter fuso. O prazo é um dia, sem hora nem fuso: não muda de data em lugar nenhum.
    """
    if now.tzinfo is None:
        raise ValueError("A data e hora de geração precisa ter fuso.")
    stamp = f"{now.astimezone(UTC):%Y%m%dT%H%M%SZ}"
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Extrator de tarefas//PT-BR",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-TIMEZONE:{TIMEZONE}",
    ]
    left_out = []
    seen: Counter[str] = Counter()
    for task in tasks:
        due = due_date(task.due)
        if due is None:
            left_out.append(task)
            continue
        uid = task.uid or _content_uid(task)
        seen[uid] += 1
        if seen[uid] > 1:  # a mesma tarefa repetida na lista: a norma exige identificador único
            uid += f"-{seen[uid]}"
        lines += [
            "BEGIN:VEVENT",
            f"UID:{uid}@tarefas.invalid",  # ".invalid" nunca é o domínio de alguém
            f"SEQUENCE:{task.revision}",
            f"DTSTAMP:{stamp}",
            f"DTSTART;VALUE=DATE:{due:%Y%m%d}",
            f"DTEND;VALUE=DATE:{due + timedelta(days=1):%Y%m%d}",
            f"SUMMARY:{_escape(task.title)}",
            f"DESCRIPTION:{_escape(_description(task))}",
            f"PRIORITY:{_PRIORITIES.get(task.priority, 5)}",
            "TRANSP:TRANSPARENT",
            "END:VEVENT",
        ]
    if len(left_out) == len(tasks):
        raise TaskError(
            "Nenhuma tarefa marcada tem prazo com data: não há o que pôr no calendário."
        )
    lines.append("END:VCALENDAR")
    return "".join(f"{_fold(line)}\r\n" for line in lines).encode("utf-8"), tuple(left_out)


def report(tasks: Sequence[Task], left_out: Sequence[Task]) -> str:
    """O que entrou, o que ficou de fora e quantos dos que entraram ainda pedem conferência."""
    inside = [task for task in tasks if due_date(task.due)]
    text = f"No calendário: {len(inside)} tarefa(s)."
    if left_out:
        names = "; ".join(task.title for task in left_out[:10])
        more = f" e mais {len(left_out) - 10}" if len(left_out) > 10 else ""
        text += f" Sem data, ficaram de fora {len(left_out)}: {names}{more}."
    if doubts := sum(bool(task.issues) for task in inside):
        text += f" Ainda por conferir no arquivo: {doubts}."
    return text


def _content_uid(task: Task) -> str:
    """Para tarefa criada fora de ``logic``, sem identidade: igual só enquanto ela não muda."""
    key = repr((task.title, task.priority, task.due, task.owner, task.details, task.source))
    return hashlib.sha256(key.encode("utf-8", "replace")).hexdigest()[:32]


def _description(task: Task) -> str:
    lines = [task.details, f"Prioridade: {task.priority}"]
    if task.owner:
        lines.append(f"Responsável: {task.owner}")
    if task.source:
        lines.append(f"Trecho: “{task.source}”")
    if task.issues:
        lines.append(f"Conferir: {'; '.join(task.issues)}")
    return "\n".join(filter(None, lines))


def _escape(text: str) -> str:
    """Nenhum texto consegue abrir outra linha, e portanto outra propriedade ou outro evento."""
    text = _BREAKS.sub("\n", text.encode("utf-8", "replace").decode("utf-8")).replace("\t", " ")
    text = "".join(c for c in text if c == "\n" or unicodedata.category(c) != "Cc")
    text = text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    return text.replace("\n", "\\n")


def _fold(line: str) -> str:
    """Quebra em linhas de até 75 bytes, sem separar o que se lê como um caractere só."""
    pieces, current, size = [], "", 0
    for cluster in _clusters(line):
        length = len(cluster.encode("utf-8"))
        if size + length > _LINE_BYTES:
            pieces.append(current)
            current, size = "", 1  # o espaço que marca a continuação
        current += cluster
        size += length
    return "\r\n ".join([*pieces, current])


def _clusters(text: str) -> list[str]:
    """Letra com os acentos soltos dela, emoji composto, bandeira e escape ficam inteiros."""
    clusters: list[str] = []
    for char in text:
        last = clusters[-1] if clusters else ""
        glued = last and (
            last == "\\"
            or last[-1] == "\u200d"
            or char == "\u200d"
            or unicodedata.category(char) in ("Mn", "Me")
            or "\U0001f3fb" <= char <= "\U0001f3ff"
            or (len(last) == 1 and _is_flag_letter(last) and _is_flag_letter(char))
        )
        if glued and len((last + char).encode("utf-8")) < _LINE_BYTES:
            clusters[-1] += char
        else:
            clusters.append(char)
    return clusters


def _is_flag_letter(char: str) -> bool:
    return "\U0001f1e6" <= char <= "\U0001f1ff"
