"""A ata pronta, em Markdown ou texto puro (só biblioteca padrão).

O que as pessoas disseram e o que a IA escreveu entram como texto: nada vira formatação ou link.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from .edits import Overview, is_edited
from .minutes import Minutes
from .transcript import NO_SPEAKER, NO_TIME, Transcript
from .verify import DECISION, PENDING, TASK, UNCHECKED, ItemOfMinutes

SECTIONS = ((DECISION, "Decisões"), (TASK, "Tarefas"), (PENDING, "Pendências"))
KIND_NAMES = {DECISION: "decisão", TASK: "tarefa", PENDING: "pendência"}
NO_PROOF = "Sem trecho que comprove"
NOTICE = (
    "Gerada por IA a partir da transcrição. Cada trecho foi conferido por busca literal: isso "
    "prova que foi dito, não que a IA entendeu certo. Os resumos não têm essa prova. Revise antes "
    "de usar."
)

STALE = "os itens da ata mudaram depois que este resumo foi escrito"

_SPECIAL = re.compile(r"([\\`*_{}\[\]<>#|~!$])")
_LIST = re.compile(r"^(\d*)([-+=.)])")
_LINK = re.compile(r":(?=//)|(?<=\bwww)\.", re.IGNORECASE)


def to_markdown(minutes: Minutes, transcript: Transcript, overview: Overview | None = None) -> str:
    return _render(minutes, transcript, overview, _escape, markdown=True)


def to_text(minutes: Minutes, transcript: Transcript, overview: Overview | None = None) -> str:
    return _render(minutes, transcript, overview, _one_line, markdown=False)


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _escape(text: str) -> str:
    text = _SPECIAL.sub(r"\\\1", _one_line(text)).replace("&", "&amp;")
    return _LINK.sub(lambda match: "\\" + match[0], text)


def _render(
    minutes: Minutes,
    transcript: Transcript,
    overview: Overview | None,
    plain: Callable[[str], str],
    *,
    markdown: bool,
) -> str:
    def title(text: str) -> str:
        return f"## {text}" if markdown else text.upper()

    received = len(minutes.summaries)
    lines = ["# Ata de reunião" if markdown else "ATA DE REUNIÃO", ""]
    if minutes.missing:
        total = received + len(minutes.missing)
        alert = f"ATA INCOMPLETA: {received} de {total} partes da reunião. Faltam:"
        lines += [f"**{alert}**" if markdown else alert, ""]
        lines += [f"- {plain(label)}: {plain(reason)}" for label, reason in minutes.missing]
        lines.append("")
    if transcript.source:
        lines += [f"Transcrição: {plain(transcript.source)}", ""]
    lines += [NOTICE, ""]
    if notes := (*transcript.warnings, *minutes.warnings):
        lines += [title("Avisos"), "", *(f"- {plain(note)}" for note in notes), ""]

    if overview is not None:
        lines += [title("Resumo único, escrito pela IA, sem prova"), ""]
        for paragraph in filter(str.strip, overview.text.splitlines()):
            text = plain(paragraph)
            # Num começo de linha, "- " e "1. " virariam lista.
            lines += [_LIST.sub(r"\1\\\2", text) if markdown else text, ""]
        notes = (*overview.warnings, *((STALE,) if overview.stale else ()))
        lines += [*(f"- Atenção: {plain(note)}" for note in notes), *([""] if notes else [])]

    lines += [title("Resumo por parte"), ""]
    for part in minutes.summaries:
        lines.append(f"- {plain(part.label)}: {plain(part.text) or 'sem resumo'}")
        lines += [f"  - Atenção: {plain(note)}" for note in part.warnings]
    if not received:
        lines.append("Nenhuma parte foi recebida.")
    lines.append("")

    nothing = "Nada nas partes recebidas." if minutes.missing else "Nada registrado."
    for kind, name in SECTIONS:
        chosen = [item for item in minutes.items if item.proven and item.kind == kind]
        lines += [title(name), ""]
        for item in chosen:
            lines += _item(item, transcript, plain)
        lines += [] if chosen else [nothing]
        lines.append("")

    lines += [title(NO_PROOF), ""]
    unproven = [item for item in minutes.items if not item.proven]
    if unproven:
        lines += ["A IA afirmou o que segue, mas a prova não foi encontrada na transcrição.", ""]
    for item in unproven:
        lines += _item(item, transcript, plain)
    lines += [] if unproven else [nothing]
    return "\n".join(lines) + "\n"


def _item(item: ItemOfMinutes, transcript: Transcript, plain: Callable[[str], str]) -> list[str]:
    proof = item.proof
    if not item.proven:
        lines = [f"- {plain(f'[{UNCHECKED}]')} ({KIND_NAMES[item.kind]}) {plain(item.text)}"]
        if item.owner != NO_SPEAKER:  # só o usuário preenche: sem prova, o da IA é recusado
            lines.append(f"  - Responsável: {plain(item.owner)}")
        if item.due:
            lines.append(f"  - Prazo: {plain(item.due)}")
        lines.append(f"  - Trecho alegado pela IA: “{plain(proof.quote)}”")
    else:
        when = f"{NO_TIME}, fala {proof.line}" if proof.when == NO_TIME else proof.when
        lines = [f"- {plain(f'[{when}]')} {plain(item.text)}"]
        if item.kind == TASK or item.owner != NO_SPEAKER:
            lines.append(f"  - Responsável: {plain(item.owner)}")
        if item.due:
            said = "" if is_edited(item) else ", como foi dito"
            lines.append(f"  - Prazo{said}: {plain(item.due)}")
        lines.append(f"  - Trecho{_speakers(item, transcript, plain)}: “{plain(proof.quote)}”")
    return lines + [f"  - Atenção: {plain(note)}" for note in item.warnings]


def _speakers(item: ItemOfMinutes, transcript: Transcript, plain: Callable[[str], str]) -> str:
    """Quem falou, só com marca no arquivo ou confirmação."""
    if not transcript.speakers_confirmed:
        return ""
    cited = transcript.lines[item.proof.line - 1 : item.proof.last_line]
    names = dict.fromkeys(line.speaker for line in cited if line.speaker)
    return f" ({', '.join(map(plain, names))})" if names else ""
