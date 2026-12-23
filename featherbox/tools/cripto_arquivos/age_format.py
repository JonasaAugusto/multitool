"""Formato age v1 (c2sp.org/age), em fluxo e só com senha.

Quem abre o arquivo não confia nele: o cabeçalho tem tamanho máximo e uma única escrita aceita, e
o conteúdo só sai depois de autenticado.
"""

from __future__ import annotations

import base64
import binascii
import re
from dataclasses import dataclass
from typing import BinaryIO

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.hmac import HMAC
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

CHUNK = 64 * 1024
MAX_HEADER = 64 * 1024
FREE_LOG_N = 20  # 1 GiB: o maior custo aceito sem perguntar; o pyrage chega a ele
MAX_LOG_N = 22  # 4 GiB
_VERSION = b"age-encryption.org/v1\n"
_COLUMNS = 64
_ARGUMENT = re.compile(rb"[!-~]+")
_LOG_N = re.compile(rb"[1-9][0-9]*")
_SCRYPT_LABEL = b"age-encryption.org/v1/scrypt"
_NO_NONCE = bytes(12)  # a chave de embrulho só é usada uma vez


class AgeError(Exception):
    """Falha ao abrir ou gravar um arquivo age. A mensagem pode ser mostrada ao usuário."""


class HeaderError(AgeError):
    """O começo do arquivo não segue o formato age v1."""


class MacError(HeaderError):
    """O cabeçalho foi alterado depois de gravado."""


class WrongPassword(AgeError):
    """A senha não abre o arquivo."""


class NotPassword(AgeError):
    """O arquivo foi cifrado para uma chave, não com senha."""


class HighCost(AgeError):
    """Abrir o arquivo exige muita memória; quem chama decide se continua."""

    def __init__(self, log_n: int) -> None:
        super().__init__(f"Abrir este arquivo exige {_memory(log_n)} de memória.")
        self.log_n = log_n


class ByteReader:
    """Lê um arquivo em quantidades exatas, mesmo que ele entregue menos do que o pedido."""

    def __init__(self, source: BinaryIO) -> None:
        self._source = source
        self._buffer = bytearray()

    def _fill(self, size: int) -> None:
        while len(self._buffer) < size:
            data = self._source.read(max(size - len(self._buffer), CHUNK))
            if not data:
                return
            self._buffer += data

    def _take(self, size: int) -> bytes:
        data = bytes(self._buffer[:size])
        del self._buffer[:size]
        return data

    def peek(self, size: int) -> bytes:
        self._fill(size)
        return bytes(self._buffer[:size])

    def read(self, size: int) -> bytes:
        """``size`` bytes, ou menos se o arquivo acabar antes."""
        self._fill(size)
        return self._take(size)

    def readline(self, limit: int) -> bytes:
        """Uma linha com o LF; sem ele se o arquivo acabar ou a linha passar de ``limit``."""
        searched = 0
        while True:
            end = self._buffer.find(b"\n", searched, limit)
            if end >= 0:
                return self._take(end + 1)
            searched = len(self._buffer)
            if searched >= limit:
                return self._take(limit)
            self._fill(searched + 1)
            if len(self._buffer) == searched:
                return self._take(limit)


@dataclass(frozen=True)
class Stanza:
    args: tuple[bytes, ...]
    body: bytes


@dataclass(frozen=True)
class Header:
    stanzas: tuple[Stanza, ...]
    signed: bytes  # o trecho que o MAC protege
    mac: bytes


def _decode(text: bytes) -> bytes:
    """Base64 sem ``=``; recusa qualquer escrita que não seja a canônica."""
    try:
        data = base64.b64decode(text + b"=" * (-len(text) % 4), validate=True)
    except binascii.Error:
        data = None
    if data is None or _encode(data) != text:
        raise HeaderError("O cabeçalho do arquivo está danificado: base64 inválido.")
    return data


def _encode(data: bytes) -> bytes:
    return base64.b64encode(data).rstrip(b"=")


