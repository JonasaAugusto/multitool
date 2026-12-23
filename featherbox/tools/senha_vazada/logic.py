"""Consulta se uma senha já vazou, sem enviá-la (Pwned Passwords, do Have I Been Pwned).

O serviço recebe só os 5 primeiros caracteres do SHA-1 da senha e devolve todos os finais que
começam assim; a comparação é feita aqui. SHA-1 é o protocolo do serviço, não uma proteção.
"""

from __future__ import annotations

import hashlib
import re

_PREFIX = 5
_LINE = re.compile(rb"([0-9A-Fa-f]{35}):([0-9]{1,15})")


class InputError(ValueError):
    """A senha não pode ser consultada. A mensagem nunca a repete."""


class ResponseError(ValueError):
    """A resposta não está no formato do serviço."""


def split_hash(password: str) -> tuple[str, str]:
    """(prefixo, final) do SHA-1 dos bytes UTF-8 exatos: espaços e acentos não são mexidos."""
    if not password:
        raise InputError("Digite a senha.")
    data = password.encode("utf-8", "surrogatepass")
    try:
        data.decode("utf-8")
        valid = True
    except UnicodeDecodeError:
        valid = False
    if not valid:  # fora do except: a exceção original guarda a senha
        raise InputError("A senha tem um caractere inválido.")
    digest = hashlib.sha1(data, usedforsecurity=False).hexdigest().upper()
    return digest[:_PREFIX], digest[_PREFIX:]


def count_in(body: bytes, suffix: str) -> int:
    """Quantas vezes o final aparece na resposta; 0 se não aparece.

    Uma única linha fora do formato invalida tudo: resposta estranha não prova ausência. As linhas
    de contagem 0 são o enchimento do serviço e não contam.
    """
    lines = body.removesuffix(b"\n").split(b"\n")
    wanted, count = suffix.upper().encode("ascii"), 0
    for line in lines:
        match = _LINE.fullmatch(line.removesuffix(b"\r"))
        if match is None:
            raise ResponseError("O serviço respondeu fora do formato esperado.")
        if match[1].upper() == wanted:
            count = max(count, int(match[2]))
    return count
