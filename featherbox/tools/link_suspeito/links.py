"""Indícios de golpe no texto de um endereço. Nada é aberto, resolvido ou consultado.

O endereço é lido como um navegador o leria, e não como manda a norma: ele aceita barra invertida,
barras a mais e IP escrito como número, e é isso que os golpes exploram.
"""

from __future__ import annotations

import functools
import ipaddress
import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import unquote

from featherbox_kit import net

from .findings import Finding, InputError, drop_hidden, has_bidi, has_hidden, visible

MAX_CHARS = 2000
MAX_HOST = 253  # limite do DNS
MAX_LABEL = 63
MANY_SUBDOMAINS = 4

_SCHEME = re.compile(r"([a-z][a-z0-9+.\-]*):", re.IGNORECASE)
_WEB_SCHEMES = {"http": 80, "https": 443, "ftp": 21}
_DANGEROUS = frozenset({"javascript", "vbscript", "data", "file", "blob", "filesystem"})
HARMLESS_SCHEMES = frozenset({"mailto", "tel", "sms", "cid"})
_NUMBER = re.compile(r"0x[0-9a-f]*|[0-9]+", re.IGNORECASE)

EXECUTABLE = frozenset(
    "exe scr com bat cmd msi msix appx pif cpl hta js jse vbs vbe wsf wsh ps1 psm1 lnk url reg jar "
    "jnlp dll iso img vhd vhdx apk xapk dmg pkg app deb rpm sh chm".split()
)
# Num endereço, estes costumam ser página ou programa do próprio site, e não download.
_LINK_EXECUTABLE = EXECUTABLE - {"com", "js", "url", "app", "sh"}
DOCUMENT = frozenset(
    "pdf doc docx xls xlsx ppt pptx txt rtf csv xml jpg jpeg png gif mp3 mp4 zip".split()
)

SHORTENERS = frozenset(
    "bit.ly bitly.com tinyurl.com t.co goo.gl ow.ly is.gd v.gd cutt.ly rebrand.ly "
    "encurtador.com.br encr.pw l1nk.dev shorturl.at tiny.cc buff.ly rb.gy t.ly s.id abrir.link "
    "abre.ai dub.sh lnkd.in bl.ink soo.gd qrco.de acesse.one x.gd da.gd shre.ink me-qr.com".split()
)


@dataclass(frozen=True)
class Report:
    subject: str  # o endereço analisado, já em forma de mostrar
    domain: str  # quem controla o endereço; vazio quando não há domínio
    findings: tuple[Finding, ...]
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Address:
    scheme: str
    user: str
    host: str  # como veio
    port: str
    path: str  # caminho, parâmetros e fragmento
    slashes: str  # o que separa o esquema do nome


@functools.cache
def _extractor():
    """Lista de sufixos embutida no pacote; sem endereços para baixar outra e sem cache."""
    import tldextract  # leva mais de meio segundo

    return tldextract.TLDExtract(
        suffix_list_urls=(), cache_dir=None, include_psl_private_domains=True
    )


@dataclass(frozen=True)
class Domain:
    registered: str  # inclui o nome de quem publica em hospedagem comum, como fulano.github.io
    label: str  # a parte escolhida por quem registrou
    subdomains: tuple[str, ...]
    suffix: str
    shared: bool  # sufixo de hospedagem, como github.io


@functools.lru_cache(maxsize=2048)
def split_domain(name: str) -> Domain:
    """Separa o domínio registrado do que o dono dele inventa antes."""
    found = _extractor()(name[:MAX_HOST])
    subdomains = tuple(part for part in found.subdomain.split(".") if part)
    registered = f"{found.domain}.{found.suffix}" if found.domain and found.suffix else ""
    return Domain(registered, found.domain, subdomains, found.suffix, found.is_private)


def refang(text: str) -> str:
    """Desfaz as formas usadas para escrever um endereço sem que ele vire link."""
    text = text.strip()
    if text.startswith("<") and text.endswith(">"):
        text = text[1:-1].strip()
    text = re.sub(r"^url:\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^h(?:xx|\*\*|tt)p(s?)(?=\[?:)", r"http\1", text, flags=re.IGNORECASE)
    text = re.sub(
        r"\[(?:\.|dot|ponto)\]|\((?:\.|dot|ponto)\)|\{\.\}", ".", text, flags=re.IGNORECASE
    )
    return text.replace("[:]", ":").replace("[://]", "://").replace("[/]", "/")


