"""Download de páginas públicas com proteção contra acesso à rede interna (SSRF)."""

from __future__ import annotations

import ipaddress

_GLOBAL_V6 = ipaddress.ip_network("2000::/3")
_NAT64 = ipaddress.ip_network("64:ff9b::/96")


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
