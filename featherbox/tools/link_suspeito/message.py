"""Indícios de golpe num e-mail salvo em ``.eml``.

A mensagem é só texto para esta análise: o HTML não é desenhado, imagens e folhas de estilo não são
carregadas, programas embutidos não rodam e anexos não são gravados nem abertos. O arquivo pode ter
sido feito para travar quem o lê, então tudo tem teto.
"""

from __future__ import annotations

import email.header
import email.utils
import html
import re
from dataclasses import dataclass, field
from email.feedparser import BytesFeedParser
from email.message import Message
from email.policy import Compat32
from html.parser import HTMLParser
from urllib.parse import urljoin

from . import links
from .findings import Finding, InputError, drop_hidden, has_bidi, merge, visible

MAX_BYTES = 25 * 1024 * 1024
MAX_LINES = 1_000_000
MAX_PARTS = 300
MAX_DEPTH = 20
MAX_HEADER = 4000
MAX_LINKS = 500
MAX_TEXT = 2_000_000  # caracteres do corpo, somando as partes
MAX_WORDS = 200_000  # caracteres em que se procuram pedidos e ameaças
MAX_SHOWN_TEXT = 20_000
MAX_TAG = 8000
MAX_TAGS = 20_000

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
    attachments: tuple[str, ...] = ()  # nome, tipo e tamanho; o conteúdo não é aberto
    text: str = ""  # começo do corpo, em linhas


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

    def header_fetch_parse(self, name, value):
        """Bytes fora da norma viram texto; o normal seria trocá-los por "\ufffd"."""
        return _raw_text(value)


class _Part(Message):
    depth = 0

    @property
    def raw_size(self) -> int:
        """Tamanho como veio. ``get_payload()`` decodificaria pelo charset que o anexo declara."""
        return len(self._payload) if isinstance(self._payload, str) else 0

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


def _raw_text(text: str) -> str:
    """Cabeçalho em uma linha, com os bytes sem codificação declarada já decodificados."""
    if any("\udc80" <= char <= "\udcff" for char in text):
        text = decode_bytes(text.encode("utf-8", "surrogateescape"), None)[0]
    return re.sub(r"[ \t]*[\r\n]+[ \t]*", " ", text)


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
    return (part.get(name) or "").strip()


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
    host = links.normalize_host(address.rpartition("@")[2][: links.MAX_HOST])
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
    elif brand and (host in FREE_MAIL or not links.owns(brand, host)):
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
    values = (main.get_all("Authentication-Results") or ())[:20]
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


# --- corpo


@dataclass
class _Body:
    """O que interessa do corpo: texto, links com o que a pessoa lê neles e formulários."""

    text: list[str] = field(default_factory=list)
    links: dict[tuple[str, str], None] = field(
        default_factory=dict
    )  # (destino, texto), sem repetir
    form: bool = False
    password: bool = False
    script: bool = False
    huge_tag: str = ""
    warnings: list[str] = field(default_factory=list)

    def add_link(self, target: str, text: str = "") -> None:
        target = target.strip()
        if target and not target.startswith("#"):
            self.links.setdefault((target, " ".join(text.split())[:500]))


class _Tag(HTMLParser):
    """Nome e atributos de uma única marcação."""

    name = ""

    def __init__(self, source: str):
        super().__init__(convert_charrefs=True)
        self.attributes: dict[str, str] = {}
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        self.name = tag
        for key, value in attrs:
            self.attributes.setdefault(key, value or "")


_TAG_NAME = re.compile(r"<(/?)([a-z][a-z0-9:-]{0,40})", re.IGNORECASE)
_TAG_STOP = re.compile("[\"'>]")
_COMMENT_END = re.compile(r"--!?>")
_RAW_END = {
    name: re.compile(rf"</{name}\b", re.IGNORECASE)
    for name in ("script", "style", "title", "textarea", "xmp", "noembed", "noframes")
}
_WANTED = frozenset("a area form input button script iframe meta base img".split())


