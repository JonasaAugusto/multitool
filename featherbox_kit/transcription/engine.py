"""Inferência do Whisper sobre o CTranslate2.

Importa numpy: carregue este módulo apenas no processo de transcrição (ou em testes).
O algoritmo de janelas, marcações de tempo e nova tentativa segue o do Whisper original
(openai/whisper, licença MIT). O áudio chega já decodificado (16 kHz, mono, float32), por isso
nenhuma biblioteca de decodificação é necessária aqui.
"""

from __future__ import annotations

import zlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

SAMPLE_RATE = 16000
N_FFT = 400
HOP = 160
CHUNK_SAMPLES = 30 * SAMPLE_RATE
N_FRAMES = CHUNK_SAMPLES // HOP  # 3000
SECONDS_PER_STEP = 0.02  # cada marcação de tempo
SAMPLES_PER_STEP = int(SECONDS_PER_STEP * SAMPLE_RATE)
MAX_LENGTH = 448
TEMPERATURES = (0.0, 0.2, 0.4, 0.6, 0.8, 1.0)
SILENCE_PEAK = 2e-3  # abaixo disto a janela é silêncio digital (cerca de -54 dBFS)


@dataclass(frozen=True)
class Segment:
    start: float
    end: float
    text: str


# -- características ---------------------------------------------------------
def _hz_to_mel(hz: np.ndarray) -> np.ndarray:
    """Escala mel de Slaney (a usada no treino do Whisper)."""
    linear = hz / (200.0 / 3)
    knee = 1000.0 / (200.0 / 3)
    log_step = np.log(6.4) / 27.0
    return np.where(hz >= 1000.0, knee + np.log(np.maximum(hz, 1.0) / 1000.0) / log_step, linear)


def _mel_to_hz(mel: np.ndarray) -> np.ndarray:
    knee = 1000.0 / (200.0 / 3)
    log_step = np.log(6.4) / 27.0
    return np.where(mel >= knee, 1000.0 * np.exp(log_step * (mel - knee)), mel * (200.0 / 3))


def mel_filters(n_mels: int) -> np.ndarray:
    limits = _hz_to_mel(np.array([0.0, SAMPLE_RATE / 2]))
    points = _mel_to_hz(np.linspace(limits[0], limits[1], n_mels + 2))
    bins = np.fft.rfftfreq(N_FFT, 1.0 / SAMPLE_RATE)
    widths = np.diff(points)
    ramps = points[:, None] - bins[None, :]
    lower = -ramps[:-2] / widths[:-1, None]
    upper = ramps[2:] / widths[1:, None]
    weights = np.maximum(0.0, np.minimum(lower, upper))
    weights *= (2.0 / (points[2:] - points[:-2]))[:, None]
    return weights.astype(np.float32)


