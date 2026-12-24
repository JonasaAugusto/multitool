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
import threading
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from featherbox_kit import media
from featherbox_kit.processes import ProcessCancelled, ProcessError, run_process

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
MAX_SECONDS = 3 * 3600
MAX_CHANNELS = 8
SAMPLE_SECONDS = 15  # trecho sugerido para ouvir antes
MAX_SAMPLE_SECONDS = 30
_SAMPLE = 4  # bytes de um float32
_RAW = ("-f", "f32le")
_FAST_DELAY = 1_200  # atraso do filtro, em amostras (25 ms)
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
