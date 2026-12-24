"""Reconhecimento com os modelos PP-OCR (via RapidOCR e ONNX Runtime), tudo na CPU.

Importa Pillow e numpy: carregue só no processo de OCR ou em testes. Os modelos usados vêm dentro
do pacote `rapidocr`; nada é baixado.
"""

from __future__ import annotations

import importlib.util
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageOps, ImageSequence, UnidentifiedImageError

from featherbox.core.images import FORMATS, HINT
from featherbox.tools.ocr.layout import Item

MODELS = ("PP-OCRv6_det_small.onnx", "PP-OCRv6_rec_small.onnx")
_MAX_SIDE = 3000
_TILE = 2200  # imagens muito altas (capturas de conversas, páginas web) são lidas em faixas
_TILE_SEARCH = 400
_CONFIDENT = 0.90
_MAX_PAGES = 200


class OcrError(Exception):
    pass


def models_folder() -> Path:
    spec = importlib.util.find_spec("rapidocr")
    if spec is None or not spec.origin:
        raise OcrError("O pacote rapidocr não está instalado.")
    return Path(spec.origin).parent / "models"


def load_engine() -> Callable[[np.ndarray], list[Item]]:
    """Devolve uma função imagem RGB -> trechos reconhecidos."""
    folder = models_folder()
    missing = [name for name in MODELS if not (folder / name).is_file()]
    if missing:
        # Sem os arquivos o RapidOCR tentaria baixá-los: aqui nada acessa a rede.
        raise OcrError(f"Modelos de OCR ausentes ({', '.join(missing)}). Reinstale o rapidocr.")
    import onnxruntime
    from rapidocr import RapidOCR

    onnxruntime.disable_telemetry_events()
    engine = RapidOCR(
        params={
            "Global.log_level": "critical",
            # O classificador de linha invertida erra em texto claro sobre fundo escuro; a
            # orientação é resolvida para a imagem inteira em recognize().
            "Global.use_cls": False,
            "Global.max_side_len": _MAX_SIDE,
            "Global.model_root_dir": str(folder),
            # Uma linha por vez: na CPU é tão rápido quanto em lotes e usa bem menos memória.
            "Rec.rec_batch_num": 1,
        }
    )

    def read(pixels: np.ndarray) -> list[Item]:
        output = engine(pixels[:, :, ::-1].copy())  # o RapidOCR espera BGR
        boxes = getattr(output, "boxes", None)
        if boxes is None or output.txts is None:
            return []
        items = []
        for box, text, score in zip(boxes, output.txts, output.scores, strict=True):
            if text.strip():
                xs, ys = box[:, 0], box[:, 1]
                items.append(
                    Item(
                        text.strip(),
                        float(score),
                        float(xs.min()),
                        float(ys.min()),
                        float(xs.max()),
                        float(ys.max()),
                    )
                )
        return items

    return read


# -- imagem ------------------------------------------------------------------
def load_pages(source: Path) -> list[Image.Image]:
    """RGB, orientação do EXIF aplicada, transparência sobre branco. TIFF pode ter páginas."""
    try:
        with Image.open(source, formats=FORMATS) as image:
            frames = []
            count = getattr(image, "n_frames", 1) if image.format == "TIFF" else 1
            if count > _MAX_PAGES:
                raise OcrError(f"{source.name}: {count} páginas; o limite é {_MAX_PAGES}.")
            for index, frame in enumerate(ImageSequence.Iterator(image)):
                if index >= count:
                    break
                frames.append(_normalize(frame))
            return frames
    except Image.DecompressionBombError as error:
        raise OcrError(f"{source.name}: imagem grande demais para processar.") from error
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as error:
        raise OcrError(f"{source.name}: imagem corrompida ou não suportada. {HINT}") from error


