"""Leitura da música e gravação de voz e instrumental, sem conhecer o modelo (sem Qt).

O áudio cru é float32 intercalado, estéreo, a 44,1 kHz: 1,27 GB por hora. Fica na pasta de trabalho
recebida, e quem chama apaga a pasta. As funções bloqueiam: chame fora da thread da interface.
"""

from __future__ import annotations

import contextlib
import errno
import secrets
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from featherbox_kit import media

from .engine import RATE

MAX_SECONDS = 3600
MAX_CHANNELS = 8
_FRAME = 2 * 4  # bytes de uma amostra dos dois canais, em float32
_RAW = ("-f", "f32le")
_NO_SPACE = "Não há espaço em disco suficiente. Libere espaço e tente de novo."

Progress = Callable[[float], None]


class AudioError(Exception):
    """Falha ao ler ou gravar a música. A mensagem pode ser mostrada ao usuário."""


class Cancelled(AudioError):
    """Encerrado a pedido do usuário."""


@dataclass(frozen=True)
class Song:
    """Música extraída. A amostra 0 é o início da faixa de som."""

    path: Path
    samples: int  # por canal
    info: media.Info
    mono: bool  # o original tem um canal só, repetido nos dois do áudio cru
    notes: tuple[str, ...]  # o que mudou em relação ao original
    excerpt: bool  # só um trecho


@contextlib.contextmanager
def _readable_errors() -> Iterator[None]:
    try:
        yield
    except media.MediaCancelled as error:
        raise Cancelled(str(error)) from None
    except media.MediaError as error:
        message = str(error)
        if "corrompido" in message:
            message += " Tente outra cópia dele ou converta-o para WAV antes."
        elif message == "Não há espaço em disco suficiente.":
            message = _NO_SPACE
        raise AudioError(message) from error
    except OSError as error:  # sem o caminho do arquivo
        if error.errno == errno.ENOSPC:
            raise AudioError(_NO_SPACE) from error
        reason = error.strerror or type(error).__name__
        raise AudioError(f"Não foi possível ler ou gravar o áudio: {reason}.") from error


# -- leitura ------------------------------------------------------------------
def read_info(
    source: Path, *, tools: media.Tools | None = None, cancel: threading.Event | None = None
) -> media.Info:
    """Faixas e duração, sem decodificar. ``AudioError`` se não houver som."""
    with _readable_errors():
        info = media.probe(tools or media.find_tools(), source, cancel)
    if not info.audios:
        raise AudioError("O arquivo não tem som. Escolha uma música ou um vídeo com som.")
    return info


def extract(
    source: Path,
    folder: Path,
    *,
    track: int = 0,
    tools: media.Tools | None = None,
    on_progress: Progress | None = None,
    cancel: threading.Event | None = None,
) -> Song:
    """Tira a faixa de som ``track`` (a partir de 0) para um arquivo cru novo em ``folder``.

    Em erro ou cancelamento, nada fica na pasta.
    """
    with _readable_errors():
        tools = tools or media.find_tools()
        info = read_info(source, tools=tools, cancel=cancel)
        stream = _choose(info, track)
        length = info.duration
        _check_length(length)
        media.check_space(folder, 2 * int(length * RATE) * _FRAME)  # a música e a voz
        path = Path(folder).resolve() / f"musica-{secrets.token_hex(4)}.f32"
        filters = ",".join(
            [
                _to_stereo(stream.channels),
                # Buracos na faixa viram silêncio, para o som não se adiantar depois deles.
                f"asetpts=PTS-STARTPTS,aresample={RATE}:async=1:first_pts=0",
            ]
        )
        arguments = [
            *media.input_arguments(info.path),
            *("-map", f"0:a:{track}", "-af", filters, "-ar", str(RATE), "-ac", "2"),
            # O arquivo pode mentir a duração: sem isto, um buraco falso encheria o disco.
            *("-t", str(MAX_SECONDS + 1), "-c:a", "pcm_f32le", *_RAW, str(path)),
        ]
        try:
            media.run(tools, arguments, total=length, on_progress=on_progress, cancel=cancel)
            samples = path.stat().st_size // _FRAME
            if not samples:
                raise AudioError("Não há som nesta faixa. Escolha outra faixa ou outro arquivo.")
            _check_length(samples / RATE)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
    notes = _notes(info, stream, length, samples / RATE)
    return Song(path, samples, info, stream.channels == 1, notes, excerpt=False)


def _choose(info: media.Info, track: int) -> media.Stream:
    if not 0 <= track < len(info.audios):
        raise AudioError(f"Não há faixa de som {track + 1}: o arquivo tem {len(info.audios)}.")
    stream = info.audios[track]
    if stream.channels > MAX_CHANNELS:
        raise AudioError(
            f"O som tem {stream.channels} canais, e o limite é {MAX_CHANNELS}. Converta-o para "
            "estéreo antes."
        )
    if stream.channels < 1 or stream.sample_rate < 1:
        raise AudioError(
            "A faixa de som está corrompida ou é de um tipo não aceito. Converta-a para WAV antes."
        )
    return stream


def _check_length(seconds: float) -> None:
    if seconds > MAX_SECONDS:
        raise AudioError(
            "A música tem mais de 1 hora, e esse é o limite. Divida o arquivo em partes menores."
        )


def _to_stereo(channels: int) -> str:
    # Um e dois canais são copiados sem conta: a conversão comum pode baixar o volume do mono.
    if channels > 2:
        return "aformat=channel_layouts=stereo"
    return f"pan=stereo|c0=c0|c1=c{channels - 1}"


def _notes(
    info: media.Info, stream: media.Stream, expected: float, seconds: float
) -> tuple[str, ...]:
    notes = []
    if stream.sample_rate != RATE:
        rate = f"{stream.sample_rate / 1000:g}".replace(".", ",")
        notes.append(f"O original tem {rate} kHz; as faixas saem em 44,1 kHz.")
    if stream.channels > 2:
        notes.append(f"O original tem {stream.channels} canais, misturados aqui em estéreo.")
    if len(info.audios) > 1:
        number = info.audios.index(stream) + 1
        notes.append(f"Só a faixa de som {number}, de {len(info.audios)}, foi usada.")
    # Num vídeo, é comum o som acabar antes da imagem.
    if info.video is None and seconds < expected - 1:
        notes.append(
            f"O arquivo informa {media.format_time(expected)}, mas só há som até "
            f"{media.format_time(seconds)}. Ele pode estar incompleto."
        )
    return tuple(notes)
