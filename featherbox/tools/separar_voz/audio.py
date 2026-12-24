"""Leitura da música e gravação de voz e instrumental, sem conhecer o modelo (sem Qt).

O áudio cru é float32 intercalado, estéreo, a 44,1 kHz: 1,27 GB por hora. Fica na pasta de trabalho
recebida, e quem chama apaga a pasta. As funções bloqueiam: chame fora da thread da interface.
"""

from __future__ import annotations

import contextlib
import errno
import json
import math
import os
import re
import secrets
import threading
import unicodedata
import wave
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from featherbox_kit import media
from featherbox_kit.files import same_file, saving_to
from featherbox_kit.programs import ProgramCancelled, ProgramError, run_program

from .engine import RATE

if TYPE_CHECKING:
    from numpy import ndarray

MAX_SECONDS = 3600
MAX_CHANNELS = 8
MAX_SAMPLE_SECONDS = 30
SOUNDS = ("musica", "voz", "instrumental")  # o que ``sample`` sabe tocar
_FRAME = 2 * 4  # bytes de uma amostra dos dois canais, em float32
_BLOCK = 10 * RATE  # amostras por canal lidas de cada vez
_RAW = ("-f", "f32le")
_INVALID = "O som tem valores inválidos. Converta-o para WAV e separe de novo."
_NO_SPACE = "Não há espaço em disco suficiente. Libere espaço e tente de novo."

Progress = Callable[[float], None]


@dataclass(frozen=True)
class Format:
    title: str
    suffix: str
    options: tuple[str, ...]  # do ffmpeg


FORMATS = {  # o primeiro é o padrão
    "wav": Format("WAV de 24 bits", ".wav", ("-c:a", "pcm_s24le", "-f", "wav")),
    "flac": Format(
        "FLAC de 24 bits",
        ".flac",
        ("-c:a", "flac", "-sample_fmt", "s32", "-bits_per_raw_sample", "24", "-f", "flac"),
    ),
    # ID3 2.3: o Explorer do Windows lê nele os acentos do título.
    "mp3": Format(
        "MP3 a 320 kbit/s",
        ".mp3",
        ("-c:a", "libmp3lame", "-b:a", "320k", "-id3v2_version", "3", "-f", "mp3"),
    ),
}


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


@dataclass(frozen=True)
class Saved:
    vocals: Path
    instrumental: Path
    notes: tuple[str, ...]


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
    start: float = 0.0,
    seconds: float | None = None,
    tools: media.Tools | None = None,
    on_progress: Progress | None = None,
    cancel: threading.Event | None = None,
) -> Song:
    """Tira a faixa de som ``track`` (a partir de 0) para um arquivo cru novo em ``folder``.

    Com ``start`` ou ``seconds``, tira só o trecho que começa em ``start``; sem ``seconds``, ele vai
    até o fim. O limite de 1 hora vale para o que é tirado, e não para o arquivo.

    Em erro ou cancelamento, nada fica na pasta.
    """
    with _readable_errors():
        tools = tools or media.find_tools()
        info = read_info(source, tools=tools, cancel=cancel)
        stream = _choose(info, track)
        excerpt = start != 0 or seconds is not None
        length = _length(info, start, seconds)
        media.check_space(folder, 2 * int(length * RATE) * _FRAME)  # a música e a voz
        path = Path(folder).resolve() / f"musica-{secrets.token_hex(4)}.f32"
        # Buracos na faixa viram silêncio, para o som não se adiantar depois deles.
        filters = f"{_to_stereo(stream.channels)},asetpts=PTS-STARTPTS"
        filters += f",aresample={RATE}:async=1:first_pts=0"
        if excerpt:  # contado em amostras, e não por busca: MP3 e AAC só buscam por aproximação
            filters += f",atrim=start={start:.6f}:duration={length:.6f},asetpts=PTS-STARTPTS"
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
                raise AudioError("Não há som nesta faixa ou neste trecho. Escolha outro.")
            _check_length(samples / RATE)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
    notes = _notes(info, stream, None if excerpt else samples / RATE)
    return Song(path, samples, info, stream.channels == 1, notes, excerpt)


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


def _length(info: media.Info, start: float, seconds: float | None) -> float:
    """Duração do que será tirado, em segundos."""
    wanted = info.duration if seconds is None else seconds
    if not (math.isfinite(start) and math.isfinite(wanted)) or start < 0 or wanted <= 0:
        raise AudioError("O trecho escolhido não é válido. Confira o início e a duração.")
    if start >= info.duration:
        raise AudioError(
            f"O trecho começa depois do final da música ({media.format_time(info.duration)})."
        )
    length = min(wanted, info.duration - start)
    _check_length(length)
    return length


