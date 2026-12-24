"""Queima da legenda na imagem, com o ffmpeg e o libass (sem Qt).

Nada do usuário entra no texto do filtro: o ASS e a fonte ficam com nomes fixos numa pasta de
trabalho, e o ffmpeg roda dentro dela. As funções bloqueiam: chame fora da thread da interface.
"""

from __future__ import annotations

import contextlib
import math
import re
import shutil
import tempfile
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from featherbox_kit import media

from . import subtitles
from .subtitles import Subtitle

DEFAULT_FONT = "Noto Sans"
PREVIEW_SIDE = 1280
_FONT_FILE = Path(__file__).with_name("fontes") / "NotoSans-Regular.ttf"
_BURN = "subtitles=filename=legenda.ass:fontsdir=fontes"
_EVEN = "scale=trunc(iw/2)*2:trunc(ih/2)*2"  # o yuv420p não aceita lado ímpar
_MAX_FONT_NOTES = 5
_FONT_LINE = re.compile(r"\] fontselect: \((.*), (\d+), (\d+)\) -> ([^,]+),")
_GLYPH_LINE = re.compile(r"\] Glyph 0x([0-9A-Fa-f]+) not found, selecting one more font")
_NO_GLYPH_LINE = re.compile(r"\] failed to find any fallback with glyph 0x([0-9A-Fa-f]+)")


class BurnError(Exception):
    """Falha ao preparar ou gravar a legenda. A mensagem pode ser mostrada ao usuário."""


class Cancelled(BurnError):
    """Encerrado a pedido do usuário."""


@dataclass(frozen=True)
class Style:
    font: str = DEFAULT_FONT
    size: float = 5.5  # % do lado menor da imagem, de 2 a 15
    position: str = "base"  # ou "topo"
    keep_original: bool = True  # só vale para ASS: mantém os estilos da própria legenda


@contextlib.contextmanager
def _readable_errors() -> Iterator[None]:
    try:
        yield
    except media.MediaCancelled as error:
        raise Cancelled(str(error)) from None
    except (media.MediaError, subtitles.SubtitleError) as error:
        raise BurnError(str(error)) from error


def read_subtitle(path: Path) -> Subtitle:
    """Como ``subtitles.read``, com ``BurnError`` nas falhas."""
    with _readable_errors():
        return subtitles.read(path)


def check_support(tools: media.Tools | None = None) -> media.Tools:
    """Os programas a usar; ``BurnError`` se faltar o ffmpeg ou, nele, o libass."""
    with _readable_errors():
        tools = tools or media.find_tools()
        if not media.has_filter(tools, "subtitles"):
            raise BurnError(
                "O ffmpeg instalado não tem o libass, que desenha as legendas. Instale uma versão "
                f"que o traga, com: {media.INSTALL_FFMPEG}"
            )
    return tools


# -- preparo ------------------------------------------------------------------
def _video(tools: media.Tools, path: Path, cancel: threading.Event | None) -> media.Info:
    info = media.probe(tools, path, cancel)
    if info.video is None or not info.video.width or not info.video.height:
        raise BurnError("O arquivo não tem imagem de vídeo.")
    return info


@contextlib.contextmanager
def _workspace(folder: Path, info: media.Info, subtitle: Subtitle, style: Style) -> Iterator[Path]:
    """Pasta com o ASS e a fonte, apagada ao sair: duas prévias seguidas não se misturam."""
    text = subtitles.write_ass(
        subtitle,
        info.video.width // 2 * 2 or 2,
        info.video.height // 2 * 2 or 2,
        font=style.font,
        size=style.size,
        position=style.position,
        keep_original=style.keep_original,
    )
    try:
        with tempfile.TemporaryDirectory(
            prefix="legenda-", dir=folder, ignore_cleanup_errors=True
        ) as name:
            work = Path(name)
            (work / "legenda.ass").write_text(text, encoding="utf-8", newline="\n")
            (work / "fontes").mkdir()
            shutil.copyfile(_FONT_FILE, work / "fontes" / _FONT_FILE.name)
            yield work
    except OSError as error:
        raise BurnError("Não foi possível gravar na pasta de trabalho.") from error


