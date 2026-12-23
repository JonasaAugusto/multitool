"""Consulta se uma senha já vazou, sem enviá-la (Pwned Passwords, do Have I Been Pwned).

O serviço recebe só os 5 primeiros caracteres do SHA-1 da senha e devolve todos os finais que
começam assim; a comparação é feita aqui. SHA-1 é o protocolo do serviço, não uma proteção.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from enum import StrEnum

import httpx

API = "https://api.pwnedpasswords.com/range/"
MAX_BYTES = 2_000_000  # a resposta normal tem cerca de 40 KB
_HEADERS = {
    "User-Agent": "Featherbox",
    "Accept": "text/plain",
    "Accept-Encoding": "identity",  # sem compactação, o teto vale para o que chega
    "Add-Padding": "true",  # o tamanho da resposta não denuncia o prefixo
}
_PREFIX = 5
_LINE = re.compile(rb"([0-9A-Fa-f]{35}):([0-9]{1,15})")


class InputError(ValueError):
    """A senha não pode ser consultada. A mensagem nunca a repete."""


class ResponseError(ValueError):
    """A resposta não está no formato do serviço."""


# Quem registra o endereço ou o pedido. O filtro de um logger não vale para os filhos dele.
_LOGGERS = (
    "httpx",
    "httpcore",
    "httpcore.connection",
    "httpcore.http11",
    "httpcore.http2",
    "httpcore.proxy",
    "httpcore.socks",
)
_checking: ContextVar[bool] = ContextVar("senha_vazada_checking", default=False)


def _not_ours(record: logging.LogRecord) -> bool:
    return not _checking.get()


@contextmanager
def _quiet() -> Iterator[None]:
    """Descarta os registros desta consulta: a URL traz o prefixo.

    A marca é do contexto da tarefa, então os pedidos do resto do programa seguem registrados. O
    filtro fica instalado, para uma consulta que termina não expor outra ainda em andamento.
    """
    for name in _LOGGERS:
        logging.getLogger(name).addFilter(_not_ours)  # repetir não duplica
    token = _checking.set(True)
    try:
        yield
    finally:
        _checking.reset(token)


class State(StrEnum):
    FOUND = "vazada"
    NOT_FOUND = "não encontrada"
    UNVERIFIED = "não verificada"


@dataclass(frozen=True)
class Result:
    """Resultado da consulta. Não guarda a senha, o hash nem o prefixo."""

    state: State
    count: int = 0
    reason: str = ""  # por que não foi possível verificar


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


async def check(
    password: str,
    *,
    base_url: str = API,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout: float = 10,
) -> Result:
    """Consulta o serviço. Qualquer falha vira ``UNVERIFIED``, nunca ``NOT_FOUND``.

    ``timeout`` limita a consulta inteira, em segundos. Só ``InputError`` é levantada: os erros de
    rede trazem o endereço, com o prefixo, e por isso não saem daqui.
    """
    prefix, suffix = split_hash(password)
    try:
        with _quiet():
            async with asyncio.timeout(timeout):
                body = await _download(base_url + prefix, transport, timeout)
        count = count_in(body, suffix)
    except ResponseError as error:
        return Result(State.UNVERIFIED, reason=str(error))
    except (TimeoutError, httpx.TimeoutException):
        return Result(State.UNVERIFIED, reason="O serviço demorou demais para responder.")
    except Exception as error:  # só o tipo: a mensagem pode trazer o endereço
        reason = f"Não foi possível consultar o serviço ({type(error).__name__})."
        return Result(State.UNVERIFIED, reason=reason)
    return Result(State.FOUND, count) if count else Result(State.NOT_FOUND)


async def _download(url: str, transport: httpx.AsyncBaseTransport | None, timeout: float) -> bytes:
    async with (
        httpx.AsyncClient(
            headers=_HEADERS, transport=transport, timeout=timeout, follow_redirects=False
        ) as client,
        client.stream("GET", url) as response,
    ):
        if response.status_code != 200:
            raise ResponseError(f"O serviço respondeu com o código {response.status_code}.")
        # Sem tamanho declarado, uma conexão cortada passaria por resposta completa.
        if not {"content-length", "transfer-encoding"} & set(response.headers):
            raise ResponseError("Não dá para saber se a resposta do serviço chegou inteira.")
        # Um corpo pequeno compactado poderia virar gigabytes na memória antes do teto.
        if response.headers.get("content-encoding", "identity").lower() != "identity":
            raise ResponseError("O serviço mandou a resposta compactada, sem que fosse pedido.")
        body = bytearray()
        async for chunk in response.aiter_bytes():
            body += chunk
            if len(body) > MAX_BYTES:
                raise ResponseError("A resposta do serviço é grande demais.")
        return bytes(body)