def _check_length(seconds: float) -> None:
    if seconds > MAX_SECONDS:
        raise AudioError(
            "A música tem mais de 1 hora, e esse é o limite. Divida o arquivo ou escolha um trecho."
        )


def _to_stereo(channels: int) -> str:
    # Um e dois canais são copiados sem conta: a conversão comum pode baixar o volume do mono.
    if channels > 2:
        return "aformat=channel_layouts=stereo"
    return f"pan=stereo|c0=c0|c1=c{channels - 1}"


def _notes(info: media.Info, stream: media.Stream, seconds: float | None) -> tuple[str, ...]:
    """``seconds`` é a duração encontrada, ou None se só um trecho foi lido."""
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
    if seconds is not None and info.video is None and seconds < info.duration - 1:
        notes.append(
            f"O arquivo informa {media.format_time(info.duration)}, mas só há som até "
            f"{media.format_time(seconds)}. Ele pode estar incompleto."
        )
    return tuple(notes)


# -- gravação -----------------------------------------------------------------
def save(
    song: Song,
    vocals: Path,
    voice_partial: Path,
    instrumental_partial: Path,
    format: str = "wav",
    *,
    excerpt: bool = False,
    tools: media.Tools | None = None,
    on_progress: Progress | None = None,
    cancel: threading.Event | None = None,
) -> tuple[str, ...]:
    """Grava as duas faixas nos caminhos parciais e devolve os avisos da gravação.

    ``vocals`` é a voz crua, do tamanho da música; o instrumental é o que falta para completá-la.
    Os parciais vêm de dois ``files.saving_to``, que só devem publicá-los se esta função terminar.
    Se uma delas passaria do volume máximo, as duas baixam pelo mesmo ganho e continuam somando a
    música. Um arquivo que já existe é recusado. Em erro ou cancelamento, os dois são apagados.

    ``excerpt=True`` confirma que se quer gravar só um trecho: dê a ele o nome de ``names`` com a
    mesma opção.
    """
    kind = FORMATS[format]
    if song.excerpt and not excerpt:
        raise AudioError("Isto é só um trecho. Separe a música inteira antes de salvar.")
    voice, rest = Path(voice_partial).resolve(), Path(instrumental_partial).resolve()
    raw = song.path.with_name(f"instrumental-{secrets.token_hex(4)}.f32")
    with _readable_errors():
        _check_destinations(song, vocals, voice, rest, kind)
        _check_pair(song, vocals)
        tools = tools or media.find_tools()
        _check_space(song, voice.parent)
        tags = _tags(tools, song.info, cancel)
        try:
            peak = _subtract(song, vocals, raw, _part(on_progress, 0, 0.2), cancel)
            gain = 1 / max(1.0, peak)
            for name, source, partial, first in (
                ("da voz", vocals, voice, 0.2),
                ("do instrumental", raw, rest, 0.6),
            ):
                update = _part(on_progress, first, first + 0.4)
                with _naming(name):
                    _encode(tools, song, source, partial, kind, gain, tags, update, cancel)
        except BaseException:
            for partial in (voice, rest):
                with contextlib.suppress(OSError):  # o erro original vale mais que este
                    partial.unlink(missing_ok=True)
            raise
        finally:
            with contextlib.suppress(OSError):
                raw.unlink(missing_ok=True)
    return _gain_note(gain)


def _gain_note(gain: float) -> tuple[str, ...]:
    if gain == 1:
        return ()
    lowered = -20 * math.log10(gain)
    amount = f"{lowered:.1f}".replace(".", ",") if lowered >= 0.1 else "menos de 0,1"
    return (
        f"O volume das duas faixas baixou {amount} dB, por igual, para não distorcer os picos.",
    )


def _check_destinations(song: Song, vocals: Path, voice: Path, rest: Path, kind: Format) -> None:
    if same_file(voice, rest):
        raise AudioError("A voz e o instrumental precisam de nomes diferentes.")
    for partial in (voice, rest):
        if same_file(partial, song.info.path):
            raise AudioError("O arquivo original nunca é alterado. Escolha outro destino.")
        if any(same_file(partial, used) for used in (song.path, vocals)):
            raise AudioError("O destino é um arquivo em uso nesta separação. Escolha outro.")
        if os.path.lexists(partial):
            raise AudioError("O destino já existe e não foi alterado. Escolha outro nome.")
        if partial.suffix.lower() != kind.suffix:
            raise AudioError(f"O destino precisa terminar em {kind.suffix}.")


