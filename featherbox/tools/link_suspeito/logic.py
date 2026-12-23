"""Análise local de links e e-mails suspeitos: indícios explicados e um veredito em graus.

Nada usa a rede. A falta de indícios nunca é apresentada como garantia.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from . import links, message
from .findings import Finding, InputError, merge

__all__ = [
    "LIMITS", "MAX_BYTES", "NOTHING", "SOME", "STRONG", "SUSPECT", "VERDICTS", "Analysis",
    "Finding", "InputError", "advice", "analyze_email", "analyze_link", "verdict",
]  # fmt: skip

MAX_BYTES = message.MAX_BYTES

NOTHING = "Nenhum indício encontrado"
SOME = "Alguns indícios"
SUSPECT = "Suspeito"
STRONG = "Muito suspeito"
VERDICTS = (NOTHING, SOME, SUSPECT, STRONG)  # do mais leve ao mais grave

LIMITS = (
    "A análise lê só o texto: não abre o link, não consulta listas de golpes e não sabe quem é o "
    "dono do site. Golpes bem feitos passam, e mensagens verdadeiras podem ter indícios."
)
_ADVICE = {
    NOTHING: "Isso NÃO significa que é seguro: muitos golpes passam por esta análise sem deixar "
    "sinal. Confirme por outro canal antes de clicar.",
    SOME: "Podem ter explicação comum. Na dúvida, confirme por outro canal antes de clicar.",
    SUSPECT: "Não clique nem responda antes de confirmar por outro canal.",
    STRONG: "Não clique, não responda e não informe dados. Procure a empresa pelo canal oficial.",
}


@dataclass(frozen=True)
class Analysis:
    """Todos os textos já estão em forma de mostrar, sem caracteres de controle."""

    kind: str  # "link" ou "email"
    subject: str  # o endereço ou o assunto
    verdict: str
    findings: tuple[Finding, ...]
    links: tuple[str, ...]
    warnings: tuple[str, ...]
    domain: str = ""  # quem controla o link
    sender: str = ""
    attachments: tuple[str, ...] = ()
    text: str = ""  # começo do corpo do e-mail; é a única que tem quebras de linha


def verdict(findings: Sequence[Finding]) -> str:
    """Grau pela maior gravidade e pela quantidade."""
    count = {level: sum(item.level == level for item in findings) for level in (1, 2, 3)}
    if count[3] or count[2] >= 3:
        return STRONG
    if count[2] or count[1] >= 3:
        return SUSPECT
    return SOME if findings else NOTHING


def advice(grade: str) -> str:
    """O que fazer diante de um grau."""
    return _ADVICE[grade]


def analyze_link(text: str) -> Analysis:
    """Indícios de um endereço, como ele costuma ser colado. ``InputError`` se não for um."""
    report = links.inspect(text)
    findings = merge(report.findings)
    return Analysis(
        "link",
        report.subject,
        verdict(findings),
        findings,
        (report.subject,),
        report.warnings,
        domain=report.domain,
    )


def analyze_email(data: bytes) -> Analysis:
    """Indícios de um e-mail salvo em ``.eml``. ``InputError`` se não for um ou for grande."""
    report = message.inspect(data)
    return Analysis(
        "email",
        report.subject,
        verdict(report.findings),
        report.findings,
        report.links,
        report.warnings,
        sender=report.sender,
        attachments=report.attachments,
        text=report.text,
    )
