"""Senhas novas: sorteio seguro e regra de aceitação. Só biblioteca padrão."""

from __future__ import annotations

import secrets
import string
import unicodedata

MIN_NEW = 12  # senha escolhida pela pessoa
MIN_LENGTH = 8  # senha sorteada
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


def check_new(password: str, confirmation: str) -> None:
    """Recusa senha nova fraca ou digitada errado.

    Não corta espaços nem normaliza: quem cifra decide que bytes usar.
    """
    if len(password) < MIN_NEW:
        raise PasswordError(f"Use uma senha com pelo menos {MIN_NEW} caracteres.")
    if password.isspace():
        raise PasswordError("A senha não pode ter só espaços.")
    if any(unicodedata.category(char) == "Cc" for char in password):
        raise PasswordError("A senha tem um caractere invisível de controle. Digite-a de novo.")
    if password != confirmation:
        raise PasswordError("A senha e a confirmação estão diferentes.")
