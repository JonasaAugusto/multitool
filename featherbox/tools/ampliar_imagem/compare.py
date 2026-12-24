"""O mesmo recorte da imagem original e da ampliada, para comparar lado a lado (sem Qt).

A imagem ampliada pode ter 100 megapixels: ela é aberta num processo separado, e só o recorte volta.
Os pontos saem como estão no arquivo, sem aplicar o perfil de cor, nos dois lados.
"""

from __future__ import annotations

import io
import threading
import warnings
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from featherbox_kit.inference import is_out_of_memory, limit_memory
from featherbox_kit.processes import ProcessCancelled, ProcessError, run_process

from . import images
from .images import UpscaleError
from .logic import Cancelled
from .worker import MEMORY_LIMIT

if TYPE_CHECKING:
    from PIL.Image import Image as Picture

_BACKDROP = (200, 200, 200)  # atrás da transparência
_FAILED = "Não foi possível montar a comparação."


@dataclass(frozen=True)
class View:
    """Imagens em PNG. ``box`` é o recorte, em frações: esquerda, topo, direita e base."""

    before: bytes  # original ampliada do modo comum
    after: bytes
    overview: bytes  # original inteira, reduzida
    box: tuple[float, float, float, float]


def view(
    source: Path,
    enlarged: Path,
    *,
    center: tuple[float, float] = (0.5, 0.5),
    size: tuple[int, int] = (340, 255),
    overview: int = 200,
    cancel: threading.Event | None = None,
    target: Callable[..., None] | None = None,
) -> View:
    """Recorte de até ``size`` pontos da imagem ampliada em volta de ``center`` (frações).

    Bloqueia: chame fora da thread da interface.
    """
    task = {
        "source": Path(source),
        "enlarged": Path(enlarged),
        "center": center,
        "size": size,
        "overview": overview,
    }
    try:
        return View(*run_process(target or run, task, cancel=cancel, name="comparação"))
    except ProcessCancelled:
        raise Cancelled("Comparação cancelada.") from None
    except ProcessError as error:
        raise UpscaleError(str(error)) from None


def run(queue: Any, task: dict[str, Any]) -> None:
    """Alvo do processo separado."""
    limit_memory(MEMORY_LIMIT)
    try:
        queue.put(("done", build(**task)))
    except Exception as error:  # o processo precisa sempre explicar por que parou
        if isinstance(error, UpscaleError):
            message = str(error)
        elif is_out_of_memory(error):
            message = f"{_FAILED} Faltou memória."
        else:
            message = f"{_FAILED} ({type(error).__name__})"
        queue.put(("error", message))


def build(
    source: Path,
    enlarged: Path,
    center: tuple[float, float],
    size: tuple[int, int],
    overview: int,
) -> tuple[bytes, bytes, bytes, tuple[float, float, float, float]]:
    from PIL import Image

    original = _original(source)
    with warnings.catch_warnings():
        # O aviso do Pillow começa abaixo dos 100 megapixels que esta ferramenta gera.
        warnings.simplefilter("ignore", Image.DecompressionBombWarning)
        with Image.open(enlarged, formats=("PNG", "JPEG", "WEBP")) as image:
            width, height = image.size
            box = _box((width, height), center, size)
            after = _flat(image.crop(box))
    scale = original.width / width, original.height / height
    part = (box[0] * scale[0], box[1] * scale[1], box[2] * scale[0], box[3] * scale[1])
    before = original.resize(after.size, Image.Resampling.BICUBIC, box=part)
    original.thumbnail((overview, overview))
    fractions = (box[0] / width, box[1] / height, box[2] / width, box[3] / height)
    return _png(before), _png(after), _png(original), fractions


def _original(source: Path) -> Picture:
    """A original como o modelo a recebeu: em pé, em RGB de 8 bits."""
    from PIL import Image

    decoded = images.load(source)
    picture = Image.fromarray(decoded.color)
    if decoded.alpha is not None:
        picture.putalpha(Image.fromarray(decoded.alpha))
    return _flat(picture)


def _flat(image: Picture) -> Picture:
    from PIL import Image

    if image.mode in ("RGBA", "LA"):
        image = image.convert("RGBA")
        backdrop = Image.new("RGBA", image.size, (*_BACKDROP, 255))
        image = Image.alpha_composite(backdrop, image)
    return image.convert("RGB")


def _box(
    whole: tuple[int, int], center: tuple[float, float], size: tuple[int, int]
) -> tuple[int, int, int, int]:
    """Recorte dentro da imagem, o mais perto possível do centro pedido."""
    starts, ends = [], []
    for length, where, wanted in zip(whole, center, size, strict=True):
        side = min(length, wanted)
        start = min(max(round(length * where - side / 2), 0), length - side)
        starts.append(start)
        ends.append(start + side)
    return starts[0], starts[1], ends[0], ends[1]


def _png(image: Picture) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "PNG", compress_level=1)
    return buffer.getvalue()
