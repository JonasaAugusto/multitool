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

# Marcas e órgãos imitados com frequência, só como texto de comparação. Para acrescentar um, siga o
# formato: palavra | nome | domínios próprios | opções | como aparece no nome do remetente.
# "comum": a palavra existe no dia a dia e só conta junto de outra, como "login" ou "senha".
# "mundo": tem domínio próprio em vários países, como google.fr.
# Conferidos em 2026-12-23 no registro de domínios, no certificado ou no site da empresa. Só entra
# aqui o que tiver essa confirmação: um domínio de outro dono passaria por oficial.
_BRAND_TABLE = """
itau|Itaú|itau.com.br itau.com itaucard.com.br itaupersonnalite.com.br|mundo|itau
bradesco|Bradesco|bradesco.com.br bradescoseguros.com.br bradescocartoes.com.br||bradesco
santander|Santander|santander.com.br santander.com santandernet.com.br|mundo|santander
nubank|Nubank|nubank.com.br nu.com.mx nu.com.co||nubank
caixa|Caixa|caixa.gov.br caixaseguradora.com.br caixavidaeprevidencia.com.br|comum|caixa economica
bancodobrasil|Banco do Brasil|bb.com.br bancodobrasil.com.br||banco do brasil
bancointer|Banco Inter|bancointer.com.br inter.co||banco inter
inter|Banco Inter|bancointer.com.br inter.co|comum|
c6bank|C6 Bank|c6bank.com.br c6bank.com||c6 bank
btgpactual|BTG Pactual|btgpactual.com btgpactualdigital.com||btg pactual
sicredi|Sicredi|sicredi.com.br||sicredi
sicoob|Sicoob|sicoob.com.br||sicoob
banrisul|Banrisul|banrisul.com.br||banrisul
picpay|PicPay|picpay.com||picpay
mercadopago|Mercado Pago|mercadopago.com.br mercadopago.com|mundo|mercado pago
mercadolivre|Mercado Livre|mercadolivre.com.br mercadolivre.com mercadolibre.com||mercado livre
mercadolibre|Mercado Livre|mercadolivre.com.br mercadolibre.com|mundo|mercado libre
pagbank|PagBank|pagbank.com.br pagbank.com pagseguro.uol.com.br||pagbank
pagseguro|PagSeguro|pagseguro.com.br pagseguro.uol.com.br pagbank.com.br||pagseguro
livelo|Livelo|livelo.com.br||livelo
carrefour|Carrefour|carrefour.com.br carrefour.com|mundo|carrefour
serasa|Serasa|serasa.com.br serasaexperian.com.br||serasa
receitafederal|Receita Federal|||receita federal
govbr|gov.br|||gov br
detran|Detran|||detran
inss|INSS|||inss
poupatempo|Poupatempo|||poupatempo
correios|Correios|correios.com.br||correios
magalu|Magalu|magalu.com magalu.com.br magazineluiza.com.br magazinevoce.com.br||magalu
magazineluiza|Magazine Luiza|magazineluiza.com.br magalu.com magazinevoce.com.br||magazine luiza
americanas|Americanas|americanas.com.br||
casasbahia|Casas Bahia|casasbahia.com.br||casas bahia
shopee|Shopee|shopee.com.br shopee.com|mundo|shopee
aliexpress|AliExpress|aliexpress.com aliexpress.us|mundo|aliexpress
ifood|iFood|ifood.com.br||ifood
netflix|Netflix|netflix.com netflix.net||netflix
amazon|Amazon|amazon.com amazon.com.br amazonaws.com|mundo|amazon
google|Google|google.com google.com.br withgoogle.com|mundo|google
microsoft|Microsoft|microsoft.com microsoftonline.com office.com live.com outlook.com||microsoft
outlook|Outlook|outlook.com outlook.com.br office.com live.com||
apple|Apple|apple.com icloud.com|comum|apple
icloud|iCloud|icloud.com apple.com||icloud
whatsapp|WhatsApp|whatsapp.com whatsapp.net wa.me||whatsapp
instagram|Instagram|instagram.com||instagram
facebook|Facebook|facebook.com facebookmail.com fb.com||facebook
linkedin|LinkedIn|linkedin.com||linkedin
paypal|PayPal|paypal.com paypal.com.br paypal.me||paypal
vivo|Vivo|vivo.com.br|comum|vivo fibra
claro|Claro|claro.com.br|comum|claro fatura
tim|TIM|tim.com.br tim.it|comum|tim brasil
"""