def _normalize(frame: Image.Image) -> Image.Image:
    image = ImageOps.exif_transpose(frame.copy())
    if image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info:
        rgba = image.convert("RGBA")
        # Texto escuro ou claro sobre transparência: usa o fundo que dá contraste.
        alpha = np.asarray(rgba.getchannel("A")) > 128
        gray = np.asarray(rgba.convert("L"))
        light_ink = alpha.any() and alpha.mean() < 0.9 and gray[alpha].mean() > 180
        background = Image.new("RGB", rgba.size, (0, 0, 0) if light_ink else (255, 255, 255))
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    if image.mode in ("I;16", "I;16B", "I", "F"):
        values = np.asarray(image, dtype=np.float32)
        spread = float(values.max() - values.min()) or 1.0
        image = Image.fromarray(((values - values.min()) / spread * 255).astype(np.uint8))
    return image.convert("RGB")


def tiles(pixels: np.ndarray) -> list[tuple[int, np.ndarray]]:
    """(deslocamento vertical, faixa). Corta nas linhas mais uniformes, entre as de texto."""
    height, width = pixels.shape[:2]
    if height <= 1.5 * _TILE or height <= 2 * width:
        return [(0, pixels)]
    result = []
    top = 0
    while height - top > 1.25 * _TILE:
        window = pixels[top + _TILE - _TILE_SEARCH : top + _TILE]
        flatness = window.std(axis=(1, 2))
        # Entre as linhas igualmente uniformes, o meio do maior respiro.
        calm = np.flatnonzero(flatness <= flatness.min() + 1.0)
        groups = np.split(calm, np.flatnonzero(np.diff(calm) > 1) + 1)
        widest = max(groups, key=len)
        cut = top + _TILE - _TILE_SEARCH + int(widest[len(widest) // 2])
        result.append((top, pixels[top:cut]))
        top = cut
    result.append((top, pixels[top:]))
    return result


def _read_tiled(read, pixels: np.ndarray) -> list[Item]:
    items: list[Item] = []
    for offset, tile in tiles(pixels):
        for item in read(tile):
            items.append(
                Item(
                    item.text,
                    item.score,
                    item.left,
                    item.top + offset,
                    item.right,
                    item.bottom + offset,
                )
            )
    return items


def _quality(items: list[Item]) -> float:
    """Quanto texto foi lido com segurança; trechos "em pé" indicam orientação errada."""
    if not items:
        return 0.0
    total = sum(len(i.text) * i.score**4 for i in items)
    upright = sum(
        len(i.text) for i in items if i.right - i.left >= i.bottom - i.top or len(i.text) < 3
    )
    return total * (0.25 + 0.75 * upright / sum(len(i.text) for i in items))


def _doubtful(items: list[Item]) -> bool:
    if not items:
        return True
    letters = sum(len(i.text) for i in items)
    mean = sum(len(i.text) * i.score for i in items) / letters
    standing = sum(len(i.text) > 2 and i.bottom - i.top > i.right - i.left for i in items)
    return mean < _CONFIDENT or standing > len(items) / 2


@dataclass(frozen=True)
class Page:
    items: list[Item]
    rotation: int  # graus no sentido horário aplicados para ler
    width: int
    height: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "rotation": self.rotation,
            "width": self.width,
            "height": self.height,
            "items": [(i.text, i.score, i.left, i.top, i.right, i.bottom) for i in self.items],
        }


def recognize(read, image: Image.Image, auto_rotate: bool = True) -> Page:
    """Lê a página; se o resultado for duvidoso, tenta também as outras três orientações."""
    best = Page(_read_tiled(read, np.asarray(image)), 0, image.width, image.height)
    if auto_rotate and _doubtful(best.items):
        score = _quality(best.items)
        for clockwise in (90, 180, 270):
            turned = image.rotate(-clockwise, expand=True)
            items = _read_tiled(read, np.asarray(turned))
            # Margem: só gira se for claramente melhor.
            if _quality(items) > score * 1.15:
                score = _quality(items)
                best = Page(items, clockwise, turned.width, turned.height)
    return best
