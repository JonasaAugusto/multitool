"""Senha de entrada do app, opcional e escolhida na primeira abertura.

Ela fecha a janela para quem usa o mesmo Windows. NÃO cifra nada a mais: os dados já são cifrados
com a chave que a DPAPI guarda, e quem controla o usuário do Windows ainda chega a eles. Por isso
esquecer a senha não custa os dados, e o código de recuperação só libera a criação de outra.

Nada disto entra no backup: a escolha vale para este computador.
"""

from __future__ import annotations

import base64
import binascii
import hmac
import json
import os
import secrets
from typing import Any

from featherbox.core.crypto import Cipher, CryptoError, derive_key
from featherbox.core.settings import SettingsService

MIN_PASSWORD = 6
MAX_PASSWORD = 1024
_COST = 2**15  # ~80 ms: a conferência roda na janela
_RECORD = "login.senha"
_SKIPPED = "login.sem_senha"
_ALPHABET = "ABCDEFGHJKMNPQRSTVWXYZ23456789"  # sem 0/O, 1/I/L e U
_GROUPS, _SIZE = 4, 5


class LoginError(Exception):
    """A mensagem já serve para a tela."""


def new_recovery_code() -> str:
    letters = [secrets.choice(_ALPHABET) for _ in range(_GROUPS * _SIZE)]
    return "-".join("".join(letters[i : i + _SIZE]) for i in range(0, len(letters), _SIZE))


def check_new_password(password: str, again: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise LoginError(f"A senha precisa de pelo menos {MIN_PASSWORD} caracteres.")
    if len(password) > MAX_PASSWORD:
        raise LoginError("A senha é longa demais.")
    if password != again:
        raise LoginError("As senhas não são iguais.")


def _digest(text: str) -> dict[str, str]:
    salt = os.urandom(16)
    return {
        "sal": base64.b64encode(salt).decode("ascii"),
        "valor": derive_key(text, salt, n=_COST).decode("ascii"),
    }


def _plain_code(code: str) -> str:
    return "".join(c for c in code.upper() if c.isalnum())


class Login:
    def __init__(self, settings: SettingsService, cipher: Cipher) -> None:
        self._settings = settings
        self._cipher = cipher

    @property
    def enabled(self) -> bool:
        return self._settings.get_state(_RECORD) is not None

    @property
    def pending(self) -> bool:
        """A pessoa ainda não escolheu. Quem já tinha desligado o login antigo já escolheu."""
        return not (self.enabled or self._settings.get_state(_SKIPPED, False))

    def create(self, password: str, code: str) -> None:
        """Cria ou troca a senha; o código anterior deixa de valer."""
        check_new_password(password, password)
        record = {"senha": _digest(password), "codigo": _digest(_plain_code(code))}
        self._settings.set_state(_RECORD, self._cipher.encrypt(json.dumps(record)))

    def skip(self) -> None:
        """Usar sem senha; também tira a que houver."""
        self._settings.set_state(_SKIPPED, True)
        self._settings.set_state(_RECORD, None)

    def check(self, password: str) -> bool:
        return self._matches("senha", password)

    def check_code(self, code: str) -> bool:
        return self._matches("codigo", _plain_code(code))

    def _matches(self, name: str, text: str) -> bool:
        """Um registro estragado não abre nada: nem vira “sem senha”."""
        if not text or len(text) > MAX_PASSWORD:
            return False
        try:
            record: dict[str, Any] = json.loads(
                self._cipher.decrypt(self._settings.get_state(_RECORD))
            )
            salt = base64.b64decode(record[name]["sal"], validate=True)
            expected = record[name]["valor"].encode("ascii")
        except (CryptoError, AttributeError, KeyError, TypeError, ValueError, binascii.Error):
            return False
        try:
            return hmac.compare_digest(derive_key(text, salt, n=_COST), expected)
        except UnicodeEncodeError:  # metade de um par, que o teclado não digita
            return False