def _tag_end(source: str, start: int) -> int:
    """Posição depois do ">" que fecha a marcação, sem contar os que estão entre aspas; ou -1."""
    position = start
    while match := _TAG_STOP.search(source, position):
        if match[0] == ">":
            return match.end()
        position = match.end()
        if source[max(start, match.start() - 40) : match.start()].rstrip().endswith("="):
            position = source.find(match[0], position) + 1
            if not position:
                return -1
    return -1


def _unescape(text: str) -> str:
    try:
        return html.unescape(text)
    except ValueError:  # código numérico com milhares de dígitos
        return text


def read_html(source: str, body: _Body) -> None:
    """Acha links, textos e formulários.

    O ``html.parser`` leva minutos com milhares de "<a " sem fechamento. Por isso o texto é dividido
    aqui, em uma passada, e ele só recebe uma marcação completa e curta por vez.
    """
    anchor: str | None = None
    label: list[str] = []
    base = ""
    position = wanted = 0

    def close_anchor() -> None:
        nonlocal anchor
        if anchor is not None:
            body.add_link(anchor, "".join(label))
        anchor = None
        label.clear()

    def add_text(text: str) -> None:
        text = _unescape(text)
        body.text.append(text)
        if anchor is not None:
            label.append(text)

    while (start := source.find("<", position)) >= 0:
        add_text(source[position:start])
        if source.startswith("<!--", start):
            end = _COMMENT_END.search(source, start + 2)
            position = end.end() if end else len(source)
            continue
        match = _TAG_NAME.match(source, start)
        if not match and source[start + 1 : start + 2] not in ("!", "?", "/"):
            add_text("<")
            position = start + 1
            continue
        end = _tag_end(source, match.end()) if match else source.find(">", start) + 1
        if end <= 0:
            body.warnings.append("O HTML termina no meio de uma marcação; o resto foi ignorado.")
            position = len(source)
            break
        position = end
        if not match:
            continue
        closing, name = match[1], match[2].lower()
        if closing:
            if name == "a":
                close_anchor()
            elif name in ("p", "div", "td", "tr", "li", "table"):
                add_text(" ")
            continue
        if name in ("br", "p", "div", "td", "li"):
            add_text(" ")
        if name in _WANTED:
            wanted += 1
            if wanted > MAX_TAGS:
                body.huge_tag = f"mais de {MAX_TAGS} links e campos"
                body.warnings.append("O HTML tem marcações demais; só o começo foi analisado.")
                position = len(source)
                break
            if end - start > MAX_TAG:
                if name not in ("img", "script"):  # imagem embutida passa disso normalmente
                    body.huge_tag = f"marcação {name} enorme"
                if name == "a":
                    close_anchor()
                continue
            tag = _read_tag(source[start:end])
            get = tag.attributes.get if tag else {}.get
            if name == "base" and not base:
                base = get("href", "")
            elif name in ("a", "area"):
                close_anchor()
                target = get("href", "")
                if name == "a":
                    anchor = _resolve(base, target)
                    label.append("")
                else:
                    body.add_link(_resolve(base, target), get("alt", ""))
            elif name == "form":
                body.form = True
                body.add_link(_resolve(base, get("action", "")))
            elif name in ("input", "button"):
                body.password |= get("type", "").strip().lower() == "password"
                body.add_link(_resolve(base, get("formaction", "")))
            elif name == "script":
                body.script |= "ld+json" not in get("type", "").lower()  # dados, e não programa
            elif name == "iframe":
                body.add_link(_resolve(base, get("src", "")))
            elif name == "meta" and get("http-equiv", "").strip().lower() == "refresh":
                body.add_link(get("content", "").partition("=")[2].strip("'\" "))
            elif name == "img" and anchor is not None:
                label.append(f" {get('alt', '')} ")
        if name in _RAW_END:
            found = _RAW_END[name].search(source, position)
            position = found.start() if found else len(source)
    add_text(source[position:])
    close_anchor()


def _read_tag(source: str) -> _Tag | None:
    try:
        return _Tag(source)
    except (ValueError, AssertionError):
        return None


