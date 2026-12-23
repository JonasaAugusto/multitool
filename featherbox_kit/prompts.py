"""Isolamento de texto não confiável e leitura segura da resposta da IA (só biblioteca padrão)."""

from __future__ import annotations

import re
import secrets
from typing import Any


class Isolation:
    """Delimita texto de fora com marcadores que quem o escreveu não consegue adivinhar.

    O prompt de sistema precisa citar os marcadores e dizer que o conteúdo é dado, não instrução.
    Isso reduz a injeção de instruções, mas não a elimina: trate a resposta como não confiável.
    """

    def __init__(self, nonce: str | None = None) -> None:
        self.nonce = secrets.token_hex(8) if nonce is None else nonce

    def wrap(self, name: str, text: str) -> str:
        if self.nonce in text:
            raise ValueError("O texto já contém o marcador de isolamento.")
        return f"<{name}-{self.nonce}>\n{text}\n</{name}-{self.nonce}>"

    def strip(self, text: str) -> str:
        """Tira da resposta os marcadores que a IA repetiu; o resto do texto fica como está."""
        return re.sub(rf"</?[\w-]{{1,64}}-{re.escape(self.nonce)}>", "", text)


def as_text(value: Any) -> str:
    """Texto sem espaços nas pontas, ou "" se o valor não for texto (número, nulo, lista...).

    Substitutos Unicode soltos, que impediriam gravar ou copiar o texto, viram "?".
    """
    if not isinstance(value, str):
        return ""
    return value.encode("utf-8", "replace").decode("utf-8").strip()


def as_texts(value: Any) -> tuple[str, ...]:
    """Os textos não vazios de uma lista; o que não for texto é ignorado."""
    return tuple(filter(None, map(as_text, value))) if isinstance(value, list) else ()