def _split(text: str) -> _Address:
    scheme = ""
    match = _SCHEME.match(text)
    if match:
        after = text[match.end() :]
        # "exemplo.com:8080" e "exemplo.com:senha@outro.com" não têm esquema
        has_slash = after[:1] in ("/", "\\")
        if has_slash or not (after[:1].isdigit() or "." in match[1] or match[1] == "localhost"):
            scheme, text = match[1].lower(), after
    if scheme and scheme not in _WEB_SCHEMES:
        return _Address(scheme, "", "", "", text, "")
    rest = text.lstrip("/\\")
    slashes = text[: len(text) - len(rest)]
    end = re.search(r"[/\\?#]", rest)
    authority, path = (rest[: end.start()], rest[end.start() :]) if end else (rest, "")
    user, at, server = authority.rpartition("@")
    match = re.fullmatch(r"(\[[^\]]*\]|[^:]*)(?::(.*))?", server, re.DOTALL)
    host, port = (match[1], match[2] or "") if match else (server, "")
    return _Address(scheme, user if at else "", host, port, path, slashes)


def _ipv4(name: str) -> str:
    """Endereço IPv4 como o sistema o entende: 2130706433, 0x7f.1 e 0177.0.0.1 são 127.0.0.1."""
    parts = name.removesuffix(".").split(".")
    if len(parts) > 4 or not all(_NUMBER.fullmatch(part) and len(part) < 20 for part in parts):
        return ""
    values = []
    for part in parts:
        try:
            if part[:2].lower() == "0x":
                values.append(int(part[2:] or "0", 16))
            else:
                values.append(int(part, 8 if part[0] == "0" and len(part) > 1 else 10))
        except ValueError:  # 08 e 09 não existem na base 8
            return ""
    *first, last = values
    if any(value > 255 for value in first) or last >= 256 ** (4 - len(first)):
        return ""
    number = last + sum(value << (8 * (3 - index)) for index, value in enumerate(first))
    return str(ipaddress.IPv4Address(number))


def _decode_label(label: str) -> str:
    if not label.startswith("xn--") or len(label) > MAX_LABEL:
        return label
    try:
        return label[4:].encode("ascii").decode("punycode").lower()
    except (UnicodeError, ValueError, OverflowError):
        return label


def normalize_host(host: str) -> str:
    """Nome como o navegador o usa: minúsculo, sem invisíveis e com o punycode decodificado."""
    host = unicodedata.normalize("NFKC", drop_hidden(unquote(host))).lower()
    host = re.sub("[\u3002\uff0e\uff61]", ".", host).removesuffix(".")
    return ".".join(_decode_label(label) for label in host.split("."))


def _address_findings(host: str) -> tuple[str, list[Finding]] | None:
    """Indícios de um nome que é, na verdade, um número de IP; None se não for."""
    plain = unicodedata.normalize("NFKC", unquote(host)).strip("[]")
    disguised = False
    if ":" in plain:
        try:
            address = str(ipaddress.ip_address(plain.partition("%")[0]))
        except ValueError:
            return None
        mapped = ipaddress.IPv6Address(address).ipv4_mapped
        if mapped is not None:
            address, disguised = str(mapped), True
    else:
        address = _ipv4(plain)
        if not address:
            return None
        disguised = address != host.removesuffix(".")
    found = []
    if not net.is_public(address):
        found.append(
            Finding(
                "internal",
                2,
                "Aponta para dentro da sua rede ou do seu computador",
                "Um link recebido de fora não deveria levar a um aparelho seu, como o roteador; "
                "alguns golpes tentam mudar a configuração dele.",
                address,
            )
        )
    if disguised or (":" in plain and found):
        found.append(
            Finding(
                "hidden_ip",
                3,
                "Número de IP disfarçado",
                "O endereço numérico foi escrito de um jeito incomum, que esconde para onde leva. "
                "Sites legítimos não fazem isso.",
                f"{visible(host)} é {address}",
            )
        )
    elif not found:
        found.append(
            Finding(
                "ip",
                2,
                "Número de IP no lugar do nome do site",
                "Empresas e órgãos públicos usam um nome; o número não diz de quem é o site.",
                address,
            )
        )
    return address, found