def _resolve(base: str, target: str) -> str:
    """Um link relativo só leva a algum lugar se o e-mail definir o endereço de base."""
    target = target.strip()
    if base and target and not re.match(r"[a-z][a-z0-9+.\-]*:|#", target, re.IGNORECASE):
        try:
            return urljoin(base, target)
        except ValueError:
            return target
    return target


_PLAIN_LINK = re.compile(
    r"\b(?:https?|hxxps?|ftp):[/\\]{2}[^\s<>\"]{1,8000}|\bwww\.[^\s<>\"]{3,8000}", re.IGNORECASE
)


def read_plain(text: str, body: _Body) -> None:
    body.text.append(text)
    for match in _PLAIN_LINK.finditer(text):
        if len(body.links) > MAX_LINKS:
            break
        body.add_link(match[0].rstrip(".,;:!?)]}'*_"))


def readable(pieces: list[str]) -> str:
    """Começo do corpo como a pessoa o lê: sem o que não aparece e sem espaços e linhas de sobra."""
    text = "".join(pieces)[: MAX_SHOWN_TEXT * 5].replace("\r\n", "\n").replace("\r", "\n")
    lines = (" ".join(drop_hidden(" ".join(line.split())).split()) for line in text.split("\n"))
    return "\n".join(filter(None, lines))[:MAX_SHOWN_TEXT]


def _is_attachment(part: Message) -> bool:
    disposition = _header(part, "Content-Disposition").lower()
    if disposition.startswith("attachment") or _file_name(part):
        return True
    return part.get_content_type() not in ("text/plain", "text/html")


def read_body(parts: list[_Part]) -> _Body:
    body = _Body()
    room = MAX_TEXT
    for part in parts:
        if part.is_multipart() or _is_attachment(part):
            continue
        try:
            raw = part.get_payload(decode=True) or b""
        except (ValueError, LookupError, AssertionError):
            body.warnings.append("Uma parte do texto não pôde ser decodificada.")
            continue
        charset = part.get_param("charset")
        text, known = decode_bytes(raw, charset if isinstance(charset, str) else None)
        if not known:
            body.warnings.append("O e-mail usa uma codificação de texto desconhecida.")
        if len(text) > room:
            body.warnings.append("O texto é longo demais; só o começo foi analisado.")
        text, room = text[:room], max(0, room - len(text))
        if part.get_content_type() == "text/html":
            read_html(text, body)
        else:
            read_plain(text, body)
        body.text.append("\n")  # o fim de uma parte não gruda no começo da outra
    body.warnings = list(dict.fromkeys(body.warnings))
    return body


_SHOWN_SITE = re.compile(
    r"(?:https?:[/\\]{2})?((?:[\w-]{1,63}\.){1,8}[^\W\d_]{2,24})(?![\w@])(?::\d+)?(?:[/?#]\S*)?",
    re.IGNORECASE,
)


def _shown_domain(text: str) -> str:
    """Domínio que a pessoa lê no link; vazio se o texto não for um endereço."""
    text = drop_hidden(text).strip(" .,;:!()[]<>\"'")
    match = _SHOWN_SITE.fullmatch(text) or re.search(
        r"(?<![\w@.])(?:https?:[/\\]{2}|(?=www\.))((?:[\w-]{1,63}\.){1,8}[^\W\d_]{2,24})",
        text,
        re.I,
    )
    if not match:
        return ""
    domain = links.split_domain(links.normalize_host(match[1]))
    return domain.registered if domain.suffix else ""


def _mismatch(text: str, report: links.Report, sender: str) -> Finding | None:
    shown = _shown_domain(text)
    if not shown or not report.domain or shown == report.domain:
        return None
    tracked = report.domain in MAILERS and shown == sender
    return Finding(
        "text_mismatch",
        1 if tracked else 3,
        "O texto do link mostra um site e leva a outro",
        "É o truque mais usado em e-mail falso: a pessoa lê um endereço conhecido e abre outro."
        + (" Aqui o destino é uma empresa de envio de boletins, o que é comum." if tracked else ""),
        f"mostra {visible(shown)}, leva a {visible(report.domain)}",
    )


