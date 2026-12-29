"""Ampliação completa, da imagem ao arquivo, sem Qt. O original só é lido."""

from __future__ import annotations

import os
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from featherbox_kit import gpu as gpu_addon
from featherbox_kit.files import same_file
from featherbox_kit.inference import available_memory
from featherbox_kit.processes import ProcessCancelled, ProcessError, run_process

from . import images, model, worker
from .images import MAX_OUTPUT_PIXELS, ImageInfo, UpscaleError, inspect

__all__ = [
    "FACTORS",
    "MAX_OUTPUT_PIXELS",
    "MIN_FREE_MEMORY",
    "WARNING",
    "Cancelled",
    "ImageInfo",
    "Options",
    "Result",
    "Status",
    "UpscaleError",
    "default_models_dir",
    "enlarge",
    "inspect",
    "memory_problem",
    "output_size",
]

FACTORS = (2, 4)
MIN_FREE_MEMORY = 2_500_000_000
RETRYING = "A placa de vídeo falhou. Refazendo no processador…"
WARNING = (
    "A IA inventa os detalhes que faltam: uma letra pequena pode virar outra, e um rosto pode "
    "mudar. O resultado não serve como prova, nem para ler placa ou documento, nem para "
    "identificar alguém."
)


class Cancelled(UpscaleError):
    """A ampliação foi cancelada por quem chamou."""


@dataclass(frozen=True)
class Options:
    factor: int = 2  # 2 ou 4
    quality: str = "rapido"  # "rapido" ou "maximo"


@dataclass
class Status:
    """Estado compartilhado entre a thread da ampliação e quem a acompanha."""

    stage: str = ""
    fraction: float = 0.0
    remaining: float | None = None  # segundos, medidos nos blocos já feitos


@dataclass(frozen=True)
class Result:
    width: int
    height: int
    notes: tuple[str, ...]
    gpu: bool = False  # se foi feito na placa de vídeo


def output_size(info: ImageInfo, options: Options) -> tuple[int, int]:
    """Largura e altura do resultado. Levanta UpscaleError se passar do limite."""
    _check_options(options)
    width, height = info.width * options.factor, info.height * options.factor
    if width * height > MAX_OUTPUT_PIXELS:
        limit = MAX_OUTPUT_PIXELS // 1_000_000
        message = f"O resultado teria {width} x {height}, acima do limite de {limit} megapixels."
        if options.factor > 2 and info.width * info.height * 4 <= MAX_OUTPUT_PIXELS:
            message += " Em 2x, esta imagem cabe."
        raise UpscaleError(message)
    return width, height


def enlarge(
    source: Path,
    partial: Path,
    options: Options,
    models_dir: Path,
    *,
    status: Status | None = None,
    cancel: threading.Event | None = None,
    gpu: Path | None = None,
    target: Callable[..., None] = worker.run,
) -> Result:
    """Amplia ``source`` e grava em ``partial``, no formato da extensão dele.

    ``partial`` vem do ``saving_to`` do kit, que o troca pelo destino só quando tudo dá certo. Em
    erro ou cancelamento ele é apagado. ``gpu`` é a pasta do complemento da placa de vídeo
    (``featherbox_kit.gpu.locate``): se ela falhar, a imagem é refeita no processador, com um aviso
    em ``notes``. Bloqueia: chame fora da thread da interface.
    """
    status = status if status is not None else Status()
    source, partial = Path(source), Path(partial)
    status.stage = "Conferindo a imagem…"
    if same_file(source, partial):
        raise UpscaleError("A imagem ampliada não pode substituir a original.")
    info = inspect(source)
    size = output_size(info, options)
    images.check_output(partial, *size, alpha=info.alpha)
    path = model.locate(models_dir, options.quality)
    if path is None:
        raise UpscaleError("O modelo de ampliação ainda não foi baixado.")
    problem = memory_problem()
    if problem:
        raise UpscaleError(problem)

    task = {
        "source": source,
        "destination": partial,
        "model": path,
        "quality": options.quality,
        "factor": options.factor,
    }

    def follow(kind: str, value: Any) -> None:
        if kind == "stage":
            status.stage = value
        elif kind == "progress":
            status.fraction, status.remaining = value

    def attempt(card: Path | None) -> tuple:
        whole = {**task, "gpu": card}
        return run_process(target, whole, on_message=follow, cancel=cancel, name="ampliação")

    def restart() -> None:
        partial.unlink(missing_ok=True)
        status.stage, status.fraction, status.remaining = RETRYING, 0.0, None

    try:
        (width, height, notes), fell_back = gpu_addon.with_fallback(
            attempt, gpu, before_retry=restart
        )
    except BaseException as error:
        partial.unlink(missing_ok=True)
        if isinstance(error, ProcessCancelled):
            raise Cancelled("Ampliação cancelada.") from None
        if isinstance(error, ProcessError):
            raise UpscaleError(_explain(str(error))) from None
        raise
    return Result(width, height, (*notes, *fell_back), gpu is not None and not fell_back)


def _check_options(options: Options) -> None:
    if options.factor not in FACTORS:
        raise UpscaleError("A ampliação é de 2x ou 4x.")
    if options.quality not in model.MODELS:
        raise UpscaleError("A qualidade é rapido ou maximo.")


def memory_problem() -> str:
    """Por que não há memória livre para começar agora; vazio se houver ou se não der para saber."""
    free = available_memory()
    if free is None or free >= MIN_FREE_MEMORY:
        return ""
    have, need = (f"{value / 1e9:.1f}".replace(".", ",") for value in (free, MIN_FREE_MEMORY))
    return (
        f"Há só {have} GB de memória livres, e a ampliação precisa de {need} GB. "
        "Feche outros programas e tente de novo."
    )


def _explain(message: str) -> str:
    # Uma biblioteca nativa pode encerrar o processo sem dar chance de resposta.
    return f"{message} {worker.NO_MEMORY}" if "encerrou sem resposta" in message else message


def default_models_dir(env: Mapping[str, str] | None = None, quality: str | None = None) -> Path:
    """Onde procurar e baixar os modelos fora do app. Não cria a pasta.

    A do Featherbox vem primeiro, para não baixar de novo o que ele já baixou. Com ``quality``,
    conta só aquele modelo; sem, qualquer um dos dois.
    """
    env = os.environ if env is None else env
    local = env.get("LOCALAPPDATA") or env.get("XDG_DATA_HOME")
    base = Path(local) if local else Path.home() / ".local" / "share"
    app = base / "Featherbox" / "models" / "ampliar_imagem"
    own = base / "ampliar_imagem" / "modelos"  # a mesma que StandaloneContext usa
    wanted = tuple(model.MODELS) if quality is None else (quality,)
    for folder in (app, own):
        if any(model.locate(folder, name) for name in wanted):
            return folder
    return app if app.is_dir() else own
