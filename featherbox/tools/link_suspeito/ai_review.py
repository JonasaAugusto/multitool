"""Segunda opinião da IA: texto minimizado, recusa de segredos e leitura da resposta.

O texto analisado foi escrito, quase sempre, por quem quer enganar. Ele vai isolado e como dado, e a
resposta também não é confiável: ela pode subir o grau da análise local, nunca baixar.
"""

from __future__ import annotations

import re

from featherbox_kit.sensitive import find_sensitive

from .findings import InputError, drop_hidden, unlink, visible
from .logic import Analysis

MAX_BODY = 4000
MAX_OUTGOING = 20_000
MAX_ITEMS = 20  # links e anexos citados

_WEB_START = r"[a-z][a-z0-9+.\-]{0,20}:[/\\]+"
_LINK = re.compile(
    rf"(?:{_WEB_START}|\bwww\.)[^\s<>\"']+"
    r"|(?<![\w.\-@])(?:[\w\-]{1,63}\.){1,8}[^\W\d_]{2,24}(?::\d{1,5})?[/\\?#][^\s<>\"']*",
    re.IGNORECASE,
)
_LINK_PARTS = re.compile(
    rf"((?:{_WEB_START})?)([^/\\?#]*)([^?#]*)((?:\?[^#]*)?)((?:#.*)?)", re.IGNORECASE | re.DOTALL
)
# Endereços sem site, como mailto: e javascript:. O que vem depois pode ser qualquer coisa.
_OTHER_LINK = re.compile(r"\b(mailto|tel|sms|javascript|data|file|blob):[^\s<>\"']+", re.IGNORECASE)
_MAILBOX = re.compile(r"[^\s@<>\"'(),:;\[\]=/\\]{1,200}(@|%40)(?=[\w\[])", re.IGNORECASE)
_NAME = re.compile(r"[A-Za-z][A-Za-z_\-]{0,19}")
_UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.IGNORECASE)
# CPF, telefone, cartão e outros números, com ou sem pontuação no meio.
_NUMBER = re.compile(r"\d(?:[ .\-/()]{0,2}\d){5,}")
_IPV4 = re.compile(r"(?:\d{1,3}\.){3}\d{1,3}")
_DATE = re.compile(r"\d{1,2}/\d{1,2}/\d{4}")


def _is_token(part: str) -> bool:
    """Pedaço do caminho que parece código de uma pessoa ou sessão, e não palavras."""
    digits = sum(char.isdigit() for char in part)
    return (
        _UUID.search(part) is not None
        or any(
            len(run) >= 25 or (len(run) >= 12 and any(char.isdigit() for char in run))
            for run in re.findall(r"[A-Za-z0-9]+", part)
        )
        or (len(part) >= 30 and digits >= 4 and part.lower() != part)
    )


def _mask_query(query: str) -> str:
    masked = []
    for item in re.split("[&;]", query)[:MAX_ITEMS]:
        name, equals, _ = item.partition("=")
        masked.append(f"{name}=…" if equals and _NAME.fullmatch(name) else "…")
    return "&".join(masked)


def _mask_link(match: re.Match[str]) -> str:
    start, server, path, query, fragment = _LINK_PARTS.fullmatch(match[0]).groups()
    if "@" in server:
        server = "***@" + server.rpartition("@")[2]
    pieces = []
    for part in re.split(r"([/\\])", path):
        part, extra, _ = part.partition(";")
        pieces.append(("…" if _is_token(part) else part) + (";…" if extra else ""))
    return "".join(
        (
            start,
            server,
            *pieces,
            f"?{_mask_query(query[1:])}" if len(query) > 1 else query,
            "#…" if len(fragment) > 1 else fragment,
        )
    )


def _mask_number(match: re.Match[str]) -> str:
    number = match[0]
    return number if _IPV4.fullmatch(number) or _DATE.fullmatch(number) else "#"


def mask(text: str) -> str:
    """Tira o que identifica alguém ou dá acesso a algo, e nenhum endereço vira link."""
    text = _OTHER_LINK.sub(r"\1:…", text)
    text = _LINK.sub(_mask_link, text)
    text = _MAILBOX.sub(r"***\1", text)
    return unlink(_NUMBER.sub(_mask_number, text))


def prepare(analysis: Analysis, message_text: str = "") -> str:
    """Texto para a pessoa ler, corrigir e só então enviar. Nada é enviado aqui.

    ``message_text`` é o corpo do e-mail; sem ele, vale o que a análise guardou. Nomes de pessoas e
    endereços de casa escritos no corpo não são reconhecidos: por isso o texto é mostrado antes.
    """
    if analysis.kind == "link":
        lines = [f"Link: {analysis.subject}"]
        if analysis.domain:
            lines.append(f"Quem controla o link: {analysis.domain}")
    else:
        lines = [f"Assunto: {analysis.subject}", f"Remetente: {analysis.sender}"]
    if analysis.findings:
        lines += ["", "Indícios da análise local:"]
        lines += [f"- {item.title}: {item.evidence}" for item in analysis.findings]
    if analysis.kind == "email":
        # O tamanho do anexo não ajuda e pode identificar o arquivo.
        attachments = [f"{item.rpartition(', ')[0]})" for item in analysis.attachments]
        for title, items in (("Links", analysis.links), ("Anexos", attachments)):
            shown = list(dict.fromkeys(mask(item) for item in items))[:MAX_ITEMS]
            if shown:
                lines += ["", f"{title}:", *(f"- {item}" for item in shown)]
    head = mask("\n".join(lines))
    body = mask(message_text or analysis.text).strip()
    if not body:
        return head
    if len(body) > MAX_BODY:
        body = body[: MAX_BODY - 1] + "…"
    body = "\n".join(visible(line, MAX_BODY) for line in body.splitlines())
    return f"{head}\n\nMensagem:\n{body}"


class SecretFound(InputError):
    """O texto parece conter senha ou chave. A mensagem diz onde, sem mostrar o valor."""


def check_outgoing(text: str) -> None:
    """Recusa o texto final se houver segredo reconhecido. Não reconhece todos."""
    if not text.strip():
        raise InputError("O texto está vazio.")
    if len(text) > MAX_OUTGOING:
        raise InputError(f"O texto passa do limite de {MAX_OUTGOING} caracteres.")
    # Um caractere invisível no meio de "senha" enganaria o detector, mas não quem lê.
    found = {(item.line, item.kind) for item in find_sensitive(text)}
    found |= {(item.line, item.kind) for item in find_sensitive(drop_hidden(text))}
    if found:
        places = "; ".join(f"linha {line}: {kind}" for line, kind in sorted(found)[:5])
        raise SecretFound(
            f"Nada foi enviado: o texto parece ter senha ou chave ({places}). Apague e tente de "
            "novo."
        )