def log_mel(audio: np.ndarray, filters: np.ndarray) -> np.ndarray:
    """Espectrograma log-mel (n_mels x 3000) de uma janela de até 30 s."""
    window = np.zeros(CHUNK_SAMPLES, dtype=np.float32)
    window[: min(len(audio), CHUNK_SAMPLES)] = audio[:CHUNK_SAMPLES]
    padded = np.pad(window, N_FFT // 2, mode="reflect")
    frames = np.lib.stride_tricks.sliding_window_view(padded, N_FFT)[::HOP][:N_FRAMES]
    hann = np.hanning(N_FFT + 1)[:-1].astype(np.float32)
    power = np.abs(np.fft.rfft(frames * hann, n=N_FFT)) ** 2
    mel = filters @ power.T.astype(np.float32)
    spec = np.log10(np.maximum(mel, 1e-10))
    spec = np.maximum(spec, spec.max() - 8.0)
    return ((spec + 4.0) / 4.0).astype(np.float32)


# -- marcações de tempo ------------------------------------------------------
def split_segments(
    tokens: list[int], timestamp_begin: int, window_samples: int
) -> tuple[list[tuple[float, float, list[int]]], int]:
    """Divide a saída de uma janela em trechos (início, fim, tokens), em segundos relativos.

    Devolve também quantas amostras avançar: quando a fala foi cortada no fim da janela, a
    próxima começa no último tempo fechado.
    """
    is_time = [t >= timestamp_begin for t in tokens]
    single_ending = len(tokens) >= 2 and not is_time[-2] and is_time[-1]
    boundaries = [i for i in range(1, len(tokens)) if is_time[i] and is_time[i - 1]]
    window_seconds = window_samples / SAMPLE_RATE
    segments: list[tuple[float, float, list[int]]] = []
    advance = window_samples

    def seconds(token: int) -> float:
        return (token - timestamp_begin) * SECONDS_PER_STEP

    def text_of(chunk: list[int]) -> list[int]:
        return [t for t in chunk if t < timestamp_begin]

    if boundaries:
        if single_ending:
            boundaries.append(len(tokens))
        last = 0
        for current in boundaries:
            chunk = tokens[last:current]
            start = seconds(chunk[0]) if chunk[0] >= timestamp_begin else 0.0
            end = seconds(chunk[-1]) if chunk[-1] >= timestamp_begin else window_seconds
            segments.append((start, end, text_of(chunk)))
            last = current
        if not single_ending:
            position = (tokens[last - 1] - timestamp_begin) * SAMPLES_PER_STEP
            if 0 < position < window_samples:
                advance = position
    else:
        times = [t for t in tokens if t >= timestamp_begin]
        end = window_seconds
        if times and times[-1] != timestamp_begin:
            end = seconds(times[-1])
        start = seconds(tokens[0]) if tokens and is_time[0] else 0.0
        segments.append((start, end, text_of(tokens)))
    return segments, advance


def compression_ratio(text: str) -> float:
    data = text.encode("utf-8")
    return len(data) / len(zlib.compress(data)) if data else 0.0


# -- transcrição -------------------------------------------------------------
class Transcriber:
    def __init__(
        self,
        model: Any,
        tokenizer: Any,
        n_mels: int = 128,
        to_features: Callable[[np.ndarray], Any] = lambda a: a,
        beam_size: int = 5,
    ) -> None:
        self.model = model
        self.tokenizer = tokenizer
        self.filters = mel_filters(n_mels)
        self.to_features = to_features
        self.beam_size = beam_size

    def _id(self, token: str) -> int:
        value = self.tokenizer.token_to_id(token)
        if value is None:
            raise ValueError(f"O tokenizador não conhece {token}")
        return value

    def features(self, audio: np.ndarray) -> Any:
        return self.to_features(log_mel(audio, self.filters)[None, ...])

    def detect_language(self, audio: np.ndarray) -> tuple[str, float]:
        """Usa a primeira janela que não é silêncio."""
        """Soma as probabilidades de até três janelas com som: uma abertura atípica não decide."""
        scores: dict[str, float] = {}
        windows = 0
        start = 0
        while start < len(audio) and windows < 3:
            start += leading_silence(audio[start : start + CHUNK_SAMPLES])
            window = audio[start : start + CHUNK_SAMPLES]
            if leading_silence(window) < len(window):
                found = self.model.detect_language(self.features(window))
                for token, probability in found[0]:
                    scores[token] = scores.get(token, 0.0) + float(probability)
                windows += 1
            start += CHUNK_SAMPLES
        if not scores:
            return "en", 0.0
        token = max(scores, key=scores.get)
        return token.strip("<|>"), scores[token] / windows

    def transcribe(
        self,
        audio: np.ndarray,
        language: str | None = None,
        task: str = "transcribe",
        on_segment: Callable[[Segment], None] | None = None,
        on_progress: Callable[[float], None] | None = None,
    ) -> tuple[list[Segment], str]:
        if len(audio) == 0:
            return [], language or ""
        if not language:
            language, _ = self.detect_language(audio)
        eot = self._id("<|endoftext|>")
        timestamp_begin = self._id("<|notimestamps|>") + 1
        previous_start = self._id("<|startofprev|>")
        start_sequence = [
            self._id("<|startoftranscript|>"),
            self._id(f"<|{language}|>"),
            self._id(f"<|{task}|>"),
        ]
        segments: list[Segment] = []
        history: list[int] = []
        seek = 0
        total = len(audio)
        duration = total / SAMPLE_RATE
        while seek < total:
            window = audio[seek : seek + CHUNK_SAMPLES]
            size = len(window)
            if size < SAMPLE_RATE // 10:  # sobra menor que 100 ms
                break
            quiet = leading_silence(window)
            if quiet >= size:
                seek += size
                history = []
            elif quiet > SAMPLE_RATE:
                # Pula a pausa longa: os tempos ficam certos e o modelo não inventa texto nela.
                seek += quiet - SAMPLE_RATE // 5
            else:
                prompt = list(start_sequence)
                if history:
                    prompt = [previous_start, *history[-(MAX_LENGTH // 2 - 1) :], *prompt]
                tokens, logprob, no_speech, temperature = self._decode(
                    self.features(window), prompt, timestamp_begin, eot
                )
                if no_speech > 0.6 and logprob < -1.0:
                    seek += size
                    history = []
                else:
                    pieces, advance = split_segments(tokens, timestamp_begin, size)
                    offset = seek / SAMPLE_RATE
                    for start, end, ids in pieces:
                        text = self.tokenizer.decode([i for i in ids if i < eot]).strip()
                        if not text:
                            continue
                        begin = min(offset + start, duration)
                        finish = min(max(offset + end, begin), duration)
                        segment = Segment(round(begin, 2), round(finish, 2), text)
                        segments.append(segment)
                        history.extend(ids)
                        if on_segment:
                            on_segment(segment)
                    if temperature > 0.5:  # saída instável: não contamina a próxima janela
                        history = []
                    seek += advance
            if on_progress:
                on_progress(min(1.0, seek / total))
        if on_progress:
            on_progress(1.0)
        return segments, language

    def _decode(self, features: Any, prompt: list[int], timestamp_begin: int, eot: int):
        """Gera os tokens de uma janela, subindo a temperatura se a saída degenerar."""
        suppress = [-1]
        for name in (
            "<|transcribe|>",
            "<|translate|>",
            "<|startoftranscript|>",
            "<|startofprev|>",
            "<|startoflm|>",
        ):
            value = self.tokenizer.token_to_id(name)
            if value is not None:
                suppress.append(value)
        best = None
        for temperature in TEMPERATURES:
            options: dict[str, Any] = (
                {"beam_size": self.beam_size}
                if temperature == 0
                else {"beam_size": 1, "sampling_topk": 0, "sampling_temperature": temperature}
            )
            result = self.model.generate(
                features,
                [prompt],
                max_length=MAX_LENGTH,
                return_scores=True,
                return_no_speech_prob=True,
                suppress_blank=True,
                suppress_tokens=suppress,
                max_initial_timestamp_index=50,
                **options,
            )[0]
            tokens = [t for t in result.sequences_ids[0] if t != eot]
            # O CTranslate2 devolve a média por token; o limiar do Whisper conta o fim do texto.
            logprob = result.scores[0] * len(tokens) / (len(tokens) + 1)
            text = self.tokenizer.decode([t for t in tokens if t < timestamp_begin and t < eot])
            repetitive = compression_ratio(text) > 2.4
            unsure = logprob < -1.0
            silent = result.no_speech_prob > 0.6 and unsure
            candidate = (tokens, logprob, float(result.no_speech_prob), temperature)
            if silent or not (repetitive or unsure):
                return candidate
            if best is None or (not repetitive and logprob > best[1]):
                best = candidate
        return best


def leading_silence(window: np.ndarray) -> int:
    """Amostras de silêncio digital no começo; o tamanho inteiro se não houver som."""
    loud = np.flatnonzero(np.abs(window) >= SILENCE_PEAK)
    return int(loud[0]) if loud.size else len(window)


def load_transcriber(folder: Path, device: str, compute_type: str) -> Transcriber:
    import ctranslate2
    from tokenizers import Tokenizer

    from .system import cpu_threads

    # Na GPU as threads da CPU não contam: fica o padrão da biblioteca.
    threads = cpu_threads() if device == "cpu" else 0
    model = ctranslate2.models.Whisper(
        str(folder), device=device, compute_type=compute_type, intra_threads=threads
    )
    tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
    n_mels = 128
    preprocessor = folder / "preprocessor_config.json"
    if preprocessor.is_file():
        import json

        n_mels = int(json.loads(preprocessor.read_text("utf-8")).get("feature_size", n_mels))
    return Transcriber(
        model,
        tokenizer,
        n_mels=n_mels,
        to_features=lambda a: ctranslate2.StorageView.from_array(np.ascontiguousarray(a)),
    )
