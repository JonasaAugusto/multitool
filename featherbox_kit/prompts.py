"""Isolamento de texto não confiável nos pedidos à IA (só biblioteca padrão)."""

from __future__ import annotations

import re
import secrets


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
