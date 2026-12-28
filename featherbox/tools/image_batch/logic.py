"""Recorte, redimensionamento e marca d'água em lote, sem Qt. Os originais só são lidos."""

from __future__ import annotations

import io
import os
import re
import threading
import zipfile
from collections import deque
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from featherbox_kit import images
from featherbox_kit.processes import ProcessCancelled

if TYPE_CHECKING:
    from .background import Mask

IMAGE_TYPES = ("png", "jpg", "jpeg", "webp", "bmp", "gif", "tif", "tiff")
RESIZE_MODES = ("none", "fit", "exact", "percent")
CROP_MODES = ("none", "aspect", "margins", "subject")
POSITIONS = (
    "top-left",
    "top",
    "top-right",
    "left",
    "center",
    "right",
    "bottom-left",
    "bottom",
    "bottom-right",
    "tile",
)
BACKGROUNDS = ("keep", "transparent")  # ou uma cor #RRGGBB
FORMATS = ("keep", "jpg", "png", "webp")
MAX_FILES = 500
MAX_PIXELS = 100_000_000
MAX_SIDE = 20_000
PREVIEW_SIDE = 700
MAX_WORKERS = 8
# Pixels abertos ao mesmo tempo no lote. Pouco acima de uma imagem do tamanho máximo: várias fotos
# comuns andam juntas, e a memória fica perto da que uma imagem enorme, sozinha, já pedia.
_PIXEL_BUDGET = 120_000_000
_EXTENSIONS = {
    "JPEG": "jpg",
    "MPO": "jpg",
    "PNG": "png",
    "WEBP": "webp",
    "BMP": "bmp",
    "TIFF": "tif",
    "GIF": "gif",
}
_TARGETS = {"jpg": "JPEG", "png": "PNG", "webp": "WEBP"}
_TRANSPARENT = ("PNG", "WEBP", "TIFF")  # os que guardam o contorno suave
_FAINT = 8  # de 0 a 255: abaixo disto, o ponto é fundo
_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


class ImageError(ValueError):
    pass


@dataclass(frozen=True)
class Options:
    crop: str = "none"
    aspect: tuple[int, int] = (1, 1)
    margins: tuple[int, int, int, int] = (0, 0, 0, 0)  # esquerda, topo, direita, base
    resize: str = "none"
    width: int = 0  # em "fit", 0 = sem limite nesse eixo
    height: int = 0
    percent: int = 100
    upscale: bool = False
    text: str = ""
    logo: Path | None = None
    position: str = "bottom-right"
    opacity: int = 60  # %
    size: int = 25  # largura da marca em % da largura da imagem
    color: str = "#ffffff"
    format: str = "keep"
    quality: int = 90
    background: str = "keep"
    margin: int = 5  # em crop "subject": folga em % do lado maior do assunto

    @property
    def has_watermark(self) -> bool:
        return bool(self.text.strip() or self.logo)

    @property
    def needs_mask(self) -> bool:
        """Se é preciso separar o assunto antes, com ``background.masks``."""
        return self.background != "keep" or self.crop == "subject"

    def validate(self) -> None:
        if self.crop not in CROP_MODES or self.resize not in RESIZE_MODES:
            raise ImageError("Modo de recorte ou redimensionamento inválido.")
        if self.format not in FORMATS or self.position not in POSITIONS:
            raise ImageError("Formato ou posição inválida.")
        if not (1 <= self.opacity <= 100 and 1 <= self.size <= 100 and 1 <= self.quality <= 100):
            raise ImageError("Opacidade, tamanho da marca ou qualidade fora de 1 a 100.")
        if self.crop in ("aspect", "subject") and min(self.aspect) < 1:
            raise ImageError("Proporção de recorte inválida.")
        if not 0 <= self.margin <= 100:
            raise ImageError("A folga em volta do assunto vai de 0 a 100%.")
        if self.crop == "margins" and (min(self.margins) < 0 or not any(self.margins)):
            raise ImageError("Informe quantos pixels cortar de cada lado.")
        if not (0 <= self.width <= MAX_SIDE and 0 <= self.height <= MAX_SIDE):
            raise ImageError(f"Largura e altura vão até {MAX_SIDE} px.")
        if self.resize == "fit" and not (self.width or self.height):
            raise ImageError("Informe a largura e/ou a altura máxima.")
        if self.resize == "exact" and not (self.width and self.height):
            raise ImageError("Informe largura e altura.")
        if self.resize == "percent" and not 1 <= self.percent <= 1000:
            raise ImageError("O percentual deve ficar entre 1 e 1000.")
        if not _COLOR.match(self.color):
            raise ImageError("Use a cor no formato #RRGGBB.")
        if self.background not in BACKGROUNDS and not _COLOR.match(self.background):
            raise ImageError("Escolha fundo transparente ou uma cor no formato #RRGGBB.")
        if self.background == "transparent" and self.format == "jpg":
            raise ImageError("JPG não guarda transparência. Escolha uma cor de fundo, PNG ou WebP.")
        if self.text.strip() and self.logo:
            raise ImageError("Use texto ou imagem como marca d'água, não os dois.")
        untouched = self.crop == "none" and self.resize == "none" and self.format == "keep"
        if untouched and not (self.has_watermark or self.needs_mask):
            raise ImageError("Escolha pelo menos uma operação.")