def read_header(source: ByteReader) -> Header:
    """Lê até a linha do MAC, inclusive. O MAC só pode ser conferido com a chave do arquivo."""
    raw = bytearray()

    def line() -> bytes:
        text = source.readline(MAX_HEADER - len(raw))
        raw.extend(text)
        if text.endswith(b"\n"):
            return text[:-1]
        if len(raw) >= MAX_HEADER:
            raise HeaderError("O cabeçalho do arquivo é grande demais.")
        raise HeaderError("O arquivo está cortado: o cabeçalho não chega ao fim.")

    start = source.peek(len(_VERSION))
    if start != _VERSION:
        if start.startswith(b"age-encryption.org/") and not start.startswith(_VERSION[:-1]):
            raise HeaderError("Esta versão do formato age não é aceita; só a v1.")
        raise HeaderError("Este não é um arquivo age válido.")
    line()

    stanzas = []
    while True:
        before = len(raw)
        text = line()
        if text.startswith(b"---"):
            mac = _decode(text[4:]) if text[3:4] == b" " else b""
            if len(mac) != 32 or not stanzas:
                raise HeaderError("O cabeçalho do arquivo está danificado: o final é inválido.")
            return Header(tuple(stanzas), bytes(raw[: before + 3]), mac)
        mark, *args = text.split(b" ")
        if mark != b"->" or not args or not all(map(_ARGUMENT.fullmatch, args)):
            raise HeaderError("O cabeçalho do arquivo está danificado: linha inválida.")
        body = bytearray()
        while True:
            text = line()
            if len(text) > _COLUMNS:
                raise HeaderError("O cabeçalho do arquivo está danificado: linha longa demais.")
            body += _decode(text)
            if len(text) < _COLUMNS:
                break
        stanzas.append(Stanza(tuple(args), bytes(body)))


def _derive(file_key: bytes, info: bytes, salt: bytes = b"") -> bytes:
    return HKDF(algorithm=SHA256(), length=32, salt=salt, info=info).derive(file_key)


def _mac(signed: bytes, file_key: bytes) -> HMAC:
    mac = HMAC(_derive(file_key, b"header"), SHA256())
    mac.update(signed)
    return mac


def check_mac(header: Header, file_key: bytes) -> None:
    try:
        _mac(header.signed, file_key).verify(header.mac)
    except InvalidSignature:
        raise MacError("O cabeçalho do arquivo foi alterado.") from None


def _memory(log_n: int) -> str:
    mib = 1 << max(log_n - 10, 0)  # o scrypt com r=8 usa 1 KiB por unidade de N
    return f"{mib // 1024} GiB" if mib >= 1024 else f"{mib} MiB"


def _wrap_key(password: str, salt: bytes, log_n: int) -> bytes:
    try:
        secret = password.encode("utf-8")
    except UnicodeEncodeError:
        secret = None  # a exceção original traz a senha; o erro abaixo sai sem ela
    if secret is None:
        raise AgeError("A senha tem um caractere inválido.")
    try:
        kdf = Scrypt(salt=_SCRYPT_LABEL + salt, length=32, n=1 << log_n, r=8, p=1)
        return kdf.derive(secret)
    except MemoryError:
        raise AgeError(
            f"Falta memória: esta operação precisa de {_memory(log_n)} livres. "
            "Feche outros programas e tente de novo."
        ) from None


def unwrap(header: Header, password: str, *, allow_high_cost: bool = False) -> bytes:
    """A chave do arquivo. Tudo o que dá para recusar é recusado antes do scrypt."""
    stanzas = [stanza for stanza in header.stanzas if stanza.args[0] == b"scrypt"]
    if not stanzas:
        raise NotPassword(
            "Este arquivo foi cifrado para uma chave, não com uma senha. "
            "Abra-o com o programa age e a chave correspondente."
        )
    if len(header.stanzas) != 1:
        raise HeaderError("O cabeçalho do arquivo é inválido: a senha não pode ter companhia.")
    args, body = stanzas[0].args, stanzas[0].body
    if len(args) != 3 or not _LOG_N.fullmatch(args[2]):
        raise HeaderError("O cabeçalho do arquivo é inválido: parâmetros de senha errados.")
    salt = _decode(args[1])
    # O corpo com outro tamanho permitiria testar várias senhas de uma vez.
    if len(salt) != 16 or len(body) != 32:
        raise HeaderError("O cabeçalho do arquivo é inválido: tamanho errado.")
    if len(args[2]) > 2 or int(args[2]) > MAX_LOG_N:
        raise HeaderError(
            f"Este arquivo exige mais de {_memory(MAX_LOG_N)} de memória para abrir e foi recusado."
        )
    log_n = int(args[2])
    if log_n > FREE_LOG_N and not allow_high_cost:
        raise HighCost(log_n)
    try:
        return ChaCha20Poly1305(_wrap_key(password, salt, log_n)).decrypt(_NO_NONCE, body, None)
    except InvalidTag:
        raise WrongPassword("Senha errada, ou o começo do arquivo foi alterado.") from None