def _body_findings(body: _Body, sender: str) -> tuple[list[Finding], list[str]]:
    found, shown = [], []
    if len(body.links) > MAX_LINKS:
        body.warnings.append(f"Só os primeiros {MAX_LINKS} links foram analisados.")
    for target, text in list(body.links)[:MAX_LINKS]:
        try:
            report = links.inspect(target)
        except InputError:  # link relativo ou texto solto: não leva a lugar nenhum
            continue
        if not report.domain and not report.findings:
            continue
        shown.append(report.subject)
        found += report.findings
        mismatch = _mismatch(text, report, sender)
        if mismatch:
            found.append(mismatch)
    if body.form:
        found.append(
            Finding(
                "form",
                3 if body.password else 2,
                "Formulário para preencher dentro do e-mail",
                "O que for digitado vai direto para quem enviou. Empresas pedem que você entre no "
                "site ou no aplicativo.",
                "com campo de senha" if body.password else "formulário no HTML",
            )
        )
    if body.script:
        found.append(
            Finding(
                "script",
                2,
                "Programa embutido no e-mail",
                "Mensagens comuns não trazem código; os leitores de e-mail o bloqueiam. Ele não "
                "foi executado aqui.",
                "marcação script no HTML",
            )
        )
    if body.huge_tag:
        found.append(
            Finding(
                "huge_tag",
                2,
                "HTML exagerado",
                "Parte dele não pôde ser conferida, e isso pode servir para esconder um link.",
                body.huge_tag,
            )
        )
    return found, shown


# --- pressão no texto

# Sem acento e em minúsculas. Cada frase cita a ação pedida: "nunca pedimos sua senha" não conta.
_PRESSURE = {
    "pressa ou ameaça": (
        r"\b(?:urgente|imediatamente|ultimo aviso|ultima chance|final notice|immediately|"
        r"(?:em|nas proximas|within) \d{1,3} (?:horas?|hours?)|expira hoje|expires today|"
        r"(?:sera|foi|sao|esta) (?:bloquead|suspens|cancelad|encerrad)[ao]s?|"
        r"(?:has been|will be) (?:suspended|locked|blocked|closed))\b"
    ),
    "pedido de senha ou dados": (
        r"\b(?:confirme|informe|atualize|digite|envie|valide|verifique|confirm|update|verify|enter|"
        r"provide)\b.{0,40}\b(?:senha|token|codigo|cpf|cartao|dados|conta|password|card|account|"
        r"identity)\b"
    ),
    "pedido de pagamento": (
        r"\b(?:pague|quite|regularize|transfira|deposite|faca (?:um|o) pix|pay now|wire|"
        r"send payment)\b"
    ),
}
_PRESSURE_RULES = {name: re.compile(rule) for name, rule in _PRESSURE.items()}


def _plain_words(text: str) -> str:
    text = links.without_accents(drop_hidden(text[:MAX_WORDS])).lower()
    return " ".join(text.split())


def _pressure_findings(words: str) -> list[Finding]:
    """Só um indício leve, por mais expressões que haja: cobrança legítima também fala assim."""
    seen = [name for name, rule in _PRESSURE_RULES.items() if rule.search(words)]
    if not seen:
        return []
    return [
        Finding(
            "pressure",
            1,
            "O texto apressa ou pede algo delicado",
            "Golpes criam pressa para você não conferir. Mensagens verdadeiras também usam essas "
            "palavras, então isso sozinho diz pouco.",
            ", ".join(seen),
        )
    ]


# --- anexos

_MACRO = frozenset("docm dotm xlsm xltm xlam pptm ppam potm xll one".split())
_WEB_PAGE = frozenset("html htm shtml xhtml mht mhtml svg".split())
_ARCHIVE = frozenset("zip rar 7z tar gz tgz ace arj cab".split())
_PROGRAM_TYPE = re.compile(r"x-ms-?dos|x-msdownload|x-executable|x-msi|java-archive|hta|x-sh\b")
_ARCHIVE_PASSWORD = re.compile(
    r"\b(?:senha|password|pass)\b.{0,30}\b(?:arquivo|anexo|zip|rar|file|attachment|archive|abrir)\b|"
    r"\b(?:arquivo|anexo|zip|rar|file|attachment|archive)\b.{0,30}\b(?:senha|password)\b"
)