def _check_pair(song: Song, vocals: Path) -> None:
    """Confere se música e voz têm o mesmo tamanho: sem isso, a conta sairia fora do lugar."""
    if any(path.stat().st_size != song.samples * _FRAME for path in (song.path, vocals)):
        raise AudioError("A voz separada não tem a duração da música. Separe de novo.")


def _check_space(song: Song, folder: Path) -> None:
    raw = song.samples * _FRAME
    tracks = song.samples * 2 * 2 * 3  # duas faixas estéreo em 24 bits, o maior dos formatos
    if folder.stat().st_dev == song.path.parent.stat().st_dev:
        media.check_space(folder, raw + tracks)
    else:
        media.check_space(song.path.parent, raw)
        media.check_space(folder, tracks)


def _check_cancel(cancel: threading.Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise Cancelled("Operação cancelada.")


def _part(on_progress: Progress | None, first: float, last: float) -> Progress:
    """Andamento de uma etapa que vai de ``first`` a ``last`` do total."""

    def update(fraction: float) -> None:
        if on_progress:
            on_progress(first + (last - first) * fraction)

    return update


@contextlib.contextmanager
def _naming(track: str) -> Iterator[None]:
    """Diz no erro qual das duas faixas falhou."""
    try:
        with _readable_errors():
            yield
    except Cancelled:
        raise
    except AudioError as error:
        raise AudioError(
            f"A gravação {track} falhou, e nenhuma faixa foi salva. {error}"
        ) from error


def _read(path: Path, start: int, count: int) -> ndarray:
    """``count`` amostras a partir de ``start``, como ``(amostras, 2)``, sem ler o resto."""
    import numpy as np

    piece = np.fromfile(path, "<f4", 2 * count, offset=start * _FRAME)
    if piece.size != 2 * count:
        raise AudioError("O áudio temporário está incompleto. Separe de novo.")
    return piece.reshape(-1, 2)


def _subtract(
    song: Song, vocals: Path, destination: Path, update: Progress, cancel: threading.Event | None
) -> float:
    """Grava o instrumental cru, por trechos, e devolve o maior pico das duas faixas."""
    import numpy as np

    peak = 0.0
    with destination.open("xb") as file:
        for start in range(0, song.samples, _BLOCK):
            _check_cancel(cancel)
            count = min(_BLOCK, song.samples - start)
            voice = _read(vocals, start, count)
            rest = _read(song.path, start, count) - voice
            if not np.isfinite(rest).all():
                raise AudioError(_INVALID)
            for track in (voice, rest):
                heard = track.mean(axis=1) if song.mono else track
                peak = max(peak, float(np.abs(heard).max()))
            file.write(rest.astype("<f4").tobytes())
            update((start + count) / song.samples)
    return peak


def _encode(
    tools: media.Tools,
    song: Song,
    source: Path,
    partial: Path,
    kind: Format,
    gain: float,
    tags: list[str],
    update: Progress,
    cancel: threading.Event | None,
) -> None:
    channels, seconds = 1 if song.mono else 2, song.samples / RATE
    # Média dos dois lados: a voz do modelo pode não sair igual neles, e a soma continua certa.
    filters = ["pan=mono|c0=0.5*c0+0.5*c1"] if song.mono else []
    if gain != 1:
        filters.append(f"volume={gain:.9g}:precision=float")
    arguments = [
        # Arquivo cru desta ferramenta: a lista de formatos do kit é para a mídia do usuário.
        *("-protocol_whitelist", "file", *_RAW, "-ar", str(RATE), "-ac", "2"),
        *("-i", str(Path(source).resolve()), "-map", "0:a:0", "-ar", str(RATE)),
        *(("-af", ",".join(filters)) if filters else ()),
        *("-map_metadata", "-1", *tags, *kind.options, str(partial)),
    ]
    media.run(tools, arguments, total=seconds, on_progress=update, cancel=cancel)
    saved = media.probe(tools, partial, cancel)
    # O MP3 completa o último bloco, de 1152 amostras, e pode contar mais um de atraso.
    slack = 0.05 + (2 * 1_152 / RATE if kind.suffix == ".mp3" else 0)
    if len(saved.audios) != 1 or saved.audios[0].channels != channels:
        raise AudioError("O arquivo saiu com outros canais e foi descartado.")
    if abs(saved.duration - seconds) > slack:
        raise AudioError("O arquivo saiu com outra duração e foi descartado.")


def _tags(tools: media.Tools, info: media.Info, cancel: threading.Event | None) -> list[str]:
    """Só título e artista do original. Sem conseguir lê-los, as faixas saem sem eles."""
    wanted = "title,artist"
    command = [tools.ffprobe, "-v", "error", "-select_streams", "a:0", "-of", "json"]
    command += ["-show_entries", f"format_tags={wanted}:stream_tags={wanted}"]
    try:
        result = run_program(
            [*command, *media.input_arguments(info.path)], cancel=cancel, timeout=60
        )
        data = json.loads(result.stdout.decode("utf-8", "replace"))
        found = data.get("format", {}).get("tags", {})
        if info.container == "ogg":  # nele, os dados ficam na faixa; nos outros, são o nome dela
            found = data["streams"][0].get("tags", {})
    except ProgramCancelled:
        raise Cancelled("Operação cancelada.") from None
    except (ProgramError, ValueError, LookupError):
        return []
    found = {key.lower(): _printable(str(value))[:300].strip() for key, value in found.items()}
    return [
        part
        for key in wanted.split(",")
        if found.get(key)
        for part in ("-metadata", f"{key}={found[key]}")
    ]


# -- amostra ------------------------------------------------------------------
def sample(
    song: Song,
    vocals: Path,
    which: str,
    destination: Path,
    *,
    start: float = 0.0,
    seconds: float = 15.0,
) -> Path:
    """Grava em ``destination`` um WAV de 16 bits, de até 30 s, para ouvir uma de ``SOUNDS``.

    ``start`` conta do começo de ``song``. No mesmo trecho, as três saem com o mesmo ganho, para a
    comparação ser justa. Um arquivo que já existe é recusado.
    """
    import numpy as np

    if which not in SOUNDS:
        raise ValueError(which)
    if not (math.isfinite(start) and math.isfinite(seconds)) or start < 0 or seconds <= 0:
        raise AudioError("O trecho escolhido não é válido. Confira o início e a duração.")
    first = int(start * RATE)
    count = min(round(min(seconds, MAX_SAMPLE_SECONDS) * RATE), song.samples - first)
    if count <= 0:
        raise AudioError("O trecho começa depois do final da música.")
    with _readable_errors():
        _check_pair(song, vocals)
        music, voice = _read(song.path, first, count), _read(vocals, first, count)
        sounds = dict(zip(SOUNDS, (music, voice, music - voice), strict=True))
        if song.mono:
            sounds = {name: piece.mean(axis=1, keepdims=True) for name, piece in sounds.items()}
        peak = max(float(np.abs(piece).max()) for piece in sounds.values())
        if not math.isfinite(peak):
            raise AudioError(_INVALID)
        data = np.round(sounds[which] / max(1.0, peak) * 32_767).astype("<i2")
        try:
            with saving_to(destination) as partial, wave.open(str(partial), "wb") as file:
                file.setnchannels(data.shape[1])
                file.setsampwidth(2)
                file.setframerate(RATE)
                file.writeframes(data.tobytes())
        except FileExistsError:
            raise AudioError(
                "O destino já existe e não foi alterado. Escolha outro nome."
            ) from None
    return Path(destination)


# -- nomes --------------------------------------------------------------------
def names(title: str, format: str = "wav", *, excerpt: bool = False) -> tuple[str, str]:
    """Nomes sugeridos para a voz e o instrumental, aceitos pelo Windows."""
    title = re.sub(r'[<>:"/\\|?*]+', " ", _printable(title))
    title = " ".join(title.split())
    # Em bytes, porque o limite de muitos sistemas é de 255 por nome; sobra para o resto dele.
    title = title.encode("utf-8")[:180].decode("utf-8", "ignore").strip(" .") or "música"
    # O Windows reserva estes nomes mesmo com extensão: "CON.x - voz.wav" ainda é o console.
    if re.fullmatch(
        r"(?i)con|prn|aux|nul|conin\$|conout\$|(com|lpt)[0-9¹²³]", title.split(".")[0].strip()
    ):
        title = f"_{title}"
    if excerpt:
        title += " - trecho"
    suffix = FORMATS[format].suffix
    return f"{title} - voz{suffix}", f"{title} - instrumental{suffix}"


def _printable(text: str) -> str:
    """Troca por espaço quebras, controles e marcas que invertem o texto na tela."""
    bidi = "\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
    return "".join(
        " " if char in bidi or unicodedata.category(char) in ("Cc", "Cs", "Zl", "Zp") else char
        for char in text
    )