# -- avisos -------------------------------------------------------------------
def _font_notes(log: str) -> tuple[str, ...]:
    """O que o libass trocou sem avisar: fonte que não existe e letra que ela não tem."""
    asked: set[tuple[str, ...]] = set()
    swapped: dict[str, str] = {}
    borrowed: dict[str, None] = {}
    missing: dict[str, None] = {}
    after_glyph = False
    for line in log.split("\n"):
        if _GLYPH_LINE.search(line):
            after_glyph = True
        elif match := _NO_GLYPH_LINE.search(line):
            missing[_letter(match[1])] = None
        elif match := _FONT_LINE.search(line):
            family, used = match[1][:64], match[4].strip()
            if after_glyph:
                borrowed[used] = None
            elif match.groups()[:3] not in asked and not _plain(used).startswith(_plain(family)):
                swapped.setdefault(family, used)
            asked.add(match.groups()[:3])
            after_glyph = False
    notes = [
        f"A fonte “{family}” não foi encontrada; no lugar dela, foi usada “{used}”."
        for family, used in list(swapped.items())[:_MAX_FONT_NOTES]
    ]
    if borrowed:
        names = ", ".join(list(borrowed)[:_MAX_FONT_NOTES])
        notes.append(f"A fonte não tem todas as letras da legenda; algumas saíram em: {names}.")
    if missing:
        letters = " ".join(list(missing)[:_MAX_FONT_NOTES])
        notes.append(f"Nenhuma fonte deste computador tem estas letras: {letters}")
    return tuple(notes)


def _plain(name: str) -> str:
    return re.sub(r"[\W_]", "", name).lower()


def _letter(code: str) -> str:
    number = int(code, 16)
    letter = chr(number) if number < 0x110000 else ""
    return letter if letter.isprintable() and letter.strip() else f"U+{number:04X}"


# -- prévia -------------------------------------------------------------------
def preview(
    video: Path,
    subtitle: Subtitle,
    style: Style,
    seconds: float,
    folder: Path,
    *,
    tools: media.Tools | None = None,
    cancel: threading.Event | None = None,
    max_side: int = PREVIEW_SIDE,
) -> tuple[bytes, tuple[str, ...]]:
    """Imagem, em PNG, do instante ``seconds`` com a legenda, e os avisos.

    ``folder`` é uma pasta temporária de quem chama. ``tools`` vem de ``check_support``.
    """
    if not math.isfinite(seconds) or seconds < 0:
        raise BurnError("O instante escolhido não é válido.")
    with _readable_errors():
        tools = tools or check_support()
        info = _video(tools, video, cancel)
        side = max(16, int(max_side))
        shrink = f"scale=w='min(iw,{side})':h='min(ih,{side})':force_original_aspect_ratio=decrease"
        # O salto zera o relógio; ele volta ao instante certo, e 1 ms a mais evita que o
        # arredondamento caia antes da fala que começa exatamente ali.
        clock = f"setpts=PTS+{seconds + 0.001:.6f}/TB"
        with _workspace(folder, info, subtitle, style) as work:
            log = media.run(
                tools,
                [
                    *media.input_arguments(info.path, "-ss", f"{seconds:.6f}"),
                    *("-map", "0:V:0", "-frames:v", "1"),
                    *("-vf", f"{_EVEN},{clock},{_BURN},{shrink}"),
                    *("-c:v", "png", "-f", "image2", "-update", "1", "previa.png"),
                ],
                cancel=cancel,
                cwd=work,
                verbose=True,
            )
            image = work / "previa.png"
            data = image.read_bytes() if image.is_file() else b""
    if not data:
        raise BurnError("Não há imagem nesse instante do vídeo.")
    notes = [*subtitle.notes, *_font_notes(log)]
    if not any(start <= seconds + 0.001 < end for start, end in subtitle.cues):
        notes.append("Não há fala neste instante.")
    return data, tuple(notes)
