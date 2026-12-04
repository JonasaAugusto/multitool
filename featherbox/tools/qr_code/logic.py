"""Geração de QR Code, sem Qt."""

from __future__ import annotations

import io
import re

import segno

FORMATS = ("png", "svg")
ERROR_LEVELS = ("l", "m", "q", "h")
_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


class QrError(ValueError):
    pass


def generate(
    text: str,
    *,
    fmt: str = "png",
    error: str = "m",
    scale: int = 10,
    border: int = 4,
    dark: str = "#000000",
    light: str = "#ffffff",
) -> bytes:
    if not text.strip():
        raise QrError("Digite o conteúdo do QR Code.")
    if fmt not in FORMATS or error not in ERROR_LEVELS:
        raise QrError("Formato ou nível de correção inválido.")
    if not 1 <= scale <= 50 or not 0 <= border <= 20:
        raise QrError("Tamanho ou margem fora dos limites.")
    if not (_COLOR.match(dark) and _COLOR.match(light)):
        raise QrError("Use cores no formato #RRGGBB.")
    if dark.lower() == light.lower():
        raise QrError("As cores do código e do fundo precisam ser diferentes.")
    try:
        code = segno.make(text, error=error, micro=False, boost_error=False)
    except segno.DataOverflowError as failure:
        raise QrError("Conteúdo grande demais para um único QR Code.") from failure
    buffer = io.BytesIO()
    code.save(buffer, kind=fmt, scale=scale, border=border, dark=dark, light=light)
    return buffer.getvalue()
