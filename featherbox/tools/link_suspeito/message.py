"""Indícios de golpe num e-mail salvo em ``.eml``.

A mensagem é só texto para esta análise: o HTML não é desenhado, imagens e folhas de estilo não são
carregadas, programas embutidos não rodam e anexos não são gravados nem abertos. O arquivo pode ter
sido feito para travar quem o lê, então tudo tem teto.
"""

from __future__ import annotations

import email.header
import email.utils
import re
from dataclasses import dataclass
from email.feedparser import BytesFeedParser
from email.message import Message
from email.policy import Compat32

from . import links
from .findings import Finding, InputError, drop_hidden, has_bidi, merge, visible

MAX_BYTES = 25 * 1024 * 1024
MAX_LINES = 1_000_000
MAX_PARTS = 300
MAX_DEPTH = 20
MAX_HEADER = 4000

# Servem a qualquer pessoa: o domínio não diz nada sobre quem escreve.
FREE_MAIL = frozenset(
    "gmail.com googlemail.com outlook.com outlook.com.br hotmail.com hotmail.com.br live.com "
    "msn.com yahoo.com yahoo.com.br ymail.com icloud.com me.com uol.com.br bol.com.br "
    "terra.com.br ig.com.br globo.com proton.me protonmail.com gmx.com aol.com mail.com "
    "zoho.com yandex.com".split()
)
# Empresas que enviam e rastreiam boletins para outras. Golpistas também contratam essas.
MAILERS = frozenset(
    "sendgrid.net amazonses.com mailgun.org mailchimp.com mailchimpapp.net list-manage.com "
    "mcsv.net rsgsv.net mcdlv.net mandrillapp.com sparkpostmail.com exacttarget.com "
    "salesforce.com rdstation.com.br rdstation.com rdstation.email brevo.com sendinblue.com "
    "sendibm1.com hubspotemail.net hs-sites.com mailjet.com klaviyomail.com e-goi.com "
    "dinamize.com locaweb.com.br mlsend.com createsend.com cmail19.com cmail20.com".split()
)


@dataclass(frozen=True)
class Report:
    subject: str
    sender: str
    findings: tuple[Finding, ...]
    links: tuple[str, ...]
    warnings: tuple[str, ...]


class _TooComplexError(Exception):
    pass


class _Policy(Compat32):
    """Política padrão do ``BytesParser``, com teto no tamanho de cada cabeçalho.

    A mais nova (``email.policy.default``) interpreta o cabeçalho por inteiro já na leitura, e falha
    ou fica lenta com um malformado de propósito.
    """

    def header_source_parse(self, sourcelines):
        name, value = super().header_source_parse(sourcelines)
        return name, value[:MAX_HEADER]


class _Part(Message):
    depth = 0

    def attach(self, payload):
        super().attach(payload)
        payload.depth = self.depth + 1
        if payload.depth > MAX_DEPTH:
            raise _TooComplexError


def parse(data: bytes) -> tuple[list[_Part], list[Finding], list[str]]:
    """Partes da mensagem, a principal primeiro. Defeito de formato não interrompe a leitura."""
    if len(data) > MAX_BYTES:
        raise InputError(f"O e-mail passa do limite de {MAX_BYTES // 1024**2} MB.")
    if not data.strip():
        raise InputError("O arquivo está vazio.")
    if max(data.count(b"\n"), data.count(b"\r")) > MAX_LINES:
        raise InputError("O e-mail tem linhas demais para ser analisado.")
    parts: list[_Part] = []

    def create(policy):
        if len(parts) >= MAX_PARTS:
            raise _TooComplexError
        part = _Part(policy)
        parts.append(part)
        return part

    findings, warnings = [], []
    parser = BytesFeedParser(create, policy=_Policy())
    parts.clear()  # ao ser criado, o leitor faz uma parte só para testar a função
    try:
        parser.feed(data)
        parser.close()
    except _TooComplexError:
        warnings.append("Só o começo do e-mail foi analisado: ele tem partes demais.")
        findings.append(
            Finding(
                "too_complex",
                2,
                "Mensagem montada de forma anormal",
                "Tantas partes, umas dentro das outras, não aparecem num e-mail comum e podem "
                "servir para esconder conteúdo dos filtros.",
                f"mais de {MAX_PARTS} partes ou {MAX_DEPTH} níveis",
            )
        )
    if not parts or not parts[0].keys():
        raise InputError("Isto não parece um e-mail salvo em .eml: não há cabeçalho.")
    if any(part.defects for part in parts):
        warnings.append("O e-mail tem erros de formato; algo pode ter ficado de fora da análise.")
    return parts, findings, warnings


