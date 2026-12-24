"""O latest.json: formato, bytes assinados e conferência.

O mesmo módulo serve ao app, que confere, e a ``scripts/assinar.py``, que assina. Só depende da
``cryptography``, porque o trabalho que publica a versão não instala mais nada.
"""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from featherbox.core import update_source

MAX_MANIFEST = 64 * 1024
MAX_INSTALLER = 1024**3
MAX_INSTALLED = 10 * 1024**3
PLATFORM = "windows-x86_64"
_PREFIX = b"featherbox-latest-v1\n"
_NOTES_CHARS = 280
_NOTES_LINES = 4
_VERSION = re.compile(r"(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})")
_SHA256 = re.compile(r"[0-9a-f]{64}")


class UpdateError(Exception):
    """A atualização não serve. Mensagem segura para mostrar."""


@dataclass(frozen=True)
class Release:
    version: str
    notes: str
    url: str
    size: int
    sha256: str
    installed_size: int


def parse_version(text: str) -> tuple[int, int, int]:
    match = _VERSION.fullmatch(text) if isinstance(text, str) else None
    if not match:
        raise UpdateError("O número da versão não está no formato esperado.")
    major, minor, patch = match.groups()
    return int(major), int(minor), int(patch)


def installer_url(version: str) -> str:
    return f"{update_source.DOWNLOAD_PREFIX}v{version}/{update_source.INSTALLER_NAME}"


def signed_bytes(data: dict[str, Any]) -> bytes:
    """O que é assinado: tudo menos a assinatura, sem depender da ordem nem dos espaços."""
    body = {name: value for name, value in data.items() if name != "signature"}
    text = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return _PREFIX + text.encode("utf-8")


def verify(raw: bytes, keys: Iterable[str]) -> Release:
    """Confere a assinatura e só então os campos. Qualquer estranheza é recusada."""
    data = _load(raw)
    if not _signed(data, keys):
        raise UpdateError("A atualização não tem uma assinatura válida e foi recusada.")
    return _release(data)


def summary(notes: str) -> str:
    """Primeiras linhas das notas, sem marcas de Markdown e sem a linha do instalador."""
    lines = (line.strip().lstrip("#-*• ") for line in notes.split("\n"))
    kept = [line for line in lines if line and "Setup.exe" not in line]
    text = "\n".join(kept[:_NOTES_LINES])
    if len(text) <= _NOTES_CHARS:
        return text
    return text[: _NOTES_CHARS - 1].rstrip() + "…"


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("chave repetida")
    return data


def _refuse(_text: str) -> None:
    raise ValueError("só números inteiros")


def _load(raw: bytes) -> dict[str, Any]:
    if len(raw) > MAX_MANIFEST:
        raise UpdateError("A descrição da atualização é grande demais e foi recusada.")
    try:
        data = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_unique,
            parse_float=_refuse,
            parse_constant=_refuse,
        )
        _only_simple(data)
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        raise UpdateError("A descrição da atualização não está no formato esperado.")
    return data


def _only_simple(value: Any) -> None:
    if isinstance(value, dict):
        for item in value.values():
            _only_simple(item)
    elif type(value) not in (str, int):  # bool também é int, mas não vale aqui
        raise ValueError("tipo não aceito")


def _signed(data: dict[str, Any], keys: Iterable[str]) -> bool:
    try:
        signature = base64.b64decode(data["signature"], validate=True)
        message = signed_bytes(data)
    except (KeyError, TypeError, ValueError):
        return False
    for key in keys:
        try:
            public = Ed25519PublicKey.from_public_bytes(base64.b64decode(key, validate=True))
            public.verify(signature, message)
        except (InvalidSignature, ValueError):
            continue
        return True
    return False


def _release(data: dict[str, Any]) -> Release:
    if data.get("format") != 1:
        raise UpdateError("Esta atualização usa um formato que esta versão não conhece.")
    version, notes = data.get("version"), data.get("notes")
    parse_version(version)
    platforms = data.get("platforms")
    package = platforms.get(PLATFORM) if isinstance(platforms, dict) else None
    if not isinstance(package, dict) or not isinstance(notes, str):
        raise UpdateError("A descrição da atualização está incompleta.")
    if package.get("url") != installer_url(version):
        raise UpdateError("O endereço do instalador não é o esperado.")
    sha256 = package.get("sha256")
    if not isinstance(sha256, str) or not _SHA256.fullmatch(sha256):
        raise UpdateError("O código de conferência do instalador não está no formato esperado.")
    return Release(
        version=version,
        notes=notes,
        url=package["url"],
        size=_size(package.get("size"), MAX_INSTALLER),
        sha256=sha256,
        installed_size=_size(package.get("installed_size"), MAX_INSTALLED),
    )


def _size(value: Any, limit: int) -> int:
    if not isinstance(value, int) or not 0 < value <= limit:
        raise UpdateError("O tamanho da atualização não é válido.")
    return value
