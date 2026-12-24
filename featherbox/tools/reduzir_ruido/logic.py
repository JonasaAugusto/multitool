"""Redução de ruído em arquivos de áudio e vídeo (sem Qt).

O caminho tem três passos: ``extract`` tira o som para um arquivo cru, ``clean`` o trata e
``export`` mistura os dois na intensidade escolhida e grava o resultado. Os dois arquivos crus ficam
na pasta recebida: mudar a intensidade só repete o último passo. Quem chama apaga a pasta.

As funções bloqueiam: chame fora da thread da interface.
"""

from __future__ import annotations

import contextlib
import math
import os
import re
import threading
import wave
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from featherbox_kit import media
from featherbox_kit.files import same_file
from featherbox_kit.processes import ProcessCancelled, ProcessError, run_process
from featherbox_kit.programs import ProgramCancelled, ProgramError, run_program

from . import dsp, model, worker

if TYPE_CHECKING:
    from numpy import ndarray

METHODS = ("modelo", "rapido")
MUSIC_WARNING = "O modelo foi feito para voz e pode estragar música."
QUALITY_WARNING = (
    "Ajuda mais quando o ruído é forte. Pode alterar a voz, e numa gravação que já está boa pode "
    "piorar o som. Ouça um trecho antes de salvar."
)
FAST_NOTE = "Opção sem download, só para chiado leve e constante em fala clara."
DEFAULT_STRENGTH = 75
MAX_SECONDS = 3 * 3600
MAX_CHANNELS = 8
SAMPLE_SECONDS = 15  # trecho sugerido para ouvir antes
MAX_SAMPLE_SECONDS = 30
_SAMPLE = 4  # bytes de um float32
_BLOCK = 10 * dsp.RATE  # amostras por canal lidas de cada vez
_RAW = ("-f", "f32le")
_FAST_DELAY = 1_200  # atraso do filtro, em amostras (25 ms)
# Extensão do vídeo: parte do nome do contêiner na leitura e formato de gravação.
_VIDEO = {
    ".mp4": ("mp4", "mp4"),
    ".m4v": ("mp4", "mp4"),
    ".mov": ("mov", "mov"),
    ".mkv": ("matroska", "matroska"),
    ".webm": ("webm", "webm"),
    ".ts": ("mpegts", "mpegts"),
    ".mts": ("mpegts", "mpegts"),
    ".m2ts": ("mpegts", "mpegts"),
}
# Áudio sem vídeo: formato de gravação e taxas que o codificador aceita (vazio: qualquer uma).
_MP3_RATES = (48_000, 44_100, 32_000, 24_000, 22_050, 16_000, 12_000, 11_025, 8_000)
_AUDIO = {
    ".wav": ("wav", ()),
    ".flac": ("flac", ()),
    ".m4a": ("ipod", ()),
    ".mp3": ("mp3", _MP3_RATES),
    ".ogg": ("ogg", ()),
    ".opus": ("opus", ()),
}
_LOSSLESS = ("flac", "alac", "wavpack", "ape", "tta")
_AAC_RATES = (
    *(96_000, 88_200, 64_000, 48_000, 44_100, 32_000, 24_000, 22_050, 16_000, 12_000, 11_025),
    8_000,
)
_QUIETEST, _LOUDEST = -80.0, -30.0  # chiado aceito pelo método rápido, em dB


class NoiseError(Exception):
    """Falha na redução de ruído. A mensagem pode ser mostrada ao usuário."""


class Cancelled(NoiseError):
    """Encerrado a pedido do usuário."""


@dataclass
class Status:
    stage: str = ""
    fraction: float = 0.0


@dataclass(frozen=True)
class Audio:
    """Som extraído: float32 intercalado a 48 kHz. A amostra 0 é o início da faixa de som."""

    path: Path
    channels: int
    samples: int  # por canal
    stream: media.Stream
    info: media.Info
    excerpt: bool = False  # só um trecho, para ouvir: não pode voltar ao vídeo