def _raw_text(value: object) -> str:
    """Cabeçalho como texto, mesmo com bytes fora da norma."""
    text = str(value) if not isinstance(value, email.header.Header) else _join_chunks(value)
    if any("\udc80" <= char <= "\udcff" for char in text):
        raw = text.encode("utf-8", "surrogateescape")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("latin-1")
    return re.sub(r"[ \t]*[\r\n]+[ \t]*", " ", text)


def _join_chunks(value: email.header.Header) -> str:
    return "".join(chunk for chunk, _ in getattr(value, "_chunks", ())) or str(value)


def decode_words(text: str) -> str:
    """Desfaz ``=?utf-8?B?...?=``; o que estiver quebrado fica como veio."""
    try:
        pieces = email.header.decode_header(text)
    except (ValueError, email.errors.HeaderParseError):
        return text
    result = []
    for piece, charset in pieces:
        result.append(piece if isinstance(piece, str) else decode_bytes(piece, charset)[0])
    return "".join(result)


# Codificações do Python que não são de texto comum: lentas ou capazes de mudar o conteúdo.
_ODD_CHARSETS = re.compile(r"punycode|idna|escape|undefined|mbcs|oem|raw", re.IGNORECASE)


def decode_bytes(data: bytes, charset: str | None) -> tuple[str, bool]:
    """Texto e se a codificação declarada era conhecida."""
    known = True
    if charset:
        try:
            if _ODD_CHARSETS.search(charset):
                raise LookupError
            return data.decode(charset, "replace"), True
        except (LookupError, ValueError):
            known = False
    try:
        return data.decode("utf-8"), known
    except UnicodeDecodeError:
        return data.decode("latin-1"), known


def _header(part: Message, name: str) -> str:
    value = part.get(name)
    return "" if value is None else _raw_text(value).strip()


def _mailbox(text: str) -> tuple[str, str]:
    """Nome mostrado e endereço. O nome é decodificado só depois de separado."""
    try:
        name, address = email.utils.parseaddr(text)
    except (RecursionError, ValueError, IndexError):
        name, address = "", ""
    if "@" not in address:
        # A leitura rigorosa recusa cabeçalho com mais de um endereço; o último vale
        found = re.findall(r"[^\s<>\"'(),;:]{1,64}@[^\s<>\"'(),;:@]{1,253}", text)
        name, address = (text.rpartition("<")[0] or name), found[-1] if found else ""
    return decode_words(name.strip(' "')), address.lower()


def _domain(address: str) -> str:
    """Domínio registrado de um endereço de e-mail."""
    name = links.normalize_host(address.rpartition("@")[2][: links.MAX_HOST])
    return (links.split_domain(name).registered or name) if "@" in address else ""


