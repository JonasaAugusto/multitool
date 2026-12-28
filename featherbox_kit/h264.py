"""Vídeo H.264 codificado pela placa de vídeo, só quando ela funciona de verdade (sem Qt).

O padrão das ferramentas continua sendo o libx264, no processador. A placa é uma opção de quem
usa: é mais rápida, e o arquivo costuma sair maior para a mesma qualidade. Constar na lista de
codificadores do ffmpeg não quer dizer nada (aparece sem placa, sem driver e em sessão remota):
``detect`` codifica alguns quadros gerados, com os mesmos parâmetros do trabalho.

Uso, em três passos: ``choose`` diz qual codificador usar (ou nenhum, com o aviso), a ferramenta
monta os argumentos com ``hardware_arguments`` no lugar dos do libx264, e ``with_fallback`` refaz
no processador se a placa falhar no meio. As funções bloqueiam: chame fora da thread da interface.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .programs import ProgramError, is_script, run_program

# Na ordem em que são tentados: o primeiro que passar no teste é o usado.
ENCODERS = {"h264_nvenc": "NVIDIA", "h264_qsv": "Intel", "h264_amf": "AMD"}
TEST_SECONDS = 10.0  # prazo do teste de cada codificador
_TEST_CRF = 20
_TEST_PICTURE = "testsrc2=size=1280x720:rate=30"
_TEST_FRAMES = "8"

LABEL = "Codificar na placa de vídeo"
WARNING = (
    "Mais rápido, mas o arquivo costuma sair maior (nas medidas, de 5% a 60%) e a imagem pode "
    "ficar um pouco diferente. Se a placa falhar, o vídeo é refeito no processador."
)
CHECKING = "Conferindo se a placa de vídeo codifica vídeo…"
NO_FFMPEG = "Sem o ffmpeg instalado, não há como usar a placa de vídeo."
NO_HARDWARE = (
    "Indisponível: nenhum codificador de placa de vídeo (NVIDIA, Intel ou AMD) funcionou no "
    "teste feito com o ffmpeg deste computador."
)
NOT_USED = (
    "A placa de vídeo não pôde ser usada: nenhum codificador dela funcionou no teste. O vídeo "
    "foi feito no processador, como de costume."
)
FELL_BACK = (
    "A placa de vídeo falhou ao codificar este vídeo. Ele foi refeito inteiro no processador, "
    "como de costume."
)

# Quantizador pedido à NVIDIA para cada crf do libx264 (preset medium) que as ferramentas usam,
# escolhido por medida: o maior com SSIM e PSNR iguais ou maiores que os do libx264 em dois vídeos
# de 1080p, um limpo e um com movimento e ruído. Entre dois pontos, vale a reta.
# O quantizador é fixo ("constqp") de propósito: no modo de qualidade do NVENC ("vbr" com "-cq") a
# taxa fica presa perto de 15 Mbit/s, e soltá-la com "-maxrate" faz o arquivo declarar o nível 6.1
# do H.264, que muito aparelho recusa. Assim o nível sai igual ao do libx264 (4.0 em 1080p).
_NVENC_QP = {18: 16, 20: 20, 21: 23, 25: 26, 26: 27, 31: 32}
# Intel e AMD não foram medidos (não havia placa): o número fica abaixo do crf, por segurança.
_UNMEASURED_OFFSET = -4


@dataclass(frozen=True)
class Hardware:
    """Resultado do teste: ``encoder`` vazio quer dizer que nenhum funcionou."""

    encoder: str = ""
    maker: str = ""  # NVIDIA, Intel ou AMD

    def __bool__(self) -> bool:
        return bool(self.encoder)

    @property
    def description(self) -> str:
        """Texto para mostrar junto da opção."""
        return f"Disponível: placa {self.maker}. {WARNING}" if self.encoder else NO_HARDWARE


def hardware_arguments(encoder: str, crf: int) -> list[str]:
    """Argumentos de vídeo para ``encoder``, no lugar de ``-c:v libx264 -preset medium -crf N``.

    O resto do comando (``-pix_fmt yuv420p``, som, filtros, contêiner) fica como a ferramenta já
    monta. ``crf`` é o do libx264 que seria usado: a qualidade pedida à placa é a equivalente.
    """
    if encoder == "h264_nvenc":
        fixed = ("-rc", "constqp", "-qp", str(_nvenc_quality(crf)))
        return ["-c:v", encoder, "-preset", "p5", "-tune", "hq", *fixed]
    quality = str(min(51, max(1, crf + _UNMEASURED_OFFSET)))
    if encoder == "h264_qsv":
        return ["-c:v", encoder, "-preset", "medium", "-global_quality", quality]
    if encoder == "h264_amf":
        fixed = ("-qp_i", quality, "-qp_p", quality, "-qp_b", quality)
        return ["-c:v", encoder, "-quality", "quality", "-rc", "cqp", *fixed]
    raise ValueError(f"Codificador desconhecido: {encoder}")


def _nvenc_quality(crf: int) -> int:
    known = sorted(_NVENC_QP)
    if crf <= known[0]:
        return max(1, _NVENC_QP[known[0]] - (known[0] - crf))
    if crf >= known[-1]:
        return min(51, _NVENC_QP[known[-1]] + (crf - known[-1]))
    low = max(point for point in known if point <= crf)
    high = min(point for point in known if point >= crf)
    if low == high:
        return _NVENC_QP[low]
    slope = (_NVENC_QP[high] - _NVENC_QP[low]) / (high - low)
    return int(_NVENC_QP[low] + slope * (crf - low))  # para baixo: nunca pior que a reta


# -- teste --------------------------------------------------------------------
_found: dict[tuple[str, int, int], Hardware] = {}
_testing = threading.Lock()


def detect(ffmpeg: str, cancel: threading.Event | None = None) -> Hardware:
    """O primeiro codificador de placa que codifica de verdade com este ffmpeg, ou nenhum.

    Leva de meio segundo a alguns segundos na primeira vez; o resultado fica guardado enquanto o
    programa for o mesmo arquivo. Cancelado, responde "nenhum" e não guarda.
    """
    try:
        details = Path(ffmpeg).stat()
    except OSError:
        return Hardware()
    if is_script(ffmpeg):
        return Hardware()
    key = (str(Path(ffmpeg).resolve()), details.st_mtime_ns, details.st_size)
    with _testing:  # dois pedidos ao mesmo tempo fazem um teste só
        if key in _found:
            return _found[key]
        for encoder, maker in ENCODERS.items():
            if cancel is not None and cancel.is_set():
                return Hardware()
            if _works(ffmpeg, encoder, cancel):
                _found[key] = Hardware(encoder, maker)
                return _found[key]
        if cancel is not None and cancel.is_set():
            return Hardware()
        _found[key] = Hardware()
        return _found[key]


def _works(ffmpeg: str, encoder: str, cancel: threading.Event | None) -> bool:
    """Se ``encoder`` codifica alguns quadros gerados, com os parâmetros de um trabalho real."""
    command = [
        *(ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error"),
        *("-f", "lavfi", "-i", _TEST_PICTURE, "-frames:v", _TEST_FRAMES),
        *hardware_arguments(encoder, _TEST_CRF),
        *("-pix_fmt", "yuv420p", "-f", "null", "-"),
    ]
    try:
        return run_program(command, cancel=cancel, timeout=TEST_SECONDS).returncode == 0
    except ProgramError:  # não abriu, passou do prazo ou foi cancelado
        return False


def forget() -> None:
    """Esquece os testes feitos (por exemplo, depois de trocar o driver com o app aberto)."""
    with _testing:
        _found.clear()


# -- uso ----------------------------------------------------------------------
def choose(
    ffmpeg: str, wanted: bool, cancel: threading.Event | None = None
) -> tuple[str, tuple[str, ...]]:
    """O codificador a usar ("" é o libx264) e o aviso, se a placa foi pedida e não há."""
    if not wanted:
        return "", ()
    found = detect(ffmpeg, cancel)
    return (found.encoder, ()) if found else ("", (NOT_USED,))


def with_fallback[T](
    attempt: Callable[[str], T],
    encoder: str,
    *,
    errors: tuple[type[Exception], ...],
    cancelled: tuple[type[Exception], ...] = (),
) -> tuple[T, tuple[str, ...]]:
    """Chama ``attempt(encoder)``; se a placa falhar, ``attempt("")`` refaz tudo no libx264.

    ``attempt`` grava o arquivo inteiro a cada chamada, substituindo o que houver, e deve incluir
    a conferência do resultado: uma saída que não presta também conta como falha. ``errors`` são
    as falhas que valem nova tentativa; ``cancelled``, as de cancelamento, que nunca valem.
    Devolve o resultado e o aviso de que foi refeito no processador.
    """
    if not encoder:
        return attempt(""), ()
    try:
        return attempt(encoder), ()
    except cancelled:
        raise
    except errors:
        pass  # se o motivo foi um cancelamento, a nova tentativa para logo ao começar
    return attempt(""), (FELL_BACK,)
