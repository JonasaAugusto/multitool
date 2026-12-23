"""Armadura do age: o arquivo em texto (PEM estrito), decodificado em fluxo. Só leitura."""

from __future__ import annotations

import base64
import binascii

from .age_format import AgeError, ByteReader

_BEGIN = b"-----BEGIN AGE ENCRYPTED FILE-----"
_END = b"-----END AGE ENCRYPTED FILE-----"
_COLUMNS = 64
_FULL_LINE = 48  # bytes em 64 colunas
_BLANK = b" \t\r\n"
_MAX_BLANK = 1024  # espaço aceito antes e depois do bloco, como no age de referência


class ArmorError(AgeError):
    """O texto não segue o formato da armadura."""


def is_armored(source: ByteReader) -> bool:
    """Um arquivo age binário nunca começa com espaço nem com hífen."""
    return source.peek(1) in {b"-", b" ", b"\t", b"\r", b"\n"}


class ArmorReader:
    """Entrega os bytes que estão dentro da armadura.

    ``read`` só devolve ``b""`` depois de conferir a linha final e o que vem depois dela.
    """

    def __init__(self, source: ByteReader) -> None:
        self._source = source
        self._started = False
        self._short = False  # já veio uma linha incompleta: ela tem de ser a última
        self._ended = False

    def read(self, _size: int = -1) -> bytes:
        """Os bytes de uma linha; ``ByteReader`` junta quantas precisar."""
        if not self._started:
            self._start()
        if self._ended:
            return b""
        line = self._line()
        if line == _END:
            self._check_rest()
            self._ended = True
            return b""
        if self._short or not line or len(line) > _COLUMNS:
            raise ArmorError("O texto do arquivo está danificado: linha de tamanho errado.")
        data = _decode(line)
        self._short = len(data) < _FULL_LINE
        return data

    def _start(self) -> None:
        blank = 0
        while True:
            line = self._source.readline(_MAX_BLANK)
            if line.strip(_BLANK):
                break
            blank += len(line)
            if not line or blank > _MAX_BLANK:
                raise ArmorError("Este não é um arquivo age válido.")
        if _without_eol(line) != _BEGIN:
            raise ArmorError("O texto do arquivo não começa como um arquivo age.")
        self._started = True

    def _line(self) -> bytes:
        line = self._source.readline(_COLUMNS + 2)
        if not line:
            raise ArmorError("O texto do arquivo está cortado: falta a linha final.")
        return _without_eol(line)

    def _check_rest(self) -> None:
        rest = self._source.read(_MAX_BLANK + 1)
        if rest.strip(_BLANK) or len(rest) > _MAX_BLANK:
            raise ArmorError("Há dados a mais depois do final do arquivo.")


def _without_eol(line: bytes) -> bytes:
    return line.removesuffix(b"\n").removesuffix(b"\r") if line.endswith(b"\n") else line


def _decode(line: bytes) -> bytes:
    try:
        data = base64.b64decode(line, validate=True)
    except binascii.Error:
        data = None
    if data is None or base64.b64encode(data) != line:
        raise ArmorError("O texto do arquivo está danificado: base64 inválido.")
    return data