def _name_findings(host: str, name: str, domain: Domain) -> list[Finding]:
    found = []
    if "%" in host:
        found.append(
            Finding(
                "encoded_host",
                2,
                "Nome do site escrito em códigos",
                "Letras trocadas por códigos com % servem para esconder o nome verdadeiro.",
                f"{visible(host)} é {visible(name)}",
            )
        )
    if "xn--" in host.lower():
        found.append(
            Finding(
                "punycode",
                1,
                "Nome com letras fora do alfabeto comum",
                "O código que começa com xn-- representa letras acentuadas ou de outro alfabeto. "
                "Confira se o nome decodificado é o que você esperava.",
                f"{visible(host)} é {visible(name)}",
            )
        )
    if len(domain.subdomains) >= MANY_SUBDOMAINS:
        found.append(
            Finding(
                "many_subdomains",
                1,
                "Muitas partes antes do nome do site",
                "Em telas pequenas só o começo aparece, e quem manda é o final do nome.",
                visible(name),
            )
        )
    # "banco.com.br.exemplo.xyz": um endereço inteiro na frente do verdadeiro
    before = ".".join(domain.subdomains)
    match = re.search(
        r"(?:^|\.)([^.]+\.(?:com|net|org|gov|jus|edu)(?:\.br)?)$|"
        r"(?:^|\.)([^.]+\.(?:com|net|org|gov|jus|edu)\.br)\.",
        before,
    )
    if match:
        found.append(
            Finding(
                "domain_in_subdomain",
                3,
                "Endereço de outro site usado como disfarce",
                "O começo parece o endereço de um site, mas quem controla o link é o dono do "
                "domínio no final.",
                f"{visible(match[1] or match[2])} aparece antes de {visible(domain.registered)}",
            )
        )
    if domain.registered in SHORTENERS:
        found.append(
            Finding(
                "shortener",
                1,
                "Link encurtado",
                "Ele esconde o destino, que esta análise não abre para descobrir.",
                domain.registered,
            )
        )
    if not domain.suffix:
        found.append(_unknown_name(name))
    elif not found:
        try:
            net.parse_url(f"https://{name}/")
        except net.NetError as error:
            found.append(_malformed(visible(name), str(error)))
    return found


def _malformed(evidence: str, reason: str = "") -> Finding:
    return Finding(
        "malformed",
        2,
        "Endereço malformado",
        "Programas diferentes podem entendê-lo de jeitos diferentes, o que ajuda a esconder o "
        "destino." + (f" Motivo: {reason}" if reason else ""),
        evidence,
    )


def _unknown_name(name: str) -> Finding:
    try:
        net.parse_url(f"https://{name}/")
        local = "." not in name
    except net.NetError:
        local = name == "localhost" or name.endswith((".local", ".localhost", ".lan", ".internal"))
        if not local:
            return _malformed(visible(name))
    if local:
        return Finding(
            "internal",
            2,
            "Aponta para dentro da sua rede ou do seu computador",
            "Este nome só existe na rede local; um link recebido de fora não deveria usá-lo.",
            visible(name),
        )
    return Finding(
        "unknown_suffix",
        1,
        "Terminação de endereço desconhecida",
        "Ela não está na lista usada aqui, de abril de 2025. Pode ser nova ou não existir.",
        visible(name),
    )


def _path_findings(address: _Address, domain: str) -> list[Finding]:
    found = []
    path = re.split(r"[?#]", address.path, maxsplit=1)[0]
    if "\\" in path or "\\" in address.slashes:
        found.append(
            Finding(
                "backslash",
                2,
                "Barra invertida no endereço",
                "Navegador e filtro de e-mail podem ler essa barra de jeitos diferentes e "
                "discordar sobre qual é o site.",
                visible(address.host + path, 80),
            )
        )
    name = drop_hidden(unquote(path)).replace("\\", "/").rpartition("/")[2].rstrip(" .")
    *before, extension = name.lower().split(".")
    if before and extension in _LINK_EXECUTABLE:
        double = len(before) > 1 and before[-1] in DOCUMENT
        found.append(
            Finding(
                "executable",
                3 if double else 2,
                "Programa disfarçado de documento" if double else "O link baixa um programa",
                "Boleto, nota ou comprovante não vêm em arquivo que executa. Abrir um programa de "
                "origem duvidosa entrega o computador.",
                visible(name, 80),
            )
        )
    target = _embedded(address.path)
    if target:
        other = split_domain(normalize_host(_split(target).host)).registered
        if other and other != domain:
            found.append(
                Finding(
                    "redirect",
                    1,
                    "Outro endereço dentro do link",
                    "O site citado primeiro pode só repassar você para o segundo. Isso também "
                    "aparece em links legítimos de rastreio e compartilhamento.",
                    f"leva a {visible(other)}",
                )
            )
    return found


def _embedded(path: str) -> str:
    """Primeiro endereço completo dentro do caminho ou dos parâmetros."""
    for _ in range(3):  # pode vir codificado mais de uma vez
        match = re.search(r"(?:https?:|[=])[/\\]{2}[^/\\\s&#][^\s&#]*", path, re.IGNORECASE)
        if match:
            return match[0].removeprefix("=")
        decoded = unquote(path)
        if decoded == path:
            break
        path = decoded
    return ""


def _scheme_findings(address: _Address) -> list[Finding]:
    shown = visible(f"{address.scheme}:{address.path}", 80)
    if address.scheme in _DANGEROUS:
        return [
            Finding(
                "dangerous_scheme",
                3,
                "O link executa ou abre algo no seu computador",
                f'Endereços "{address.scheme}:" não levam a um site: podem rodar código, mostrar '
                "uma página falsa embutida ou abrir um arquivo.",
                shown,
            )
        ]
    if address.scheme in HARMLESS_SCHEMES:
        return []
    return [
        Finding(
            "app_scheme",
            2,
            "O link abre um programa, e não um site",
            "Ele aciona um aplicativo instalado, que pode ser levado a fazer algo indevido.",
            shown,
        )
    ]


