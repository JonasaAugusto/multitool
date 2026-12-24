"""Logging com loguru, rotação e remoção de segredos."""

from __future__ import annotations

import logging
import re
import sys
import traceback
from pathlib import Path

from loguru import logger

_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"sk-[A-Za-z0-9_\-]{8,}"), "sk-***"),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-/+=]{8,}"), "Bearer ***"),
    (re.compile(r"ya29\.[A-Za-z0-9_\-.]+"), "ya29.***"),
    (re.compile(r"AIza[A-Za-z0-9_\-]{20,}"), "AIza***"),
    (re.compile(r"1//[A-Za-z0-9_\-]{10,}"), "1//***"),
    (re.compile(r"GOCSPX-[A-Za-z0-9_\-]+"), "GOCSPX-***"),
    (
        re.compile(
            r"(?i)\b(client_secret|refresh_token|access_token|api_key|password|senha|code_verifier|code)"
            r"([\"']?\s*[:=]\s*[\"']?)[^\s\"'&,}]{6,}"
        ),
        r"\1\2***",
    ),
]


def redact(text: str) -> str:
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def _patch(record) -> None:
    message = record["message"]
    exception = record["exception"]
    if exception is not None:
        # O traceback é formatado aqui para também passar pelo filtro de segredos.
        trace = "".join(traceback.format_exception(*exception))
        message = f"{message}\n{trace}"
        record["exception"] = None
    record["message"] = redact(message)


class _KitHandler(logging.Handler):
    """Leva ao loguru, que remove os segredos, o que o kit e as ferramentas registram em logging."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            logger.opt(exception=record.exc_info).log(record.levelname, "{}", record.getMessage())
        except Exception:
            self.handleError(record)


_kit_handler = _KitHandler()
# Usam o logging padrão para também funcionarem fora do app.
_FORWARDED = ("featherbox_kit", "featherbox.tools")


def setup_logging(logs_dir: Path | None, *, console: bool = True) -> None:
    logger.remove()
    logger.configure(patcher=_patch)
    for name in _FORWARDED:
        source = logging.getLogger(name)
        source.setLevel(logging.INFO)
        source.addHandler(_kit_handler)  # repetir a chamada não duplica: é sempre o mesmo objeto
    if console and sys.stderr is not None:
        logger.add(sys.stderr, level="INFO", backtrace=False, diagnose=False)
    if logs_dir is not None:
        logs_dir.mkdir(parents=True, exist_ok=True)
        logger.add(
            logs_dir / "featherbox.log",
            level="INFO",
            rotation="1 MB",
            retention=3,
            encoding="utf-8",
            backtrace=False,
            diagnose=False,  # nunca despejar valores de variáveis locais no log
        )