@dataclass(frozen=True)
class Result:
    path: Path
    duration: float
    notes: tuple[str, ...]


@contextlib.contextmanager
def _readable_errors() -> Iterator[None]:
    try:
        yield
    except media.MediaCancelled as error:
        raise Cancelled(str(error)) from None
    except media.MediaError as error:
        raise NoiseError(str(error)) from error


def _progress(status: Status, stage: str) -> Callable[[float], None]:
    status.stage, status.fraction = stage, 0.0

    def update(fraction: float) -> None:
        status.fraction = fraction

    return update


# -- extração -----------------------------------------------------------------
def read_info(
    source: Path, *, tools: media.Tools | None = None, cancel: threading.Event | None = None
) -> media.Info:
    """Faixas e duração, sem decodificar. ``NoiseError`` se não houver som."""
    with _readable_errors():
        info = media.probe(tools or media.find_tools(), source, cancel)
    if not info.audios:
        raise NoiseError("O arquivo não tem som para tratar.")
    return info


def extract(
    source: Path,
    folder: Path,
    *,
    track: int = 0,
    start: float = 0.0,
    seconds: float | None = None,
    tools: media.Tools | None = None,
    status: Status | None = None,
    cancel: threading.Event | None = None,
) -> Audio:
    """Tira a faixa de som ``track`` (a partir de 0) para um arquivo cru em ``folder``.

    Com ``seconds``, tira só o trecho que começa em ``start``, para ouvir antes de tratar tudo.
    """
    status = status or Status()
    update = _progress(status, "Extraindo o som")
    with _readable_errors():
        tools = tools or media.find_tools()
        info = read_info(source, tools=tools, cancel=cancel)
        stream = _choose(info, track)
        length = _length(info, start, seconds)
        needed = int(length * dsp.RATE) * stream.channels * _SAMPLE
        media.check_space(folder, 3 * needed)  # original, tratado e mistura
        path = Path(folder).resolve() / "original.f32"
        # Buracos na faixa viram silêncio, para o som não se adiantar depois deles.
        filters = f"asetpts=PTS-STARTPTS,aresample={dsp.RATE}:async=1:first_pts=0"
        if seconds is not None:
            filters += f",atrim=start={start:.6f}:duration={length:.6f}"
        arguments = [
            *media.input_arguments(info.path),
            *("-map", f"0:a:{track}", "-af", filters, "-ar", str(dsp.RATE)),
            # O arquivo pode mentir a duração: sem isto, um buraco falso encheria o disco.
            *("-t", str(MAX_SECONDS + 1), "-c:a", "pcm_f32le", *_RAW, str(path)),
        ]
        try:
            media.run(tools, arguments, total=length, on_progress=update, cancel=cancel)
            samples = path.stat().st_size // (_SAMPLE * stream.channels)
            if not samples:
                raise NoiseError("Não há som nesta faixa ou neste trecho.")
            _check_length(samples / dsp.RATE)
            media.check_space(folder, 2 * path.stat().st_size)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
    return Audio(path, stream.channels, samples, stream, info, seconds is not None)


def _choose(info: media.Info, track: int) -> media.Stream:
    if not 0 <= track < len(info.audios):
        raise NoiseError(f"Não há faixa de som {track + 1}: o arquivo tem {len(info.audios)}.")
    stream = info.audios[track]
    if stream.channels > MAX_CHANNELS:
        raise NoiseError(
            f"O som tem {stream.channels} canais, e o limite é {MAX_CHANNELS}. Converta-o para "
            "estéreo antes."
        )
    if stream.channels < 1 or stream.sample_rate < 1:
        raise NoiseError("A faixa de som está corrompida ou é de um tipo não aceito.")
    return stream


