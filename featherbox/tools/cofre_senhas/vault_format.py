"""Formato 1 do cofre: o que é cifrado, com que chave e o que cada campo precisa ter.

A senha-mestra passa pelo Argon2id e vira a chave que cifra outra, aleatória, de 32 bytes. É esta
que cifra os registros, com ChaCha20-Poly1305. Trocar a senha regrava só o cabeçalho.

Os erros daqui têm mensagem pronta e nunca contêm senha, chave ou texto decifrado.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Any

from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

KEY_SIZE = 32
SALT_SIZE = 16

# Aceitos ao abrir. O piso impede um cabeçalho enfraquecido; o teto, um que esgote a memória.
MEMORY_KIB = (65_536, 1_048_576)
ITERATIONS = (3, 10)
LANES = (1, 16)
SALT_SIZES = (16, 64)


class VaultError(Exception):
    """Mensagem pronta para mostrar. Nunca contém segredos."""


class WrongPassword(VaultError):
    def __init__(self) -> None:
        super().__init__("Senha-mestra incorreta ou cofre danificado.")


class VaultLocked(VaultError):
    """É preciso abrir o cofre com a senha-mestra."""


class VaultDamaged(VaultError):
    """O que está guardado não segue o formato ou foi alterado."""


def _within(value: Any, limits: tuple[int, int]) -> bool:
    return type(value) is int and limits[0] <= value <= limits[1]  # bool não vale como inteiro


@dataclass(frozen=True)
class KdfParams:
    """Custo do Argon2id. Valores fora dos limites levantam ``VaultDamaged``."""

    memory_kib: int = 262_144
    iterations: int = 3
    lanes: int = 4

    def __post_init__(self) -> None:
        if not (
            _within(self.memory_kib, MEMORY_KIB)
            and _within(self.iterations, ITERATIONS)
            and _within(self.lanes, LANES)
        ):
            raise VaultDamaged("O cofre pede parâmetros de proteção fora dos limites aceitos.")


DEFAULT = KdfParams()


def _utf8(text: str) -> bytes:
    # O erro do Python carregaria o texto inteiro; por isso a conferência vem antes.
    if any("\ud800" <= char <= "\udfff" for char in text):
        raise VaultError("O texto tem um caractere inválido. Digite-o de novo.")
    return text.encode("utf-8")


def derive_key(password: str, salt: bytes, params: KdfParams) -> bytes:
    """Chave de 32 bytes. A senha vai em NFC: o acento pode vir composto ou separado do teclado."""
    if not _within(len(salt), SALT_SIZES):
        raise VaultDamaged("O sal do cofre tem tamanho inválido.")
    secret = _utf8(unicodedata.normalize("NFC", password))
    try:
        return Argon2id(
            salt=salt,
            length=KEY_SIZE,
            iterations=params.iterations,
            lanes=params.lanes,
            memory_cost=params.memory_kib,
        ).derive(secret)
    except MemoryError:
        pass
    # A proteção nunca é reduzida para caber na memória.
    raise VaultError(
        f"Falta memória livre: o cofre precisa de {params.memory_kib // 1024} MiB por um instante. "
        "Feche outros programas e tente de novo."
    )
