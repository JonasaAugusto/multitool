"""Formato 1 do cofre: o que é cifrado, com que chave e o que cada campo precisa ter.

A senha-mestra passa pelo Argon2id e vira a chave que cifra outra, aleatória, de 32 bytes. É esta
que cifra os registros, com ChaCha20-Poly1305. Trocar a senha regrava só o cabeçalho.

Os erros daqui têm mensagem pronta e nunca contêm senha, chave ou texto decifrado.
"""

from __future__ import annotations

import base64
import binascii
import hmac
import json
import os
import re
import unicodedata
import uuid
from dataclasses import dataclass
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

FORMAT = "featherbox-cofre"
VERSION = 1
KDF_NAME = "argon2id"

KEY_SIZE = 32
SALT_SIZE = 16
NONCE_SIZE = 12
TAG_SIZE = 16
BLOCK_SIZE = 256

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


# -- peças comuns -------------------------------------------------------------------
def _encode(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _decode(value: Any) -> bytes:
    """Base64 estrito: só a escrita canônica, para cada conteúdo ter uma única forma."""
    if type(value) is str and value.isascii():
        try:
            data = base64.b64decode(value, validate=True)
        except binascii.Error:
            data = None
        if data is not None and _encode(data) == value:
            return data
    raise VaultDamaged("O cofre tem um campo ilegível.")


def _fields(value: Any, *names: str) -> list[Any]:
    """Os valores dos campos, que precisam ser exatamente esses."""
    if type(value) is not dict or value.keys() != set(names):
        raise VaultDamaged("O cofre tem campos faltando ou desconhecidos.")
    return [value[name] for name in names]


def _associated(*values: str | int) -> bytes:
    """Dado associado: autenticado junto com o conteúdo, mas não cifrado."""
    return json.dumps(values, separators=(",", ":")).encode("ascii")


def _check_version(version: Any) -> None:
    if type(version) is int and version > VERSION:
        raise VaultError(
            "Este cofre foi criado por uma versão mais nova. Atualize o programa para abri-lo."
        )
    if type(version) is not int or version != VERSION:
        raise VaultDamaged("O cofre tem uma versão desconhecida.")


# -- cabeçalho ----------------------------------------------------------------------
@dataclass(frozen=True)
class _Header:
    vault_id: str
    params: KdfParams
    salt: bytes
    nonce: bytes
    wrapped: bytes

    @property
    def associated(self) -> bytes:
        cost = self.params
        return _associated(
            FORMAT,
            VERSION,
            self.vault_id,
            KDF_NAME,
            cost.memory_kib,
            cost.iterations,
            cost.lanes,
            _encode(self.salt),
        )


def _parse_header(header: Any) -> _Header:
    """Confere tudo antes de qualquer derivação."""
    if type(header) is not dict or header.get("formato") != FORMAT:
        raise VaultDamaged("O cabeçalho do cofre está danificado.")
    _check_version(header.get("versao"))  # antes dos campos: outra versão pode ter outros
    _, _, vault_id, kdf, key = _fields(header, "formato", "versao", "id", "kdf", "chave")
    name, memory_kib, iterations, lanes, salt = _fields(
        kdf, "nome", "memoria_kib", "iteracoes", "vias", "sal"
    )
    nonce, wrapped = (_decode(value) for value in _fields(key, "nonce", "dados"))
    if (
        type(vault_id) is not str
        or not re.fullmatch("[0-9a-f]{32}", vault_id)
        or name != KDF_NAME
        or len(nonce) != NONCE_SIZE
        or len(wrapped) != KEY_SIZE + TAG_SIZE
    ):
        raise VaultDamaged("O cabeçalho do cofre está danificado.")
    params = KdfParams(memory_kib, iterations, lanes)
    salt = _decode(salt)
    if not _within(len(salt), SALT_SIZES):
        raise VaultDamaged("O sal do cofre tem tamanho inválido.")
    return _Header(vault_id, params, salt, nonce, wrapped)


def _wrap(vault_id: str, key: bytes | bytearray, password: str, params: KdfParams) -> dict:
    """Cabeçalho com sal e nonce novos."""
    salt, nonce = os.urandom(SALT_SIZE), os.urandom(NONCE_SIZE)
    associated = _Header(vault_id, params, salt, nonce, b"").associated
    wrapped = ChaCha20Poly1305(derive_key(password, salt, params)).encrypt(
        nonce, bytes(key), associated
    )
    return {
        "formato": FORMAT,
        "versao": VERSION,
        "id": vault_id,
        "kdf": {
            "nome": KDF_NAME,
            "memoria_kib": params.memory_kib,
            "iteracoes": params.iterations,
            "vias": params.lanes,
            "sal": _encode(salt),
        },
        "chave": {"nonce": _encode(nonce), "dados": _encode(wrapped)},
    }


def new_header(password: str, params: KdfParams = DEFAULT) -> tuple[dict, bytearray]:
    """Cabeçalho de um cofre novo e a chave dos registros."""
    key = bytearray(os.urandom(KEY_SIZE))
    return _wrap(uuid.uuid4().hex, key, password, params), key


def open_header(header: Any, password: str) -> bytearray:
    """A chave dos registros. Senha errada e cabeçalho alterado dão o mesmo erro."""
    parsed = _parse_header(header)
    derived = derive_key(password, parsed.salt, parsed.params)
    try:
        return bytearray(
            ChaCha20Poly1305(derived).decrypt(parsed.nonce, parsed.wrapped, parsed.associated)
        )
    except InvalidTag:
        raise WrongPassword from None


def rewrap(header: Any, key: bytes | bytearray, password: str, params: KdfParams = DEFAULT) -> dict:
    """O mesmo cofre e a mesma chave, com outra senha-mestra."""
    return _wrap(_parse_header(header).vault_id, key, password, params)


def same_key(first: bytes | bytearray, second: bytes | bytearray) -> bool:
    return hmac.compare_digest(first, second)


# -- registros ----------------------------------------------------------------------
def seal(key: bytes | bytearray, vault_id: str, item_id: str, content: dict[str, Any]) -> dict:
    """Cifra um registro. O enchimento com espaços esconde o tamanho exato do conteúdo."""
    plain = _utf8(json.dumps(content, ensure_ascii=False, separators=(",", ":")))
    plain += b" " * (-len(plain) % BLOCK_SIZE)
    nonce = os.urandom(NONCE_SIZE)  # novo a cada gravação: repeti-lo quebraria a cifra
    sealed = ChaCha20Poly1305(bytes(key)).encrypt(
        nonce, plain, _associated(FORMAT, VERSION, vault_id, item_id)
    )
    return {"v": VERSION, "n": _encode(nonce), "c": _encode(sealed)}


def open_record(key: bytes | bytearray, vault_id: str, item_id: str, record: Any) -> dict[str, Any]:
    """Decifra um registro. O id é autenticado: trocado de lugar, ele não abre."""
    if type(record) is dict:
        _check_version(record.get("v"))
    _, nonce, sealed = _fields(record, "v", "n", "c")
    nonce, sealed = _decode(nonce), _decode(sealed)
    content = None
    if len(nonce) == NONCE_SIZE and len(sealed) >= TAG_SIZE:
        try:
            content = json.loads(
                ChaCha20Poly1305(bytes(key)).decrypt(
                    nonce, sealed, _associated(FORMAT, VERSION, vault_id, item_id)
                )
            )
        except (InvalidTag, ValueError, RecursionError):
            pass  # o erro do JSON carregaria o texto decifrado; não pode seguir adiante
    if type(content) is not dict:
        raise VaultDamaged("Um item do cofre está danificado.")
    return content