def _sender_findings(main: Message, shown: str, address: str) -> list[Finding]:
    found = []
    domain = _domain(address)
    if len(main.get_all("From") or ()) > 1:
        found.append(
            Finding(
                "many_senders",
                2,
                "Mais de um remetente declarado",
                "Cada programa mostra um deles, o que permite exibir um nome e enviar por outro.",
                f"{len(main.get_all('From'))} linhas From",
            )
        )
    if not domain:
        found.append(
            Finding(
                "no_sender",
                1,
                "Remetente ausente ou ilegível",
                "Todo e-mail comum diz de quem é. Sem isso, não há o que conferir.",
                visible(shown) or "sem endereço",
            )
        )
        return found
    cited = re.findall(r"@\s?((?:[\w-]{1,63}\.){1,8}[^\W\d_]{2,24})", drop_hidden(shown)[:500])
    others = [name for name in cited if _domain(f"@{name.lower()}") != domain]
    brand = links.brand_in_text(shown[:500])
    if others:
        found.append(
            Finding(
                "sender_name",
                3,
                "O nome do remetente mostra outro endereço",
                "Muitos programas exibem só o nome. O endereço que enviou é diferente.",
                f'"{visible(shown, 80)}" foi enviado por {visible(address, 80)}',
            )
        )
    elif brand and not (domain in brand.domains or links.is_official(domain)):
        found.append(
            Finding(
                "sender_name",
                2,
                f"Diz ser {brand.name}, mas usa outro endereço",
                "O nome do remetente é escrito por quem envia. O domínio não está na lista curta "
                "usada aqui; confirme pelo site ou aplicativo oficial.",
                f'"{visible(shown, 80)}" foi enviado por {visible(address, 80)}',
            )
        )
    if has_bidi(shown + _header(main, "Subject")):
        found.append(
            Finding(
                "hidden_text",
                3,
                "Caracteres que mudam a leitura",
                "O remetente ou o assunto foi montado para parecer outro na tela.",
                visible(shown or _header(main, "Subject"), 120),
            )
        )
    host = links.normalize_host(address.rpartition("@")[2][: links.MAX_HOST])
    found += links.imitation_findings(host)

    reply = _domain(_mailbox(_header(main, "Reply-To"))[1])
    if reply and reply != domain:
        free = reply in FREE_MAIL and domain not in FREE_MAIL
        found.append(
            Finding(
                "reply_to",
                2 if free else 1,
                "A resposta vai para outro endereço",
                "Ao responder, a mensagem não volta para quem aparece como remetente. "
                + (
                    "Uma empresa raramente usa e-mail gratuito."
                    if free
                    else "Boletins também usam."
                ),
                f"de {visible(domain)} para {visible(reply)}",
            )
        )
    path = _domain(_mailbox(_header(main, "Return-Path"))[1])
    if path and path != domain and path not in MAILERS:
        found.append(
            Finding(
                "return_path",
                1,
                "Enviado por um servidor de outro domínio",
                "Os avisos de erro voltam para um domínio diferente do remetente. É comum em "
                "boletins enviados por outra empresa, e também em remetente falso.",
                f"de {visible(domain)}, enviado por {visible(path)}",
            )
        )
    return found


_AUTH_NOTE = (
    "O servidor que recebeu a mensagem não confirmou o remetente. Este cabeçalho pode ser forjado "
    "por quem envia, e a falta dele não prova nada; encaminhar um e-mail também causa falha."
)


def _auth_findings(main: Message) -> tuple[list[Finding], list[str]]:
    values = [_raw_text(value) for value in (main.get_all("Authentication-Results") or ())[:20]]
    if not values:
        return [], ["O e-mail não traz o resultado de SPF, DKIM e DMARC; isso não prova nada."]
    failed = {
        match[1].upper()
        for value in values
        for match in re.finditer(r"\b(spf|dkim|dmarc)\s{0,3}=\s{0,3}(?:hard)?fail\b", value, re.I)
    }
    if not failed:
        return [], [
            "O cabeçalho de autenticação não acusa falha, mas ele pode ser forjado e não prova "
            "que o remetente é honesto."
        ]
    level = 2 if "DMARC" in failed else 1
    title = "Falha na conferência do remetente"
    return [Finding("auth_fail", level, title, _AUTH_NOTE, ", ".join(sorted(failed)))], []


def inspect(data: bytes) -> Report:
    """Indícios de uma mensagem. ``InputError`` se não for um e-mail ou passar dos limites."""
    parts, findings, warnings = parse(data)
    main = parts[0]
    shown, address = _mailbox(_header(main, "From"))
    findings += _sender_findings(main, shown, address)
    failures, notes = _auth_findings(main)
    findings += failures
    warnings += notes
    sender = f"{shown} <{address}>" if shown else address
    return Report(
        visible(decode_words(_header(main, "Subject"))),
        visible(sender),
        merge(findings),
        (),
        tuple(warnings),
    )
