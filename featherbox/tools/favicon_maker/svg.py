"""Prepara um SVG para o Qt desenhar: só com o que está dentro do próprio arquivo. Sem Qt."""

from __future__ import annotations

import base64
import binascii
import re
from xml.etree import ElementTree

from .logic import IconError

_INVALID = "SVG inválido ou sem tamanho definido."
_EXTERNAL = (
    "O SVG depende de outro arquivo ou de uma imagem que não dá para usar. Incorpore as imagens a "
    "ele, em PNG ou JPEG, e tente de novo."
)
_EMBEDDED = re.compile(r"data:image/(?:png|jpe?g|gif|webp|bmp);base64,", re.IGNORECASE)
# O Qt reconhece a imagem pelo conteúdo, e não pelo tipo declarado: um SVG dentro do outro passaria.
_PICTURES = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF8", b"RIFF", b"BM")


class _Writer(ElementTree.C14NWriterTarget):
    """Reescreve o XML com as entidades resolvidas, sem DTD, comentários nem instruções."""

    def pi(self, target: str, data: str | None = None) -> None:
        pass

    def start(self, tag: str, attrs: dict[str, str]) -> None:
        if tag.rpartition("}")[2] != "a":  # o link de um texto não é aberto ao desenhar
            for name, value in attrs.items():
                if name.rpartition("}")[2].lower() in ("href", "src"):
                    _check_reference(value.strip())
        super().start(tag, attrs)


def _check_reference(value: str) -> None:
    if not value or value.startswith("#"):
        return
    if match := _EMBEDDED.match(value):
        try:
            content = base64.b64decode("".join(value[match.end() :].split()), validate=True)
        except (binascii.Error, ValueError):
            content = b""
        if content.startswith(_PICTURES):
            return
    raise IconError(_EXTERNAL)


def self_contained(data: bytes) -> bytes:
    """O mesmo desenho, pronto para o Qt. ``IconError`` se ele depende de algo de fora."""
    pieces: list[str] = []
    parser = ElementTree.XMLParser(target=_Writer(pieces.append))
    try:
        parser.feed(data)
        parser.close()
    except IconError:
        raise
    except (ElementTree.ParseError, ValueError, LookupError, RecursionError) as error:
        raise IconError(_INVALID) from error
    return "".join(pieces).encode("utf-8")