def _length(info: media.Info, start: float, seconds: float | None) -> float:
    if seconds is None:
        if start:
            raise ValueError("o início só vale com a duração do trecho")
        _check_length(info.duration)
        return info.duration
    if not (math.isfinite(start) and math.isfinite(seconds)) or start < 0 or seconds <= 0:
        raise NoiseError("O trecho escolhido não é válido.")
    if start >= info.duration:
        raise NoiseError(
            f"O trecho começa depois do final do arquivo ({media.format_time(info.duration)})."
        )
    return min(seconds, MAX_SAMPLE_SECONDS, info.duration - start)


def _check_length(seconds: float) -> None:
    if seconds > MAX_SECONDS:
        raise NoiseError(
            f"O som tem mais de {MAX_SECONDS // 3600} horas, e esse é o limite. Divida o arquivo "
            "em partes menores."
        )


# -- tratamento ---------------------------------------------------------------
def clean(
    audio: Audio,
    folder: Path,
    *,
    method: str = "modelo",
    models_dir: Path | None = None,
    status: Status | None = None,
    cancel: threading.Event | None = None,
    target: Callable[..., None] = worker.run,
) -> Path:
    """Trata o som inteiro e devolve o arquivo cru, com as mesmas amostras de ``audio``.

    Chamar de novo com a mesma pasta troca o resultado anterior. Em erro ou cancelamento, nada fica.
    O modelo roda em ``target``, num processo separado, e nunca é baixado aqui.
    """
    if method not in METHODS:
        raise ValueError(method)
    update = _progress(status or Status(), "Reduzindo o ruído")
    destination = Path(folder).resolve() / "tratado.f32"
    try:
        if method == "rapido":
            _fast(audio, destination, update, cancel)
        else:
            _with_model(audio, destination, models_dir, target, update, cancel)
        if destination.stat().st_size != audio.path.stat().st_size:
            raise NoiseError("O som tratado saiu com outra duração, e foi descartado.")
    except BaseException:
        destination.unlink(missing_ok=True)
        raise
    return destination


def default_models_dir(env: Mapping[str, str] | None = None) -> Path:
    """Onde procurar e baixar o modelo fora do app. Não cria a pasta.

    A do Featherbox vem primeiro, para não baixar de novo o que ele já baixou.
    """
    env = os.environ if env is None else env
    local = env.get("LOCALAPPDATA") or env.get("XDG_DATA_HOME")
    base = Path(local) if local else Path.home() / ".local" / "share"
    app = base / "Featherbox" / "models" / "reduzir_ruido"
    own = base / "reduzir_ruido" / "modelos"  # a mesma que StandaloneContext usa
    for folder in (app, own):
        if model.locate(folder):
            return folder
    return app if app.is_dir() else own


def _with_model(
    audio: Audio,
    destination: Path,
    models_dir: Path | None,
    target: Callable[..., None],
    update: Callable[[float], None],
    cancel: threading.Event | None,
) -> None:
    file = model.locate(models_dir or default_models_dir())
    if file is None:
        raise NoiseError(
            "O modelo de redução de ruído ainda não foi baixado. Baixe-o ou use o método rápido."
        )
    task = {
        "model": file,
        "source": audio.path,
        "destination": destination,
        "channels": audio.channels,
        "samples": audio.samples,
        "threads": os.cpu_count() or 1,  # o processo ainda aplica o próprio limite
    }

    def follow(kind: str, value: float) -> None:
        if kind == "progress":
            update(value)

    try:
        run_process(target, task, on_message=follow, cancel=cancel, name="redução de ruído")
    except ProcessCancelled:
        raise Cancelled("Operação cancelada.") from None
    except ProcessError as error:
        raise NoiseError(str(error)) from error


def _raw_input(path: Path, channels: int) -> list[str]:
    """Entrada crua, feita por esta ferramenta: não passa pelos limites da mídia do usuário."""
    return [*_RAW, "-ar", str(dsp.RATE), "-ac", str(channels), "-i", str(path)]


