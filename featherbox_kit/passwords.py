"""Senhas novas: sorteio seguro. Só biblioteca padrão."""

from __future__ import annotations

import secrets
import string

MIN_LENGTH = 8
MAX_LENGTH = 128
_SYMBOLS = "!@#$%&*()-_=+[]{};:,.?/|"
_AMBIGUOUS = frozenset("0Oo1lI|")


class PasswordError(ValueError):
    """Mensagem pronta para mostrar. Nunca contém a senha."""


def generate(
    length: int = 20,
    *,
    lower: bool = True,
    upper: bool = True,
    digits: bool = True,
    symbols: bool = True,
    avoid_ambiguous: bool = False,
) -> str:
    """Sorteia uma senha com ao menos um caractere de cada conjunto pedido."""
    if not MIN_LENGTH <= length <= MAX_LENGTH:
        raise PasswordError(f"O tamanho da senha deve ficar entre {MIN_LENGTH} e {MAX_LENGTH}.")
    options = (
        (lower, string.ascii_lowercase),
        (upper, string.ascii_uppercase),
        (digits, string.digits),
        (symbols, _SYMBOLS),
    )
    groups = [
        [char for char in chars if not (avoid_ambiguous and char in _AMBIGUOUS)]
        for wanted, chars in options
        if wanted
    ]
    if not groups:
        raise PasswordError("Escolha ao menos um tipo de caractere.")
    alphabet = [char for group in groups for char in group]
    # Repetir o sorteio inteiro mantém iguais as chances de todas as senhas válidas; forçar um
    # caractere de cada conjunto favoreceria algumas.
    while True:
        password = "".join(secrets.choice(alphabet) for _ in range(length))
        if all(any(char in group for char in password) for group in groups):
            return password