# Terminações que só órgãos públicos, bancos e instituições de ensino conseguem registrar, ou que
# pertencem à própria marca.
_RESERVED = tuple(
    ".gov.br .jus.br .leg.br .mp.br .mil.br .def.br .edu.br .b.br .itau .bradesco .google "
    ".microsoft".split()
)
# Endereços em que qualquer empresa abre a própria área: a marca antes do ponto é comum ali.
_PLATFORMS = frozenset(
    "gupy.io zendesk.com atlassian.net statuspage.io stackexchange.com fandom.com".split()
)
_COMMON_WORDS = frozenset({"correio"})  # a uma letra de uma marca, mas com uso próprio
_BAIT = (
    "seguranca|acesso|acessar|login|entrar|senha|token|atualizar|atualizacao|atualize|cadastro|"
    "recadastramento|contas?|clientes?|desbloqueio|bloqueio|verificar|verificacao|validar|suporte|"
    "central|atendimento|banco|bank|cartao|cartoes|faturas?|boletos?|pix|resgate|pontos|premios?|"
    "promocao|rastreio|rastreamento|taxas?|multas?|pagamentos?|secure|security|account|update|"
    "verify|support|internetbanking"
)
_FILLER = "meu|minha|web|www|brasil|br|net|com|site|portal|app|online|oficial|loja|digital|aqui"
_HAS_BAIT = re.compile(rf"(?:{_BAIT})")
_AROUND = re.compile(rf"(?:{_BAIT}|{_FILLER}|\d)*")
_LETTER_DIGITS = tuple(
    str.maketrans({"0": "o", "1": one, "3": "e", "4": "a", "5": "s", "7": "t"}) for one in "li"
)
# Escritas com letras iguais às nossas na forma.
_LOOKALIKE_SCRIPTS = frozenset({"CYRILLIC", "GREEK", "ARMENIAN", "CHEROKEE", "COPTIC"})


@dataclass(frozen=True)
class Brand:
    word: str
    name: str
    domains: frozenset[str]
    common: bool
    world: bool
    phrase: str


def _load_brands() -> dict[str, Brand]:
    brands = {}
    for line in _BRAND_TABLE.strip().splitlines():
        word, name, domains, options, phrase = (part.strip() for part in line.split("|"))
        brands[word] = Brand(
            word, name, frozenset(domains.split()), "comum" in options, "mundo" in options, phrase
        )
    return brands


