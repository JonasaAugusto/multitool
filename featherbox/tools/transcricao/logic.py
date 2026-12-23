"""Idiomas, tarefas e formatos de saída da transcrição, sem Qt.

O motor mora em ``featherbox_kit.transcription``; ``transcribe`` e seus tipos são repassados aqui.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

from featherbox_kit.download import is_complete
from featherbox_kit.transcription import model
from featherbox_kit.transcription.runner import (
    Cancelled,
    Result,
    Status,
    TranscriptionError,
    transcribe,
)

__all__ = [
    "Cancelled",
    "FORMATS",
    "LANGUAGES",
    "Result",
    "Status",
    "TASKS",
    "TranscriptionError",
    "default_models_dir",
    "render",
    "timestamp",
    "to_srt",
    "to_text",
    "to_vtt",
    "transcribe",
]

FORMATS = ("txt", "srt", "vtt")
TASKS = {"transcrever": "transcribe", "traduzir": "translate"}
LANGUAGES = (
    ("auto", "Detectar automaticamente"),
    ("pt", "Português"),
    ("en", "Inglês"),
    ("es", "Espanhol"),
    ("fr", "Francês"),
    ("de", "Alemão"),
    ("it", "Italiano"),
    ("ja", "Japonês"),
    ("zh", "Chinês"),
)
PARAGRAPH_GAP = 1.5  # segundos de pausa que abrem um novo parágrafo no texto


def default_models_dir(env: Mapping[str, str] | None = None) -> Path:
    """Onde procurar e baixar o modelo fora do app. Não cria a pasta.

    A do Featherbox vem primeiro, para não baixar de novo o que ele já baixou.
    """
    env = os.environ if env is None else env
    local = env.get("LOCALAPPDATA") or env.get("XDG_DATA_HOME")
    base = Path(local) if local else Path.home() / ".local" / "share"
    app = base / "Featherbox" / "models" / "transcricao"
    own = base / "transcricao" / "modelos"  # a mesma que StandaloneContext usa
    for folder in (app, own):
        if is_complete(folder / model.FOLDER, model.FILES):
            return folder
    return app if app.is_dir() else own


# -- formatos ----------------------------------------------------------------
def to_text(segments: list[tuple[float, float, str]]) -> str:
    paragraphs: list[list[str]] = []
    previous_end = None
    for start, end, text in segments:
        if previous_end is None or start - previous_end >= PARAGRAPH_GAP:
            paragraphs.append([])
        paragraphs[-1].append(text.strip())
        previous_end = end
    return "\n\n".join(" ".join(p) for p in paragraphs) + ("\n" if paragraphs else "")


def timestamp(seconds: float, separator: str = ",") -> str:
    total = max(0, round(seconds * 1000))
    hours, rest = divmod(total, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    secs, millis = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}{separator}{millis:03d}"


def to_srt(segments: list[tuple[float, float, str]]) -> str:
    blocks = [
        f"{index}\n{timestamp(start)} --> {timestamp(end)}\n{text.strip()}\n"
        for index, (start, end, text) in enumerate(segments, 1)
    ]
    return "\n".join(blocks)


def to_vtt(segments: list[tuple[float, float, str]]) -> str:
    blocks = [
        # "-->" dentro da fala quebraria o formato.
        f"{timestamp(start, '.')} --> {timestamp(end, '.')}\n{text.strip().replace('-->', '->')}\n"
        for start, end, text in segments
    ]
    return "WEBVTT\n\n" + "\n".join(blocks)


def render(segments: list[tuple[float, float, str]], fmt: str) -> str:
    writers = {"txt": to_text, "srt": to_srt, "vtt": to_vtt}
    if fmt not in writers:
        raise TranscriptionError(f"Formato desconhecido: {fmt}")
    return writers[fmt](segments)