def _connection_findings(address: _Address) -> list[Finding]:
    found = []
    if address.user:
        found.append(
            Finding(
                "user_info",
                3,
                "O começo do link não é o site",
                "Tudo o que vem antes do @ é ignorado pelo navegador; o site é o que vem depois.",
                f"{visible(address.user, 60)} é só enfeite; o site é {visible(address.host, 80)}",
            )
        )
    if address.scheme in ("http", "ftp"):
        found.append(
            Finding(
                "not_encrypted",
                1,
                "Conexão sem criptografia",
                "O que for digitado pode ser lido no caminho. Ter https, porém, não prova que o "
                "site é honesto: golpistas também usam.",
                f"{address.scheme}:",
            )
        )
    default = _WEB_SCHEMES.get(address.scheme)
    if address.port:
        valid = address.port.isascii() and address.port.isdigit() and len(address.port) < 9
        if not valid or not 0 < int(address.port) < 65536:
            found.append(_malformed(visible(f":{address.port}", 40), "porta inválida."))
        elif int(address.port) not in (80, 443, default):
            found.append(
                Finding(
                    "port",
                    1,
                    "Porta incomum",
                    "Sites abertos ao público quase nunca precisam de um número depois do nome.",
                    f":{address.port}",
                )
            )
    return found


def _clean(text: str) -> tuple[str, list[Finding]]:
    """Tira o que o navegador também ignora, e avisa quando isso serve de disfarce."""
    found = []
    if has_bidi(text) or has_hidden(text):
        bidi = has_bidi(text)
        found.append(
            Finding(
                "hidden_text",
                3 if bidi else 2,
                "Caracteres que mudam a leitura" if bidi else "Caracteres invisíveis",
                "O endereço foi montado para parecer outro na tela."
                if bidi
                else "Eles não aparecem na tela e servem para enganar filtros e quem confere.",
                visible(text, 120),
            )
        )
    text = "".join(char for char in text if ord(char) >= 32 and ord(char) != 127)
    return text, found


def inspect(text: str) -> Report:
    """Indícios de um endereço. ``InputError`` se o texto não for um endereço."""
    warnings = []
    text = refang(text[: MAX_CHARS * 4])
    cut = len(text) > MAX_CHARS
    text, found = _clean(text[:MAX_CHARS])
    text = text.strip()
    if not text:
        raise InputError("Informe o endereço.")
    if cut:
        warnings.append(f"Só os primeiros {MAX_CHARS} caracteres do endereço foram analisados.")
    address = _split(text)
    if address.scheme and address.scheme not in _WEB_SCHEMES:
        if address.scheme in HARMLESS_SCHEMES:
            warnings.append(f'"{address.scheme}:" não é endereço de site; nada nele foi conferido.')
        return Report(visible(text), "", tuple(found + _scheme_findings(address)), tuple(warnings))
    _require_address(address, text)
    if cut and not address.path:
        found.append(
            Finding(
                "too_long",
                3,
                "O nome do site não cabe no limite da análise",
                "Milhares de caracteres antes do nome verdadeiro servem para escondê-lo.",
                visible(text, 80),
            )
        )
        return Report(visible(text), "", tuple(found), tuple(warnings))
    found += _connection_findings(address)
    number = _address_findings(address.host)
    if number:
        registered = number[0]
        found += number[1]
    else:
        name = normalize_host(address.host)
        long_label = any(len(label) > MAX_LABEL for label in name.split("."))
        if not name or len(name) > MAX_HOST or long_label or re.search(r"\s|\.\.|^\.", name):
            registered = ""
            found.append(_malformed(visible(address.host, 80)))
        else:
            domain = split_domain(name)
            registered = domain.registered or name
            found += _name_findings(address.host, name, domain)
    found += _path_findings(address, registered)
    return Report(visible(text), visible(registered), tuple(found), tuple(warnings))


def _require_address(address: _Address, text: str) -> None:
    """Recusa o que não é endereço: frase, palavra solta ou e-mail."""
    if address.scheme or address.slashes:
        return
    if re.search(r"\s", address.host + address.user):
        raise InputError("Cole só o endereço, sem outras palavras.")
    if address.user and not address.path and ":" not in address.user:
        # "www.banco.com.br@outro.com" é truque; "fulano@outro.com" é e-mail
        if not split_domain(normalize_host(address.user)).registered:
            raise InputError("Isto é um endereço de e-mail, não um link.")
    host = address.host.lower()
    if "." not in host and not (
        address.port or host == "localhost" or host[:1] in tuple("[0123456789")
    ):
        raise InputError("Isto não parece um endereço de site.")