BRANDS = _load_brands()
_OFFICIAL = frozenset(domain for brand in BRANDS.values() for domain in brand.domains)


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
    shared = found.suffix != found.registry_suffix  # "github.io" fica abaixo de "io"
    return Domain(registered, found.domain, subdomains, found.suffix, shared)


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
    if before == "gov.br" or before.startswith("gov.br."):
        before = f"www.{before}"
    match = re.search(
        r"(?:^|\.)([^.]+\.(?:com|net|org|gov|jus|edu)(?:\.br)?)$|"
        r"(?:^|\.)([^.]+\.(?:com|net|org|gov|jus|edu)\.br)[.-]",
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


def without_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(char for char in decomposed if not unicodedata.combining(char))


@functools.lru_cache(maxsize=4096)
def _latin(char: str) -> str:
    """Letra comum com o mesmo desenho; o próprio caractere se não houver."""
    if char.isascii():
        return char
    plain = without_accents(char)
    if plain.isascii():
        return plain
    from confusable_homoglyphs import confusables

    for item in confusables.is_confusable(char, preferred_aliases=[], greedy=True) or ():
        for other in item["homoglyphs"]:
            if len(other["c"]) == 1 and other["c"].isascii() and other["c"].isalnum():
                return other["c"].lower()
    return char


def _looks_like(text: str) -> str:
    """Como o texto é lido de relance: "pаypal" com "а" cirílico vira "paypal"."""
    return "".join(_latin(char) for char in unicodedata.normalize("NFC", text))


def is_official(domain: str) -> bool:
    """Domínio de uma marca da lista, ou de terminação reservada a órgãos e instituições."""
    if domain.endswith(".br"):
        domain = without_accents(domain)  # no .br, itaú e itau só podem ter o mesmo dono
    return domain in _OFFICIAL or f".{domain}".endswith(_RESERVED)


def _official_site(name: str, domain: Domain) -> bool:
    if is_official(domain.registered or name):
        return True
    # pagseguro.uol.com.br é da marca; já em s3.amazonaws.com qualquer um publica
    return not domain.shared and any(f".{name}".endswith(f".{item}") for item in _OFFICIAL)


def owns(brand: Brand, host: str) -> bool:
    """Diz se o endereço é da própria marca, e não só de alguma instituição conhecida."""
    if host.endswith((f".{brand.word}", ".b.br")) or (not brand.domains and is_official(host)):
        return True
    return any(f".{host}".endswith(f".{item}") for item in brand.domains)


def brand_in_text(text: str) -> Brand | None:
    """Marca citada num nome de remetente."""
    words = " ".join(re.findall(r"\w+", _looks_like(drop_hidden(text)).lower()))
    for brand in BRANDS.values():
        if brand.phrase and f" {brand.phrase} " in f" {words} ":
            return brand
    return None


def _one_letter_apart(one: str, other: str) -> bool:
    """Uma letra a mais, a menos, trocada, ou duas vizinhas invertidas."""
    if one == other or abs(len(one) - len(other)) > 1:
        return False
    start = 0
    while start < min(len(one), len(other)) and one[start] == other[start]:
        start += 1
    a, b = one[start:], other[start:]
    return a[1:] == b[1:] or a[1:] == b or a == b[1:] or (a[:2] == b[1::-1] and a[2:] == b[2:])


def _match_brand(text: str, *, among: bool = True) -> Brand | None:
    """Marca que forma o texto, sozinha ou com palavras como "login" e "atendimento" em volta.

    Com ``among``, basta ela ser uma das partes separadas por hífen.
    """
    parts = text.split("-")
    joined = "".join(parts)
    for brand in BRANDS.values():
        if brand.common:
            others = [part for part in parts if part != brand.word]
            alone = len(others) < len(parts)
            if (alone and any(_HAS_BAIT.fullmatch(part) for part in others)) or (
                _surrounded(joined, brand.word)
                and _HAS_BAIT.search(joined.replace(brand.word, "-"))
            ):
                return brand
        elif (among and brand.word in parts) or _surrounded(joined, brand.word):
            return brand
    return None


def _surrounded(text: str, word: str) -> bool:
    before, found, after = text.partition(word)
    return bool(found and _AROUND.fullmatch(before) and _AROUND.fullmatch(after))


def _imitated(label: str) -> tuple[Brand, bool] | None:
    """Marca lida em ``label`` e se foi preciso trocar letras para chegar a ela."""
    seen = _looks_like(label).replace("_", "-").replace("gov-br", "govbr")
    plain = without_accents(label).isascii()
    brand = _match_brand(seen)
    if brand:
        return brand, not plain
    variants = {seen.translate(table) for table in _LETTER_DIGITS}
    variants |= {item.replace("rn", "m").replace("vv", "w") for item in variants | {seen}}
    for variant in sorted(variants - {seen}):
        brand = _match_brand(variant)
        if brand:
            return brand, True
    return None


def _letter_findings(name: str) -> list[Finding]:
    """Letras de outro alfabeto com a forma das nossas."""
    from confusable_homoglyphs import categories, confusables

    for label in name.split("."):
        if label.isascii():
            continue
        scripts = categories.unique_aliases(label)
        foreign = scripts & _LOOKALIKE_SCRIPTS
        mixed = "LATIN" in scripts and confusables.is_dangerous(label)
        if foreign and (mixed or _looks_like(label).isascii()):
            return [
                Finding(
                    "lookalike",
                    3,
                    "Letras de outro alfabeto que imitam as nossas",
                    "O nome parece um, mas é outro: há letras de outra escrita com o mesmo "
                    "desenho. É um truque para copiar o endereço de um site conhecido.",
                    f"{visible(label)} parece {visible(_looks_like(label))}",
                )
            ]
    return []


def _brand_finding(level: int, brand: Brand, where: str, evidence: str) -> Finding:
    return Finding(
        "brand",
        level,
        f"Cita {brand.name} em um site que não está na lista dela",
        f"O nome aparece {where}, o que qualquer pessoa pode fazer. A lista usada aqui é curta: "
        "confirme digitando você mesmo o endereço oficial.",
        evidence,
    )


@functools.lru_cache(maxsize=2048)
def imitation_findings(name: str) -> tuple[Finding, ...]:
    """Nome de site que se passa por uma marca ou órgão conhecido."""
    domain = split_domain(name)
    registered = domain.registered or name
    if _official_site(name, domain):
        return ()
    found = _letter_findings(name)
    imitated = _imitated(domain.label)
    if imitated:
        brand, swapped = imitated
        abroad = brand.world and domain.label == brand.word and len(name.rpartition(".")[2]) == 2
        if not abroad:
            where = "com letras trocadas" if swapped else "no meio do endereço"
            found.append(_brand_finding(3 if swapped else 2, brand, where, visible(registered)))
        return tuple(found)
    for label in domain.subdomains:
        imitated = _imitated(label)
        if imitated:
            brand, swapped = imitated
            level = 3 if swapped else 1 if registered in _PLATFORMS else 2
            evidence = f"{visible(label)} aparece antes de {visible(registered)}"
            found.append(_brand_finding(level, brand, "antes do nome verdadeiro", evidence))
            return tuple(found)
    seen = _looks_like(domain.label)
    for part in {seen, *seen.split("-")} - _COMMON_WORDS:
        for brand in BRANDS.values():
            if len(brand.word) > 5 and not brand.common and _one_letter_apart(part, brand.word):
                found.append(
                    Finding(
                        "typo",
                        2,
                        f"Quase igual a {brand.name}",
                        "A diferença é de uma letra. Pode ser coincidência, mas é o truque mais "
                        "comum para copiar um endereço conhecido.",
                        visible(registered),
                    )
                )
                return tuple(found)
    return tuple(found)


def _path_brand(path: str, name: str, domain: str) -> list[Finding]:
    """Marca como pasta do endereço, em ``exemplo.com/itau/entrar``. Título de notícia não conta."""
    if is_official(domain) and name != "sites.google.com":  # ali qualquer pessoa publica
        return []
    for part in drop_hidden(unquote(re.split(r"[?#]", path, maxsplit=1)[0])).lower().split("/")[:6]:
        word = part.removeprefix("www.")
        brand = _match_brand(_looks_like(word), among=False) if len(word) <= MAX_LABEL else None
        if brand or word in _OFFICIAL:
            title = brand or next(item for item in BRANDS.values() if word in item.domains)
            evidence = f"/{visible(part, 60)} em {visible(domain)}"
            return [_brand_finding(1, title, "depois do nome do site", evidence)]
    return []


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
    name = ""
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
            found += imitation_findings(name)
    found += _path_findings(address, registered)
    if not any(item.code == "brand" for item in found):
        found += _path_brand(address.path, name, registered)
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
