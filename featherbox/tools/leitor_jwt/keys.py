"""Leitura das chaves que conferem a assinatura e recusa das que não servem.

A chave é segredo: nenhum erro mostra trecho dela. Por isso as exceções das bibliotecas, que às
vezes guardam o texto lido, param em ``_attempt``.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from collections.abc import Callable

from .logic import JwtError

MAX_KEY = 256 * 1024
_HASH_BYTES = {"256": 32, "384": 48, "512": 64}
_CURVES = {
    "ES256": ("secp256r1", "P-256"),
    "ES384": ("secp384r1", "P-384"),
    "ES512": ("secp521r1", "P-521"),
}
_KEY_TYPES = {"RS": "RSA", "PS": "RSA", "ES": "EC", "Ed": "OKP"}
_PRIVATE_FIELDS = {"d", "p", "q", "dp", "dq", "qi", "oth", "k"}
_MARKS = re.compile(
    r"-----\s*(?:BEGIN|END)|---- BEGIN|\b(?:BEGIN|END) [A-Z0-9 ]*(?:KEY|CERTIFICATE)"
    r'|PuTTY-User-Key-File|"kty"\s*:',
    re.IGNORECASE,
)
_SSH = re.compile(r"(?:^|\s)(?:ssh-|ecdsa-sha2-|sk-ssh-|sk-ecdsa-)[a-z0-9@.-]+\s+AAAA")
_SSH_BLOB = re.compile(rb"\x00\x00\x00.(?:ssh-|ecdsa-sha2-|sk-ssh-|sk-ecdsa-)", re.DOTALL)
_PRIVATE_MARK = re.compile(r"PRIVATE[ -]KEY|PuTTY-User-Key-File", re.IGNORECASE)

_PRIVATE_KEY = (
    "Isto é uma chave privada, que serve para assinar. Não a cole em lugar nenhum: para conferir a "
    "assinatura basta a chave pública. Se ela já foi exposta, troque-a."
)
_NOT_A_SECRET = (
    "Isto é uma chave ou um certificado, não um segredo HMAC. Aceitar uma chave pública como "
    "segredo deixaria qualquer pessoa forjar tokens. Confira o algoritmo com quem emite o token."
)


def _attempt[T](function: Callable[..., T], *args: object) -> T | None:
    """O resultado, ou ``None`` se a biblioteca recusar a entrada, seja qual for o erro dela."""
    try:
        return function(*args)
    except Exception:  # chave hostil: cada biblioteca falha de um jeito, às vezes citando a chave
        return None


def _from_base64(text: str) -> bytes | None:
    """Bytes de um base64 comum ou url, com ou sem quebras de linha e preenchimento."""
    compact = "".join(text.split()).rstrip("=").replace("-", "+").replace("_", "/")
    if not compact or len(compact) % 4 == 1:
        return None
    try:
        return base64.b64decode(compact + "=" * (-len(compact) % 4), validate=True)
    except (binascii.Error, ValueError):
        return None


def _is_der(data: bytes) -> bool:
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization

    if data[:1] != b"\x30":  # todo DER de chave ou certificado é uma sequência
        return False
    if _attempt(serialization.load_der_public_key, data) is not None:
        return True
    if _attempt(x509.load_der_x509_certificate, data) is not None:
        return True
    return _is_private_der(data)


def _is_private_der(data: bytes) -> bool:
    from cryptography.hazmat.primitives import serialization

    try:
        serialization.load_der_private_key(data, None)
    except TypeError:  # é uma chave privada, protegida por senha
        return True
    except Exception:
        return False
    return True


def _is_json_key(text: str) -> bool:
    value = _attempt(json.loads, text.strip().lstrip("\ufeff"))
    items = value if isinstance(value, list) else [value]
    return any(isinstance(item, dict) and ("kty" in item or "keys" in item) for item in items)


def _is_key_material(data: bytes, depth: int = 2) -> bool:
    """Se os bytes são uma chave ou um certificado, mesmo dentro de base64 ou hexadecimal."""
    if _is_der(data) or _SSH_BLOB.match(data):
        return True
    text = data.decode("utf-8", "replace")
    if _MARKS.search(text) or _SSH.search(text) or _is_json_key(text):
        return True
    if not depth:
        return False
    text = text.replace("\\n", "")  # quebras de linha escritas por extenso, como em arquivos .env
    inner = (_from_base64(text), _attempt(bytes.fromhex, text))
    return any(_is_key_material(item, depth - 1) for item in inner if item)


def _load_secret(algorithm: str, text: str, is_base64: bool) -> tuple[bytes, tuple[str, ...]]:
    secret = text.encode("utf-8", "surrogatepass")
    if _is_key_material(secret):
        raise JwtError(_NOT_A_SECRET)
    warnings = []
    if is_base64:
        decoded = _from_base64(text)
        if decoded is None:
            raise JwtError("O segredo não está em base64. Confira se ele deve ser usado como está.")
        if _is_key_material(decoded):
            raise JwtError(_NOT_A_SECRET)
        secret = decoded
    elif text != text.strip():
        warnings.append("O segredo começa ou termina com espaço ou quebra de linha, que foi usado.")
    size = _HASH_BYTES[algorithm[2:]]
    if len(secret) < size:
        warnings.append(
            f"Segredo curto demais para uso real: tem {len(secret)} bytes, e o {algorithm} pede "
            f"{size} ou mais."
        )
    return secret, tuple(warnings)


def _pairs(items: list[tuple[str, object]]) -> dict:
    result = dict(items)
    if len(result) < len(items):
        raise ValueError
    return result


def _parse_jwk(text: str) -> dict:
    value = _attempt(lambda: json.loads(text, object_pairs_hook=_pairs))
    if not isinstance(value, dict) or not ("kty" in value or "keys" in value):
        raise JwtError("O JSON não é uma chave JWK nem um conjunto JWKS que se possa ler.")
    return value


def _choose(entries: object, kid: str | None) -> dict:
    keys = [item for item in entries if isinstance(item, dict)] if isinstance(entries, list) else []
    if not keys:
        raise JwtError("O conjunto JWKS não tem nenhuma chave.")
    if any(_PRIVATE_FIELDS & item.keys() for item in keys):
        raise JwtError(_PRIVATE_KEY)
    if kid is None and len(keys) == 1:
        return keys[0]
    found = [item for item in keys if kid is not None and item.get("kid") == kid]
    if len(found) == 1:
        return found[0]
    if found:
        reason = "mais de uma chave tem o kid do token"
    elif kid is None:
        reason = "o token não traz kid"
    else:
        reason = "nenhuma chave tem o kid do token"
    raise JwtError(
        f"Não dá para saber qual chave do conjunto usar: {reason}. Escolha a chave certa e cole "
        "só ela."
    )


def _from_jwk(algorithm: str, item: dict, kid: str | None) -> tuple[object, list[str]]:
    from jwt.algorithms import ECAlgorithm, OKPAlgorithm, RSAAlgorithm

    if item.get("kty") == "oct":
        raise JwtError("Esta JWK guarda um segredo HMAC, que não serve para este algoritmo.")
    if _PRIVATE_FIELDS & item.keys():
        raise JwtError(_PRIVATE_KEY)
    expected = _KEY_TYPES[algorithm[:2]]
    if item.get("kty") != expected:
        raise JwtError(f"A chave não serve para {algorithm}, que pede uma JWK do tipo {expected}.")
    if item.get("alg") not in (None, algorithm):
        raise JwtError(f"A JWK declara outro algoritmo, e não {algorithm}.")
    operations = item.get("key_ops", ["verify"])
    if item.get("use") not in (None, "sig") or not (
        isinstance(operations, list) and "verify" in operations
    ):
        raise JwtError("A JWK declara que não serve para conferir assinaturas.")
    reader = {"RSA": RSAAlgorithm, "EC": ECAlgorithm, "OKP": OKPAlgorithm}[expected]
    key = _attempt(reader.from_jwk, item)
    if key is None:
        raise JwtError("A JWK está incompleta ou com valores errados.")
    warnings = []
    if kid is not None and item.get("kid") not in (None, kid):
        warnings.append("O kid da chave é diferente do kid do token.")
    return key, warnings


def _from_pem(text: str) -> tuple[object, list[str]]:
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization

    data = text.encode("utf-8", "replace")
    if "BEGIN CERTIFICATE" not in text:
        key = _attempt(serialization.load_pem_public_key, data)
        if key is None:
            raise JwtError("A chave pública em PEM está cortada ou não é de um tipo conhecido.")
        return key, []
    key = _attempt(lambda: x509.load_pem_x509_certificate(data).public_key())
    if key is None:
        raise JwtError("O certificado está cortado ou não pôde ser lido.")
    warnings = ["A chave veio de um certificado; a validade e a cadeia dele não foram conferidas."]
    if text.count("BEGIN CERTIFICATE") > 1:
        warnings.append("Há mais de um certificado: só o primeiro foi usado.")
    return key, warnings


def _check_type(algorithm: str, key: object) -> list[str]:
    """Confere o tipo e a curva; devolve o aviso de chave RSA curta."""
    from cryptography.hazmat.primitives.asymmetric import ec, ed448, ed25519, rsa

    if algorithm in _CURVES:
        curve, name = _CURVES[algorithm]
        if not isinstance(key, ec.EllipticCurvePublicKey) or key.curve.name != curve:
            raise JwtError(f"A chave não serve para {algorithm}, que pede a curva {name}.")
    elif algorithm == "EdDSA":
        if not isinstance(key, ed25519.Ed25519PublicKey | ed448.Ed448PublicKey):
            raise JwtError("A chave não serve para EdDSA, que pede Ed25519 ou Ed448.")
    elif not isinstance(key, rsa.RSAPublicKey):
        raise JwtError(f"A chave não serve para {algorithm}, que pede uma chave RSA.")
    elif key.key_size < 2048:
        return [f"Chave RSA fraca: tem {key.key_size} bits, e o mínimo aceitável é 2048."]
    return []


def load_key(
    algorithm: str, text: str, *, kid: str | None, secret_is_base64: bool
) -> tuple[object, tuple[str, ...]]:
    """Chave pronta para ``algorithm`` e os avisos sobre ela.

    ``algorithm`` é o escolhido pelo usuário. ``kid`` vem do token e só escolhe entre as chaves de
    um JWKS colado: nunca é usado como caminho, endereço ou consulta.
    """
    if len(text) > MAX_KEY:
        raise JwtError(f"A chave passa do limite de {MAX_KEY // 1024} KB.")
    if not text.strip():
        raise JwtError("Nenhuma chave foi informada.")
    if algorithm.startswith("HS"):
        return _load_secret(algorithm, text, secret_is_base64)
    text = text.strip().lstrip("\ufeff")
    encoded = _from_base64(text)
    if _PRIVATE_MARK.search(text) or (encoded and _is_private_der(encoded)):
        raise JwtError(_PRIVATE_KEY)
    if text.startswith(("{", "[")):
        item = _parse_jwk(text)
        if "keys" in item:
            item = _choose(item["keys"], kid)
        key, warnings = _from_jwk(algorithm, item, kid)
    elif "-----BEGIN" in text:
        key, warnings = _from_pem(text)
    else:
        raise JwtError(
            "Chave não reconhecida. Use a chave pública ou o certificado em PEM, com as linhas "
            "BEGIN e END, ou uma JWK ou JWKS em JSON."
        )
    return key, (*warnings, *_check_type(algorithm, key))
