"""Nomes de arquivo aceitos: as regras do Windows e as que ele deixa passar.

O Windows cria sem reclamar um ``CON.txt`` que outros programas não abrem e tira em silêncio o
ponto do fim de ``fim.``. Por isso a decisão é tomada aqui, e não pela recusa do sistema.
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

LONGEST_NAME = 255
LONGEST_PATH = 259  # o padrão do Windows; acima disso, muitos programas não abrem o arquivo
_COMPOUND = (".tar.gz", ".tar.bz2", ".tar.xz", ".tar.zst")
_FORBIDDEN = '<>:"/\\|?*'
_RESERVED = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
    f"{device}{digit}" for device in ("COM", "LPT") for digit in "123456789¹²³"
}
# Invisíveis que o Unicode classifica como letra ou acento, e não como formatação.
_BLANK = "\u034f\u115f\u1160\u17b4\u17b5\u3164\uffa0"
_JOINER = "\u200d"  # une emojis num só; em qualquer outro lugar, apenas esconde uma diferença


def split_name(name: str) -> tuple[str, str]:
    """Separa a extensão, com o ponto: ``a.tar.gz`` vira ``("a", ".tar.gz")``.

    Nome que só começa com ponto não tem extensão. Um "final" com espaço também não é uma:
    ``1. Introdução`` é um nome inteiro.
    """
    body = name.lstrip(".")
    dots = len(name) - len(body)
    for extension in _COMPOUND:
        if body.lower().endswith(extension) and len(body) > len(extension):
            cut = len(name) - len(extension)
            return name[:cut], name[cut:]
    cut = body.rfind(".")
    extension = body[cut:] if cut > 0 else ""
    if len(extension) < 2 or any(character.isspace() for character in extension):
        return name, ""
    return name[: dots + cut], extension


def problem(name: str) -> str:
    """Por que ``name`` não pode ser usado, ou ``""`` se pode."""
    if not name.strip():
        return "O nome ficou vazio."
    if name in (".", ".."):
        return f'"{name}" indica uma pasta e não serve de nome.'
    for index, character in enumerate(name):
        if character in _FORBIDDEN:
            return f"O nome tem {character}, que o Windows não aceita."
        category = unicodedata.category(character)
        if category == "Cc":
            return "O nome tem um caractere de controle, como quebra de linha ou tabulação."
        if category == "Cs":
            return "O nome tem um caractere inválido, que muitos programas não leem."
        if _invisible(name, index, category):
            return (
                f"O nome tem um caractere invisível (U+{ord(character):04X}), "
                "que pode disfarçar a extensão ou outro nome."
            )
    if name[0].isspace():
        return "O nome começa com espaço."
    if name[-1].isspace():
        return "O nome termina com espaço, que o Windows retira."
    if name[-1] == ".":
        return "O nome termina com ponto, que o Windows retira."
    device = name.split(".")[0].rstrip().upper()
    if device in _RESERVED:
        return f"{device} é um nome reservado do Windows: outros programas não abririam o arquivo."
    if _length(name) > LONGEST_NAME:
        return f"O nome tem {_length(name)} caracteres; o limite é {LONGEST_NAME}."
    return ""


def path_problem(path: Path, name: str) -> str:
    """Por que o arquivo ``path``, com o nome ``name``, teria um caminho longo demais, ou ``""``.

    Quem já passa do limite pode mudar de nome, desde que o caminho não cresça.
    """
    current, new = _length(str(path)), _length(str(path.parent / name))
    if new <= max(LONGEST_PATH, current):
        return ""
    return f"O caminho completo teria {new} caracteres; o limite é {LONGEST_PATH}."


def key(name: str) -> str:
    """Forma comparável: nomes com a mesma chave são tratados como um só.

    Iguala maiúsculas, acento composto e decomposto e, por cautela, pares que o Windows separa,
    como ``straße`` e ``STRASSE``.
    """
    return normal(normal(name).casefold())


def same_name(a: str, b: str) -> bool:
    return key(a) == key(b)


def normal(name: str) -> str:
    """O nome com os acentos compostos (NFC), a forma que esta ferramenta grava."""
    return unicodedata.normalize("NFC", name)


def visible(name: str) -> str:
    """``name`` para mostrar numa mensagem, com os caracteres que enganam à vista."""
    return "".join(
        f"[U+{ord(character):04X}]"
        if (category := unicodedata.category(character)) in ("Cc", "Cs")
        or _invisible(name, index, category)
        else character
        for index, character in enumerate(name)
    )


def natural_key(name: str) -> tuple[list[int | str], str]:
    """Ordem de gente: ``foto2`` antes de ``foto10``."""
    parts = re.split(r"([0-9]+)", normal(name).casefold())
    # As posições ímpares são sempre os números; o nome original desempata.
    return [int(part) if index % 2 else part for index, part in enumerate(parts)], name


def _length(text: str) -> int:
    """Tamanho como o Windows conta: em unidades UTF-16, e um emoji ocupa duas."""
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def _invisible(name: str, index: int, category: str) -> bool:
    if name[index] == _JOINER:
        around = name[max(index - 1, 0) : index] + name[index + 1 : index + 2]
        return len(around) < 2 or not all(
            unicodedata.category(character) in ("So", "Sk") or character == "\ufe0f"
            for character in around
        )
    return category in ("Cf", "Zl", "Zp") or name[index] in _BLANK
