"""Criptografia em repouso.

A chave de dados (Fernet) é aleatória, gerada na primeira execução e gravada protegida pela
DPAPI do Windows (vinculada ao usuário e à máquina). Ela nunca entra no backup: o backup é
recifrado com uma chave derivada da senha de recuperação (scrypt), o que permite restaurar em
outro computador.
"""

from __future__ import annotations

import base64
import os
import sys
from pathlib import Path
from typing import Protocol

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from featherbox_kit.files import flush_to_disk

SCRYPT_N = 2**17
SCRYPT_R = 8
SCRYPT_P = 1
_ENTROPY = b"Featherbox/chave-de-dados/v1"


class CryptoError(Exception):
    pass


class KeyUnavailableError(CryptoError):
    """A chave de dados existe, mas não pode ser aberta por este usuário/computador."""


class KeyProtector(Protocol):
    def protect(self, data: bytes) -> bytes: ...

    def unprotect(self, data: bytes) -> bytes: ...


class DpapiProtector:
    """CryptProtectData / CryptUnprotectData via ctypes (sem dependência extra)."""

    def protect(self, data: bytes) -> bytes:
        return self._call(data, protect=True)

    def unprotect(self, data: bytes) -> bytes:
        return self._call(data, protect=False)

    @staticmethod
    def _call(data: bytes, *, protect: bool) -> bytes:
        if sys.platform != "win32":
            raise CryptoError("DPAPI só está disponível no Windows")
        import ctypes
        from ctypes import wintypes

        class Blob(ctypes.Structure):
            _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]

        def make_blob(value: bytes):
            buffer = ctypes.create_string_buffer(value, len(value))
            return Blob(len(value), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char))), buffer

        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p

        source, _keep_source = make_blob(data)
        entropy, _keep_entropy = make_blob(_ENTROPY)
        output = Blob()
        function = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
        ui_forbidden = 0x1
        ok = function(
            ctypes.byref(source),
            None,
            ctypes.byref(entropy),
            None,
            None,
            ui_forbidden,
            ctypes.byref(output),
        )
        if not ok:
            raise CryptoError(f"DPAPI falhou (erro {ctypes.get_last_error()})")
        try:
            return ctypes.string_at(output.data, output.size)
        finally:
            kernel32.LocalFree(output.data)


def load_or_create_data_key(path: Path, protector: KeyProtector) -> bytes:
    if path.exists():
        try:
            return protector.unprotect(path.read_bytes())
        except CryptoError as error:
            # Nunca gerar outra chave por cima: os dados cifrados seriam perdidos.
            raise KeyUnavailableError(
                "Não foi possível abrir a chave de dados com este usuário do Windows."
            ) from error
    key = Fernet.generate_key()
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".part")
    partial.write_bytes(protector.protect(key))
    # O banco é criado logo depois e não abre sem esta chave: ela precisa chegar ao disco antes, o
    # conteúdo e também o nome final.
    flush_to_disk(partial)
    os.replace(partial, path)
    flush_to_disk(path)
    return key


class Cipher:
    def __init__(self, key: bytes) -> None:
        self._fernet = Fernet(key)
        self._key = base64.urlsafe_b64decode(key)

    def derived(self, label: bytes) -> ChaCha20Poly1305:
        """Cifra autenticada só para o uso que ``label`` nomeia; a chave não sai daqui."""
        kdf = HKDF(algorithm=SHA256(), length=32, salt=None, info=label)
        return ChaCha20Poly1305(kdf.derive(self._key))

    def encrypt_bytes(self, data: bytes) -> bytes:
        return self._fernet.encrypt(data)

    def decrypt_bytes(self, token: bytes) -> bytes:
        try:
            return self._fernet.decrypt(token)
        except InvalidToken as error:
            raise CryptoError("Conteúdo cifrado inválido ou chave incorreta") from error

    def encrypt(self, text: str) -> str:
        return self.encrypt_bytes(text.encode("utf-8")).decode("ascii")

    def decrypt(self, token: str) -> str:
        return self.decrypt_bytes(token.encode("ascii")).decode("utf-8")


def derive_key(password: str, salt: bytes, *, n: int = SCRYPT_N) -> bytes:
    """Deriva uma chave Fernet de uma senha de recuperação (scrypt, ~128 MB de custo)."""
    kdf = Scrypt(salt=salt, length=32, n=n, r=SCRYPT_R, p=SCRYPT_P)
    return base64.urlsafe_b64encode(kdf.derive(password.encode("utf-8")))