# -- operações --------------------------------------------------------------
def _largest(size: tuple[int, int], aspect: tuple[int, int]) -> tuple[int, int]:
    (width, height), (ratio_w, ratio_h) = size, aspect
    if width * ratio_h > height * ratio_w:  # larga demais: corta as laterais
        return max(1, round(height * ratio_w / ratio_h)), height
    return width, max(1, round(width * ratio_h / ratio_w))


def crop_around(
    size: tuple[int, int], box: tuple[int, int, int, int], aspect: tuple[int, int], margin: int
) -> tuple[int, int, int, int]:
    """Recorte na proporção pedida, centrado no assunto e sem sair da imagem.

    Perto da borda, encosta nela. Se faltar espaço, a folga diminui; o assunto só é cortado se for
    maior que o maior recorte possível nessa proporção.
    """
    (left, top, right, bottom), (ratio_w, ratio_h) = box, aspect
    gap = 2 * round(max(right - left, bottom - top) * margin / 100)
    width, height = right - left + gap, bottom - top + gap
    if width * ratio_h >= height * ratio_w:
        height = -(-width * ratio_h // ratio_w)
    else:
        width = -(-height * ratio_w // ratio_h)
    limit = _largest(size, aspect)
    if width > limit[0] or height > limit[1]:
        width, height = limit
    x = min(max(0, (left + right - width) // 2), size[0] - width)
    y = min(max(0, (top + bottom - height) // 2), size[1] - height)
    return x, y, x + width, y + height


def crop_box(size: tuple[int, int], options: Options) -> tuple[int, int, int, int]:
    width, height = size
    if options.crop == "margins":
        left, top, right, bottom = options.margins
        if left + right >= width or top + bottom >= height:
            raise ImageError(f"O recorte é maior que a imagem ({width} x {height}).")
        return left, top, width - right, height - bottom
    if options.crop == "aspect":
        new_width, new_height = _largest(size, options.aspect)
        left, top = (width - new_width) // 2, (height - new_height) // 2
        return left, top, left + new_width, top + new_height
    return 0, 0, width, height


def target_size(size: tuple[int, int], options: Options) -> tuple[int, int]:
    width, height = size
    if options.resize == "exact":
        result = (options.width, options.height)
    elif options.resize == "percent":
        factor = options.percent / 100
        result = (max(1, round(width * factor)), max(1, round(height * factor)))
    elif options.resize == "fit":
        factors = []
        if options.width:
            factors.append(options.width / width)
        if options.height:
            factors.append(options.height / height)
        factor = min(factors)
        if factor > 1 and not options.upscale:
            factor = 1
        result = (max(1, round(width * factor)), max(1, round(height * factor)))
    else:
        return size
    if max(result) > MAX_SIDE or result[0] * result[1] > MAX_PIXELS:
        raise ImageError(f"O resultado ({result[0]} x {result[1]}) é grande demais.")
    return result


def open_image(path: Path, *, around: int = 0):
    """Abre dentro dos limites, já na orientação do EXIF: (imagem, formato, perfil de cor).

    Com ``around``, uma foto JPEG é lida reduzida, com cada lado de pelo menos esse tamanho.
    """
    from PIL import Image, ImageOps

    name = Path(path).name
    try:
        with Image.open(path, formats=images.FORMATS) as source:
            if source.width * source.height > MAX_PIXELS:
                raise ImageError(f"{name}: imagem grande demais (limite de 100 megapixels).")
            if source.format not in _EXTENSIONS:
                raise ImageError(f"{name}: formato não suportado.")
            if source.format in ("GIF", "PNG", "WEBP") and getattr(source, "n_frames", 1) > 1:
                raise ImageError(f"{name}: imagens animadas não são suportadas.")
            kind = source.format
            if around:
                source.draft("RGB", (around, around))
            icc = source.info.get("icc_profile") if source.mode in ("RGB", "RGBA") else None
            image = ImageOps.exif_transpose(source)
            alpha = image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info
            image = image.convert("RGBA" if alpha else "RGB")
    except ImageError:
        raise
    except Image.DecompressionBombError as error:
        raise ImageError(f"{name}: imagem grande demais.") from error
    except (OSError, SyntaxError, ValueError) as error:
        raise ImageError(f"{name}: não foi possível abrir a imagem. {images.HINT}") from error
    return image, kind, icc


def _font(size: int):
    from PIL import ImageFont

    for name in ("arial.ttf", "segoeui.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def _text_stamp(text: str, color: str, target_width: int):
    from PIL import Image, ImageColor, ImageDraw

    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    reference = probe.textbbox((0, 0), text, font=_font(100))
    size = max(8, min(2000, round(100 * target_width / max(1, reference[2] - reference[0]))))
    font = _font(size)
    stroke = max(1, size // 30)
    box = probe.textbbox((0, 0), text, font=font, stroke_width=stroke)
    area = (max(1, int(box[2] - box[0])), max(1, int(box[3] - box[1])))
    stamp = Image.new("RGBA", area, (0, 0, 0, 0))
    rgb = ImageColor.getrgb(color)
    # Contorno no tom oposto: a marca continua legível em fundo claro ou escuro.
    outline = (0, 0, 0) if sum(rgb) > 380 else (255, 255, 255)
    ImageDraw.Draw(stamp).text(
        (-box[0], -box[1]), text, font=font, fill=rgb, stroke_width=stroke, stroke_fill=outline
    )
    return stamp


def load_logo(path: Path):
    image, _, _ = open_image(path)
    return image.convert("RGBA")


def _watermark(image, options: Options, logo: Any):
    from PIL import Image

    target = max(1, round(image.width * options.size / 100))
    if logo is None:
        stamp = _text_stamp(" ".join(options.text.split()), options.color, target)
    else:
        height = max(1, round(logo.height * target / logo.width))
        stamp = logo.resize((target, height), Image.Resampling.LANCZOS)
    margin = max(0, round(min(image.size) * 0.02))
    limit = (max(1, image.width - 2 * margin), max(1, image.height - 2 * margin))
    if stamp.width > limit[0] or stamp.height > limit[1]:
        stamp = stamp.copy()
        stamp.thumbnail(limit, Image.Resampling.LANCZOS)
    alpha = stamp.getchannel("A").point(lambda a: a * options.opacity // 100)
    stamp.putalpha(alpha)

    layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
    if options.position == "tile":
        step_x = stamp.width + max(20, stamp.width // 2)
        step_y = stamp.height + max(20, stamp.height * 2)
        for number, top in enumerate(range(margin, image.height, step_y)):
            for left in range(margin - (number % 2) * step_x // 2, image.width, step_x):
                layer.paste(stamp, (left, top))
    else:
        free_x, free_y = image.width - stamp.width, image.height - stamp.height
        if "left" in options.position:
            x = margin
        elif "right" in options.position:
            x = free_x - margin
        else:
            x = free_x // 2
        if options.position.startswith("top"):
            y = margin
        elif options.position.startswith("bottom"):
            y = free_y - margin
        else:
            y = free_y // 2
        layer.paste(stamp, (max(0, x), max(0, y)))
    return Image.alpha_composite(image.convert("RGBA"), layer).convert(image.mode)


def _cut_out(image, mask: Mask, color: str):
    """Tira o fundo, sem mexer nas cores do assunto. A transparência que já havia continua."""
    from PIL import Image, ImageChops

    alpha = mask.image(image.size).point(lambda value: value if value >= _FAINT else 0)
    if image.mode == "RGBA":
        alpha = ImageChops.multiply(alpha, image.getchannel("A"))
    if alpha.getextrema()[1] < 128:
        raise ImageError("o assunto está na parte que já era transparente.")
    behind = Image.new("RGB", image.size, "#000000" if color == "transparent" else color)
    if color != "transparent":
        return Image.composite(image.convert("RGB"), behind, alpha)
    # A cor sai junto: só com a transparência, o fundo ainda poderia ser recuperado do arquivo.
    seen = alpha.point(lambda value: 255 if value else 0)
    result = Image.composite(image.convert("RGB"), behind, seen)
    result.putalpha(alpha)
    return result


def process(
    path: Path,
    options: Options,
    logo: Any = None,
    mask: Mask | str | None = None,
    *,
    warn: Callable[[str], None] | None = None,
) -> tuple[str, bytes]:
    """Aplica as operações a uma imagem e devolve (nome sugerido, bytes).

    ``mask`` é a resposta de ``background.masks`` para esta imagem, exigida por
    ``options.needs_mask``. Se for texto, é o motivo da falha, e vira o erro.
    ``warn`` recebe o que saiu diferente do pedido.
    """
    from PIL import Image

    options.validate()
    if options.logo and logo is None:
        logo = load_logo(options.logo)
    path = Path(path)
    if options.needs_mask and isinstance(mask, str):
        raise ImageError(mask)
    if options.needs_mask and mask is None:
        raise ImageError(f"{path.name}: falta separar o assunto do fundo.")
    image, kind, icc = open_image(path)
    if options.format == "keep":
        extension, target = _EXTENSIONS[kind], "JPEG" if kind == "MPO" else kind
    else:
        extension, target = options.format, _TARGETS[options.format]
    if options.background == "transparent" and target not in _TRANSPARENT:
        raise ImageError(
            f"{path.name}: {extension.upper()} não guarda o fundo transparente. "
            "Escolha PNG, WebP ou uma cor de fundo."
        )
    try:
        if options.background != "keep":
            image = _cut_out(image, mask, options.background)
        if options.crop == "subject":
            subject = mask.box(image.size)
            if subject is None:
                raise ImageError("assunto não identificado.")
            box = crop_around(image.size, subject, options.aspect, options.margin)
            fits = (
                box[0] <= subject[0]
                and box[1] <= subject[1]
                and box[2] >= subject[2]
                and box[3] >= subject[3]
            )
            if warn and not fits:
                warn(f"{path.name}: o assunto não cabe inteiro nessa proporção e foi cortado.")
        else:
            box = crop_box(image.size, options)
        if box != (0, 0, *image.size):
            image = image.crop(box)
        size = target_size(image.size, options)
        if size != image.size:
            image = image.resize(size, Image.Resampling.LANCZOS)
        if options.has_watermark:
            image = _watermark(image, options, logo)
    except ImageError as error:
        raise ImageError(f"{path.name}: {error}") from error

    if target in ("JPEG", "BMP") and image.mode == "RGBA":
        background = Image.new("RGB", image.size, (255, 255, 255))
        background.paste(image, (0, 0), image)
        image = background
    # Metadados (EXIF, GPS) não são copiados; só o perfil de cor.
    arguments: dict[str, Any] = {"icc_profile": icc} if icc and target != "BMP" else {}
    if target in ("JPEG", "WEBP"):
        arguments["quality"] = options.quality
    if target in ("JPEG", "PNG"):
        arguments["optimize"] = True
    image.info.clear()
    buffer = io.BytesIO()
    try:
        image.save(buffer, target, **arguments)
    except (OSError, ValueError, KeyError) as error:
        raise ImageError(f"{path.name}: não foi possível gravar em {target}.") from error
    return f"{path.stem[:100]}_editado.{extension}", buffer.getvalue()


def describe(data: bytes) -> tuple[bytes, tuple[int, int]]:
    """Miniatura em PNG e tamanho real de um resultado, para a prévia."""
    from PIL import Image

    with Image.open(io.BytesIO(data), formats=images.FORMATS) as source:
        size = source.size
        image = source.convert("RGBA")
    image.thumbnail((PREVIEW_SIDE, PREVIEW_SIDE))
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue(), size


@dataclass(frozen=True)
class BatchResult:
    path: Path | None  # arquivo gerado dentro de out_dir; None se nada deu certo
    count: int
    errors: list[str]
    warnings: list[str] = field(default_factory=list)  # imagens geradas, mas com ressalva


def _unique(name: str, used: set[str]) -> str:
    stem, suffix = Path(name).stem, Path(name).suffix
    candidate, counter = name, 2
    while candidate.casefold() in used:
        candidate = f"{stem} ({counter}){suffix}"
        counter += 1
    used.add(candidate.casefold())
    return candidate


def _check(cancel: threading.Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise ProcessCancelled("O lote foi cancelado.")


def default_workers() -> int:
    """Imagens tratadas ao mesmo tempo: até 8, com um núcleo livre para o resto do computador."""
    return min(MAX_WORKERS, max(1, (os.cpu_count() or 1) - 1))


class _PixelGate:
    """Teto de memória do lote: limita os pixels abertos ao mesmo tempo, não o número de imagens.

    Uma imagem maior que o teto ainda passa, sozinha.
    """

    def __init__(self, budget: int) -> None:
        self._budget = budget
        self._used = 0
        self._changed = threading.Condition()

    @contextmanager
    def reserve(self, pixels: int) -> Iterator[None]:
        with self._changed:
            self._changed.wait_for(lambda: not self._used or self._used + pixels <= self._budget)
            self._used += pixels
        try:
            yield
        finally:
            with self._changed:
                self._used -= pixels
                self._changed.notify_all()


def _pixels(path: Path, options: Options) -> int:
    """Quanto a imagem ocupa aberta: o maior entre o original e o resultado. Só lê o cabeçalho."""
    from PIL import Image

    try:
        with Image.open(path, formats=images.FORMATS) as source:
            size = source.size
    except Exception:  # ilegível: quem explica o motivo é ``process``
        return 0
    try:
        result = target_size(size, options)
    except (ImageError, ZeroDivisionError):
        result = (0, 0)
    return min(MAX_PIXELS, max(size[0] * size[1], result[0] * result[1]))


def _process_all(
    paths: Sequence[Path],
    options: Options,
    logo: Any,
    masks: Mapping[Path, Mask | str],
    cancel: threading.Event | None,
) -> Iterator[tuple[str, bytes, list[str]] | ImageError]:
    """Trata as imagens em paralelo e entrega os resultados na ordem de ``paths``.

    O Pillow solta a trava do interpretador ao decodificar, redimensionar e gravar: threads
    bastam. Só fica na memória o que cabe em ``_PIXEL_BUDGET`` e uma fila curta de prontos.
    """
    gate = _PixelGate(_PIXEL_BUDGET)

    def work(path: Path) -> tuple[str, bytes, list[str]] | ImageError:
        _check(cancel)
        notes: list[str] = []
        with gate.reserve(_pixels(path, options)):
            _check(cancel)
            try:
                name, data = process(path, options, logo, masks.get(Path(path)), warn=notes.append)
            except ImageError as error:
                return error
        return name, data, notes

    workers = min(default_workers(), len(paths))
    pool = ThreadPoolExecutor(workers, thread_name_prefix="lote-imagens")
    waiting: deque[Future] = deque()
    remaining = iter(paths)
    try:
        while True:
            # Fila curta: um resultado pronto espera a vez de ser gravado, não o lote inteiro.
            while len(waiting) < 2 * workers and (path := next(remaining, None)) is not None:
                waiting.append(pool.submit(work, path))
            if not waiting:
                return
            _check(cancel)
            yield waiting.popleft().result()
    finally:
        pool.shutdown(wait=True, cancel_futures=True)


def default_models_dir(env: Mapping[str, str] | None = None) -> Path:
    """Pasta dos modelos fora do app; a exportação procura esta função aqui."""
    from . import background

    return background.default_models_dir(env)


def run_batch(
    paths: Sequence[Path],
    options: Options,
    out_dir: Path,
    progress: Callable[[int, int], None] | None = None,
    *,
    masks: Mapping[Path, Mask | str] | None = None,
    cancel: threading.Event | None = None,
) -> BatchResult:
    """Uma imagem gera um arquivo; várias geram um ZIP. Falhas não interrompem o lote.

    ``masks`` é o resultado de ``background.masks``, exigido por ``options.needs_mask``.
    ``cancel`` para entre duas imagens, com ``ProcessCancelled``, e nada fica em ``out_dir``.
    Várias imagens são tratadas ao mesmo tempo (``default_workers``); o resultado, os erros e os
    avisos saem na ordem da entrada, iguais aos de uma imagem por vez.
    """
    options.validate()
    if not paths:
        raise ImageError("Adicione pelo menos uma imagem.")
    if len(paths) > MAX_FILES:
        raise ImageError(f"Limite de {MAX_FILES} imagens por lote.")
    logo = load_logo(options.logo) if options.logo else None
    masks = masks or {}
    warnings: list[str] = []
    out_dir = Path(out_dir)
    if len(paths) == 1:
        mask = masks.get(Path(paths[0]))
        _check(cancel)
        name, data = process(paths[0], options, logo, mask, warn=warnings.append)
        _check(cancel)
        (out_dir / name).write_bytes(data)
        return BatchResult(out_dir / name, 1, [], warnings)
    target = out_dir / "imagens-editadas.zip"
    errors: list[str] = []
    used: set[str] = set()
    try:
        # As imagens já são comprimidas: o ZIP só as agrupa.
        with zipfile.ZipFile(target, "w", zipfile.ZIP_STORED) as archive:
            # Fechado na saída: um disco cheio aqui não deixa imagens sendo tratadas à toa.
            with closing(_process_all(paths, options, logo, masks, cancel)) as outcomes:
                for index, outcome in enumerate(outcomes, 1):
                    if isinstance(outcome, ImageError):
                        errors.append(str(outcome))
                    else:
                        name, data, notes = outcome
                        archive.writestr(_unique(name, used), data)
                        warnings += notes
                    if progress:
                        progress(index, len(paths))
            _check(cancel)
    except BaseException:  # cancelado, disco cheio: um ZIP pela metade pareceria pronto
        target.unlink(missing_ok=True)
        raise
    if not used:
        target.unlink()
        return BatchResult(None, 0, errors)
    return BatchResult(target, len(used), errors, warnings)
