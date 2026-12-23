"""Download de páginas públicas com proteção contra acesso à rede interna (SSRF)."""

from __future__ import annotations

import ipaddress
import re
from urllib.parse import urljoin

import httpx

MAX_URL_CHARS = 2000
# "esquema:" que não seja "servidor:porta"
_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*:(?!\d)")
_LOCAL_NAMES = (".localhost", ".local", ".internal", ".lan", ".home.arpa")
_BLOCKED = "Endereços locais ou privados são bloqueados."
_GLOBAL_V6 = ipaddress.ip_network("2000::/3")
_NAT64 = ipaddress.ip_network("64:ff9b::/96")


class NetError(ValueError):
    """Mensagem em português, pronta para mostrar ao usuário."""


def is_public(address: str) -> bool:
    """Diz se o IP é da internet pública. Nome, texto inválido ou IP com zona não são."""
    if "%" in address:  # a zona só existe em endereços do próprio enlace
        return False
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        # Estes dois formatos levam a um IPv4: quem decide é ele.
        if ip.ipv4_mapped is not None:
            return is_public(str(ip.ipv4_mapped))
        if ip in _NAT64:
            return is_public(str(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)))
        # Túneis e faixas especiais podem esconder um IPv4 interno.
        if ip not in _GLOBAL_V6 or ip.sixtofour is not None or ip.teredo is not None:
            return False
    return ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_unspecified)


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return "%" not in host


def _check_host(host: str) -> None:
    name = host.rstrip(".").lower()
    if f".{name}".endswith(_LOCAL_NAMES):
        raise NetError(_BLOCKED)
    if _is_ip(host):
        return
    # Fora do formato de IP, final numérico é IPv4 disfarçado (2130706433, 0x7f.1, 127.1): cada
    # sistema o interpreta de um jeito.
    last = name.rpartition(".")[2]
    if not re.fullmatch(r"[a-z0-9_.-]+", name) or re.fullmatch(r"\d+|0x[0-9a-f]*", last):
        raise NetError("Endereço inválido.")


def _validate(text: str) -> httpx.URL:
    if len(text) > MAX_URL_CHARS:
        raise NetError(f"Endereço longo demais (limite de {MAX_URL_CHARS} caracteres).")
    try:
        url = httpx.URL(text).copy_with(fragment=None)
        host, port = url.raw_host.decode("ascii"), url.port
    except (httpx.InvalidURL, ValueError) as error:
        raise NetError("Endereço inválido.") from error
    if url.scheme not in ("http", "https"):
        raise NetError("Só são aceitos endereços http ou https.")
    if url.userinfo:
        raise NetError("Endereços com usuário ou senha não são aceitos.")
    if not host or (port is not None and not 0 < port < 65536):
        raise NetError("Endereço inválido.")
    _check_host(host)
    return url


def parse_url(text: str, *, assume_https: bool = True) -> httpx.URL:
    """Confere um endereço digitado, sem consultar o DNS. Sem esquema, assume https."""
    text = text.strip()
    if not text:
        raise NetError("Informe o endereço.")
    if any(c.isspace() or ord(c) < 32 for c in text):
        raise NetError("Endereço inválido.")
    if assume_https and not _SCHEME.match(text):
        text = "https://" + text
    return _validate(text)


def join_url(base: str | httpx.URL, link: str) -> httpx.URL:
    """Endereço de um link ou redirecionamento encontrado em ``base``, com as mesmas regras."""
    try:
        joined = urljoin(str(base), link.strip())
    except ValueError as error:
        raise NetError("Endereço inválido.") from error
    return _validate(joined)