def _file_name(part: Message) -> str:
    try:
        name = part.get_filename() or ""
    except (ValueError, LookupError, TypeError, AssertionError):
        name = ""
    return decode_words(_raw_text(name))[:500]


def _size(part: _Part) -> str:
    """Tamanho aproximado, calculado sem decodificar o conteúdo."""
    size = part.raw_size
    if _header(part, "Content-Transfer-Encoding").lower() == "base64":
        size = size * 3 // 4
    return f"{size / 1024**2:.1f} MB".replace(".", ",") if size >= 1024**2 else f"{size // 1024} KB"


def _attachment_findings(name: str, kind: str, words: str) -> list[Finding]:
    found = []
    clean = drop_hidden(name).rstrip(" .").lower()
    *before, extension = clean.split(".") if "." in clean else ("",)
    shown = visible(name or kind, 100)
    if has_bidi(name):
        found.append(
            Finding(
                "attachment_name",
                3,
                "Nome de anexo que muda a leitura",
                "Caracteres escondidos invertem parte do nome, para um programa parecer documento.",
                shown,
            )
        )
    if extension in links.EXECUTABLE or _PROGRAM_TYPE.search(kind):
        double = any(part.strip() in links.DOCUMENT for part in before[1:])
        found.append(
            Finding(
                "attachment_program",
                3,
                "Programa disfarçado de documento" if double else "O anexo é um programa",
                "Abrir esse arquivo executa o que quem enviou quiser. Boleto, nota fiscal e "
                "intimação não vêm assim.",
                shown,
            )
        )
    elif extension in _MACRO:
        found.append(
            Finding(
                "attachment_macro",
                2,
                "Documento que pode conter programa",
                "Esse formato leva macros, que rodam se você permitir ao abrir.",
                shown,
            )
        )
    elif extension in _WEB_PAGE or kind in ("text/html", "image/svg+xml"):
        found.append(
            Finding(
                "attachment_page",
                2,
                "Página da internet como anexo",
                "Aberta do seu computador, ela pode imitar a tela de entrada de um site e enviar a "
                "senha a quem mandou.",
                shown,
            )
        )
    elif extension in _ARCHIVE and _ARCHIVE_PASSWORD.search(words):
        found.append(
            Finding(
                "attachment_locked",
                2,
                "Arquivo compactado com senha informada no texto",
                "A senha impede o antivírus de olhar dentro, e por isso é usada para passar vírus.",
                shown,
            )
        )
    return found


def _read_attachments(parts: list[_Part], words: str) -> tuple[list[Finding], list[str]]:
    found, shown = [], []
    for part in parts[1:] if parts[0].is_multipart() else parts:
        if part.is_multipart() or not _is_attachment(part):
            continue
        name, kind = _file_name(part), part.get_content_type()
        if not name and kind.startswith("image/"):
            continue  # imagem do próprio corpo
        found += _attachment_findings(name, kind, words)
        size = _size(part)
        shown.append(f"{visible(name, 100) or 'sem nome'} ({visible(kind, 60)}, {size})")
    return found, shown


def inspect(data: bytes) -> Report:
    """Indícios de uma mensagem. ``InputError`` se não for um e-mail ou passar dos limites."""
    parts, findings, warnings = parse(data)
    main = parts[0]
    shown, address = _mailbox(_header(main, "From"))
    findings += _sender_findings(main, shown, address)
    failures, notes = _auth_findings(main)
    findings += failures
    warnings += notes
    body = read_body(parts)
    more, addresses = _body_findings(body, _domain(address))
    findings += more
    warnings += body.warnings
    subject = decode_words(_header(main, "Subject"))
    words = _plain_words(f"{subject} {' '.join(body.text)}")
    findings += _pressure_findings(words)
    more, attachments = _read_attachments(parts, words)
    findings += more
    sender = f"{shown} <{address}>" if shown else address
    return Report(
        visible(subject),
        visible(sender),
        merge(findings),
        tuple(dict.fromkeys(addresses)),
        tuple(warnings),
        tuple(attachments),
        readable(body.text),
    )