def _fast(
    audio: Audio,
    destination: Path,
    update: Callable[[float], None],
    cancel: threading.Event | None,
) -> None:
    # O acompanhamento automático do filtro (tn=1) quase não reduzia nada, e nada mesmo com um canal
    # em silêncio: por isso, o nível do chiado é medido aqui.
    filters = f"afftdn=nr=12:nf={_noise_floor(audio):.1f}"
    # Descarta o atraso no começo e o repõe com silêncio no fim: nenhuma amostra sai do lugar.
    filters += f",atrim=start_sample={_FAST_DELAY},apad=whole_len={audio.samples}"
    arguments = [*_raw_input(audio.path, audio.channels), "-af", filters]
    arguments += ["-c:a", "pcm_f32le", *_RAW, str(destination)]
    with _readable_errors():
        media.run(
            media.find_tools(),
            arguments,
            total=audio.samples / dsp.RATE,
            on_progress=update,
            cancel=cancel,
        )


def _noise_floor(audio: Audio) -> float:
    """Nível do chiado, em dB: o dos momentos mais quietos, em até 2.000 pontos do arquivo."""
    import numpy as np

    size = min(audio.samples, dsp.RATE // 10)
    starts = np.unique(np.linspace(0, audio.samples - size, 2_000, dtype=np.int64))
    levels = np.empty((starts.size, audio.channels))
    for row, start in enumerate(starts):
        piece = _read(audio.path, audio.channels, int(start), size)
        levels[row] = np.sqrt(np.mean(np.nan_to_num(piece).astype(np.float64) ** 2, axis=0))
    floors = [
        np.percentile(heard, 10)
        for channel in levels.T
        if (heard := channel[channel > 1e-5]).size  # silêncio digital não diz nada do chiado
    ]
    loudest = 20 * math.log10(max(floors)) if floors else _QUIETEST
    return min(_LOUDEST, max(_QUIETEST, loudest))


def _read(path: Path, channels: int, start: int, count: int) -> ndarray:
    """``count`` amostras por canal a partir de ``start``, sem ler o resto do arquivo."""
    import numpy as np

    offset = start * channels * _SAMPLE
    return np.fromfile(path, "<f4", count * channels, offset=offset).reshape(-1, channels)


# -- mistura ------------------------------------------------------------------
def mix_sample(
    audio: Audio, treated: Path, strength: float, start: float, seconds: float, destination: Path
) -> Path:
    """Grava em ``destination`` um WAV de 16 bits, de até 30 s, para ouvir a mistura.

    ``strength`` vai de 0 (original) a 100 (só o tratado). Com mais de dois canais, sai em mono.
    """
    import numpy as np

    _check_strength(strength)
    if not (math.isfinite(start) and math.isfinite(seconds)) or start < 0 or seconds <= 0:
        raise NoiseError("O trecho escolhido não é válido.")
    first = int(start * dsp.RATE)
    count = min(int(min(seconds, MAX_SAMPLE_SECONDS) * dsp.RATE), audio.samples - first)
    if count <= 0:
        raise NoiseError("O trecho começa depois do final do som.")
    mixed = _mix(audio, treated, strength, first, count)
    if audio.channels > 2:
        mixed = mixed.mean(axis=1, keepdims=True)
    data = np.round(np.clip(np.nan_to_num(mixed), -1, 1) * 32_767).astype("<i2")
    with wave.open(str(destination), "wb") as file:
        file.setnchannels(data.shape[1])
        file.setsampwidth(2)
        file.setframerate(dsp.RATE)
        file.writeframes(data.tobytes())
    return Path(destination)


def _check_strength(strength: float) -> None:
    if not 0 <= strength <= 100:  # recusa também o que não é número
        raise NoiseError("A intensidade vai de 0 a 100.")


def _mix(audio: Audio, treated: Path, strength: float, start: int, count: int) -> ndarray:
    """Média do original e do tratado, com o peso da intensidade, amostra a amostra."""
    if strength == 0:
        return _read(audio.path, audio.channels, start, count)
    after = _read(treated, audio.channels, start, count)
    if strength == 100:
        return after
    before = _read(audio.path, audio.channels, start, count)
    return before + (after - before) * (strength / 100)


@contextlib.contextmanager
def _mixed_file(
    audio: Audio,
    treated: Path,
    strength: float,
    update: Callable[[float], None],
    cancel: threading.Event | None,
) -> Iterator[Path]:
    """Arquivo cru com a mistura, apagado ao sair. Nos extremos, usa o que já existe."""
    if strength in (0, 100):
        yield audio.path if strength == 0 else treated
        return
    path = treated.with_name("mistura.f32")
    try:
        with path.open("wb") as file:
            for start in range(0, audio.samples, _BLOCK):
                if cancel is not None and cancel.is_set():
                    raise Cancelled("Operação cancelada.")
                count = min(_BLOCK, audio.samples - start)
                file.write(_mix(audio, treated, strength, start, count).astype("<f4").tobytes())
                update((start + count) / audio.samples)
        yield path
    finally:
        path.unlink(missing_ok=True)


# -- gravação -----------------------------------------------------------------
def output_suffixes(info: media.Info) -> tuple[str, ...]:
    """Extensões em que o resultado pode ser gravado; a primeira é a sugerida."""
    suffix = info.path.suffix.lower()
    if info.video is not None:
        reader, _ = _VIDEO.get(suffix, ("", ""))
        return (suffix,) if reader and reader in info.container.split(",") else (".mkv",)
    if suffix in _AUDIO:
        return tuple(dict.fromkeys((suffix, ".wav", ".m4a")))
    codec = info.audios[0].codec if info.audios else ""
    exact = codec.startswith("pcm_") or codec in _LOSSLESS
    return (".wav", ".m4a") if exact else (".m4a", ".wav")


def export(
    audio: Audio,
    treated: Path,
    strength: float,
    partial: Path,
    *,
    tools: media.Tools | None = None,
    status: Status | None = None,
    cancel: threading.Event | None = None,
) -> Result:
    """Grava em ``partial``, que deve vir de ``files.saving_to``, a mistura com ``strength``.

    O vídeo é copiado sem recodificar. Em erro ou cancelamento, ``partial`` pode ter conteúdo: não o
    aproveite.
    """
    partial, status = Path(partial).resolve(), status or Status()
    _check_strength(strength)
    if audio.excerpt:
        raise ValueError("um trecho não pode ser exportado; use mix_sample")
    if same_file(partial, audio.info.path):
        raise NoiseError("O arquivo original nunca é alterado. Escolha outro destino.")
    suffixes = output_suffixes(audio.info)
    if partial.suffix.lower() not in suffixes:
        raise NoiseError(f"O destino precisa terminar em {' ou '.join(suffixes)}.")
    with _readable_errors():
        tools = tools or media.find_tools()
        copied = audio.info.size if audio.info.video else 0
        media.check_space(partial.parent, copied + _sound_size(audio))
        layout = _layout(audio, tools, cancel)
        mixing = _progress(status, "Misturando")
        with _mixed_file(audio, treated, strength, mixing, cancel) as raw:
            write = _export_video if audio.info.video else _export_audio
            update = _progress(status, "Gravando")
            notes = write(audio, raw, layout, partial, tools, update, cancel)
        _progress(status, "Conferindo")
        saved = media.probe(tools, partial, cancel)
        _check(audio, saved)
        status.fraction = 1.0
    return Result(partial, saved.duration, notes)


def _check(audio: Audio, saved: media.Info) -> None:
    """Recusa um resultado com outros canais, incompleto ou com o som fora do lugar."""
    old, expected = audio.info, audio.samples / dsp.RATE
    if len(saved.audios) != 1 or saved.audios[0].channels != audio.channels:
        raise NoiseError("O resultado saiu com outro número de canais e foi descartado.")
    sound = saved.audios[0]
    # O codificador completa o último bloco e pode anunciar o início um bloco antes.
    block = 1_024 / (sound.sample_rate or dsp.RATE)
    if old.video is None:
        wrong = abs(saved.duration - expected) > 0.05 + 2 * block
    else:
        if saved.video is None:
            raise NoiseError("O resultado saiu sem o vídeo e foi descartado.")
        before = audio.stream.start - old.video.start
        if abs(sound.start - saved.video.start - before) > 0.03 + block:
            raise NoiseError(
                "O som saiu fora de sincronia com o vídeo; o resultado foi descartado."
            )
        # Cada contêiner conta o último quadro de um jeito, e uma faixa que saiu podia ser a mais
        # longa: a folga aqui só pega um resultado cortado.
        wrong = saved.duration < expected - 0.5 or saved.duration > old.duration + 0.5
        if len(old.audios) == 1 and all(s.kind in ("video", "audio") for s in old.streams):
            wrong = wrong or saved.duration < old.duration - 0.5
    if wrong:
        raise NoiseError("O resultado saiu com outra duração e foi descartado.")


def _sound_size(audio: Audio) -> int:
    return audio.samples * audio.channels * 3  # em 24 bits, o maior dos formatos


def _layout(audio: Audio, tools: media.Tools, cancel: threading.Event | None) -> str:
    """Posição dos alto-falantes no original, como "5.1"; vazia se ele não informa."""
    if audio.channels <= 2:
        return ""
    command = [tools.ffprobe, "-v", "error", "-select_streams", str(audio.stream.index)]
    command += ["-show_entries", "stream=channel_layout", "-of", "csv=p=0"]
    try:
        result = run_program(
            [*command, *media.input_arguments(audio.info.path)], cancel=cancel, timeout=60
        )
    except ProgramCancelled:
        raise Cancelled("Operação cancelada.") from None
    except ProgramError as error:
        raise NoiseError("Não foi possível ler os canais do som.") from error
    found = result.stdout.decode("utf-8", "replace").split()
    return found[0] if found and re.fullmatch(r"[a-z0-9.]+(\([a-z-]+\))?", found[0]) else ""


def _export_video(
    audio: Audio,
    raw: Path,
    layout: str,
    partial: Path,
    tools: media.Tools,
    update: Callable[[float], None],
    cancel: threading.Event | None,
) -> tuple[str, ...]:
    subtitles = any(stream.kind == "subtitle" for stream in audio.info.streams)
    while True:
        arguments = [*_video_arguments(audio, raw, layout, partial, subtitles), str(partial)]
        try:
            media.run(
                tools, arguments, total=audio.info.duration, on_progress=update, cancel=cancel
            )
            return _left_out(audio, subtitles)
        except media.MediaCancelled:
            raise
        except media.MediaError:
            if not subtitles:
                raise
            subtitles = False


def _video_arguments(
    audio: Audio, raw: Path, layout: str, partial: Path, subtitles: bool
) -> list[str]:
    info, stream = audio.info, audio.stream
    output = _VIDEO[partial.suffix.lower()][1]
    codec = "libopus" if output == "webm" else "aac"
    language = ("-metadata:s:a:0", f"language={stream.language}") if stream.language else ()
    return [
        # Com -copyts, vídeo e legendas mantêm os instantes do original; o som é posto no dele.
        *("-copyts", *media.input_arguments(info.path), *_sound_input(raw, audio, layout, codec)),
        *("-map", f"0:{info.video.index}", "-map", "1:a:0"),
        *(("-map", "0:s", "-c:s", "copy") if subtitles else ()),
        # Sem -copyinkf, os quadros de antes do primeiro quadro-chave seriam descartados.
        *("-c:v", "copy", "-copyinkf:v"),
        *("-af", f"asetpts=PTS+{stream.start:.6f}/TB", *_encoder(audio, codec), *language),
        *("-map_metadata", "0", "-map_chapters", "0", "-f", output),
    ]


def _export_audio(
    audio: Audio,
    raw: Path,
    layout: str,
    partial: Path,
    tools: media.Tools,
    update: Callable[[float], None],
    cancel: threading.Event | None,
) -> tuple[str, ...]:
    info, stream, suffix = audio.info, audio.stream, partial.suffix.lower()
    output, rates = _AUDIO[suffix]
    same = stream.codec if suffix == info.path.suffix.lower() else ""
    codec = {
        ".wav": "pcm_s24le",
        ".flac": "flac",
        ".m4a": "alac" if same == "alac" else "aac",
        ".mp3": "libmp3lame",
        ".ogg": same if same == "flac" else "libopus" if same == "opus" else "libvorbis",
        ".opus": "libopus",
    }[suffix]
    # No OGG, título e autor ficam na faixa, e não no arquivo.
    tags = f"0:s:{stream.index}" if info.container == "ogg" else "0"
    arguments = [
        *(*media.input_arguments(info.path), *_sound_input(raw, audio, layout, codec)),
        *("-map", "1:a:0", *_encoder(audio, codec, rates), "-map_metadata", tags),
        *(("-rf64", "auto") if output == "wav" else ()),  # WAV comum não passa de 4 GB
        *("-f", output, str(partial)),
    ]
    media.run(tools, arguments, total=audio.samples / dsp.RATE, on_progress=update, cancel=cancel)
    notes = list(_left_out(audio, True))
    if info.path.suffix.lower() not in _AUDIO:
        notes.append(
            f"O formato original não pode ser gravado; o resultado é {suffix[1:].upper()}."
        )
    return tuple(notes)


def _sound_input(raw: Path, audio: Audio, layout: str, codec: str) -> list[str]:
    arguments = _raw_input(raw, audio.channels)
    if codec == "aac":
        layout = layout.replace("(side)", "")  # mesma ordem de canais, num arranjo que o AAC nomeia
    if layout and codec not in ("libopus", "libvorbis"):  # estes só têm os arranjos comuns
        arguments[arguments.index("-ac") : arguments.index("-i")] = ["-ch_layout", layout]
    return arguments


def _encoder(audio: Audio, codec: str, rates: tuple[int, ...] = ()) -> tuple[str, ...]:
    """Codificador, qualidade e taxa: a do original, sempre que o codificador a aceita."""
    quality = {
        "aac": ("-b:a", f"{max(192, 64 * audio.channels)}k"),
        "libopus": ("-b:a", f"{max(160, 64 * audio.channels)}k"),
        "libmp3lame": ("-q:a", "2"),
        "libvorbis": ("-q:a", "6"),
    }
    rates = {"aac": _AAC_RATES, "libopus": (dsp.RATE,)}.get(codec, rates)
    rate = audio.stream.sample_rate
    rate = rate if not rates or rate in rates else dsp.RATE
    return ("-c:a", codec, *quality.get(codec, ()), "-ar", str(rate))


def _left_out(audio: Audio, subtitles: bool) -> tuple[str, ...]:
    """O que o original tem e a saída não."""
    streams, notes = audio.info.streams, []
    if len(audio.info.audios) > 1:
        number = audio.info.audios.index(audio.stream) + 1
        notes.append(
            f"Só a faixa de som {number} foi tratada e está no resultado; as outras "
            f"{len(audio.info.audios) - 1} ficaram de fora."
            if len(audio.info.audios) > 2
            else f"Só a faixa de som {number} foi tratada e está no resultado; a outra ficou de "
            "fora."
        )
    if not subtitles and any(stream.kind == "subtitle" for stream in streams):
        notes.append("As legendas ficaram de fora: este formato não permite copiá-las.")
    if sum(stream.kind == "video" for stream in streams) > 1:
        notes.append("Capa e outras faixas de vídeo ficaram de fora.")
    if any(stream.kind not in ("video", "audio", "subtitle") for stream in streams):
        notes.append("Faixas de dados, como GPS e anexos, ficaram de fora.")
    if audio.stream.sample_rate > dsp.RATE:
        notes.append("Sons acima de 24 kHz, que não se ouvem, ficaram de fora.")
    return tuple(notes)
