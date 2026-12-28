"""Queima da legenda na imagem, com o ffmpeg e o libass (sem Qt).

Nada do usuário entra no texto do filtro: o ASS e a fonte ficam com nomes fixos numa pasta de
trabalho, e o ffmpeg roda dentro dela. As funções bloqueiam: chame fora da thread da interface.
"""

from __future__ import annotations

import contextlib
import itertools
import math
import re
import shutil
import tempfile
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from featherbox_kit import h264, media
from featherbox_kit.files import same_file

from . import subtitles
from .subtitles import Subtitle, SubtitleError

DEFAULT_FONT = "Noto Sans"
PREVIEW_SIDE = 1280
_FONT_FILE = Path(__file__).with_name("fontes") / "NotoSans-Regular.ttf"
_BURN = "subtitles=filename=legenda.ass:fontsdir=fontes"
_EVEN = "scale=trunc(iw/2)*2:trunc(ih/2)*2"  # o yuv420p não aceita lado ímpar
QUALITIES = {"alta": "18", "media": "21", "baixa": "25"}  # crf do x264
OUTPUTS = {".mp4": ("-movflags", "+faststart", "-f", "mp4"), ".mkv": ("-f", "matroska")}
_MP4_SOUND = ("aac", "mp3", "ac3", "eac3")
_COPIED = {  # som que cada formato guarda sem converter
    ".mp4": _MP4_SOUND,
    ".mkv": (
        *(*_MP4_SOUND, "opus", "vorbis", "flac", "alac", "mp2", "dts", "truehd"),
        *("pcm_s16le", "pcm_s24le", "pcm_s32le", "pcm_f32le"),
    ),
}
_MAX_FONT_NOTES = 5
_MAX_FONTS = 5  # fontes de um ASS medidas para o aviso de palavra larga
_REPEATED = 10  # vezes que cada letra é escrita para ser medida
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


def _measure(
    tools: media.Tools,
    work: Path,
    letters: frozenset[str],
    font: str,
    cancel: threading.Event | None,
) -> dict[str, float]:
    """Largura de cada letra em relação ao tamanho da fonte, medida no desenho do próprio libass."""
    ordered = sorted(letters)
    (work / "legenda.ass").write_text(
        subtitles.write_ruler(ordered, font, _REPEATED), encoding="utf-8", newline="\n"
    )
    side, points = subtitles.RULER
    media.run(
        tools,
        [
            *("-f", "lavfi", "-i", f"color=c=black:s={side}x100:r=10:d={len(ordered) / 10:.1f}"),
            *("-vf", f"{_BURN},bbox,metadata=mode=print:file=larguras.txt", "-f", "null", "-"),
        ],
        cancel=cancel,
        cwd=work,
    )
    widths: dict[str, float] = {}
    for line in (work / "larguras.txt").read_text("utf-8").splitlines():
        if line.startswith("frame:"):
            number = int(line[6:].split()[0])
        elif line.startswith("lavfi.bbox.w=") and number < len(ordered):
            widths[ordered[number]] = int(line.partition("=")[2]) / _REPEATED / points
    return widths


def _count_wide(
    tools: media.Tools,
    work: Path,
    text: str,
    size: tuple[int, int],
    cancel: threading.Event | None,
) -> int:
    """Quantas falas do ASS têm palavra que, sozinha, não cabe na largura da imagem."""
    lines = subtitles.long_words(text, *size)
    letters: dict[str, set[str]] = {}
    for font, word, _ in itertools.chain.from_iterable(lines):
        if font in letters or len(letters) < _MAX_FONTS:
            letters.setdefault(font, set()).update(word)
    widths: dict[str, dict[str, float]] = {}
    for font, used in letters.items():
        with contextlib.suppress(SubtitleError):  # nome de fonte que não dá para medir
            widths[font] = _measure(tools, work, frozenset(used), font, cancel)
    return sum(
        any(
            font in widths and subtitles.too_wide(word, widths[font], room)
            for font, word, room in words
        )
        for words in lines
    )


@contextlib.contextmanager
def _workspace(
    tools: media.Tools,
    folder: Path,
    info: media.Info,
    subtitle: Subtitle,
    style: Style,
    cancel: threading.Event | None,
) -> Iterator[tuple[Path, list[str]]]:
    """Pasta com o ASS e a fonte, apagada ao sair: duas prévias seguidas não se misturam.

    Entrega também o aviso das falas mudadas para uma palavra larga caber na imagem.
    """
    size = info.video.width // 2 * 2 or 2, info.video.height // 2 * 2 or 2
    options = {
        "font": style.font,
        "size": style.size,
        "position": style.position,
        "keep_original": style.keep_original,
    }
    text = subtitles.write_ass(subtitle, *size, **options)
    letters = subtitles.wide_letters(subtitle, *size, style.size)
    notes: list[str] = []
    try:
        with tempfile.TemporaryDirectory(
            prefix="legenda-", dir=folder, ignore_cleanup_errors=True
        ) as name:
            work = Path(name)
            (work / "fontes").mkdir()
            shutil.copyfile(_FONT_FILE, work / "fontes" / _FONT_FILE.name)
            if letters:
                widths = _measure(tools, work, letters, style.font, cancel)
                fitted = subtitles.write_ass(subtitle, *size, **options, widths=widths)
                pairs = zip(text.split("\n"), fitted.split("\n"), strict=True)
                if changed := sum(before != after for before, after in pairs):
                    notes.append(
                        "Falas com palavra mais larga que a imagem, em que a letra foi diminuída "
                        f"ou a palavra foi quebrada para caber: {changed}."
                    )
                text = fitted
            if subtitle.kind == "ass" and (wide := _count_wide(tools, work, text, size, cancel)):
                notes.append(
                    "Falas com palavra que parece mais larga que a imagem e pode sair cortada: "
                    f"{wide}. Em ASS e SSA o texto não é ajustado; confira na prévia."
                )
            (work / "legenda.ass").write_text(text, encoding="utf-8", newline="\n")
            yield work, notes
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
        with _workspace(tools, folder, info, subtitle, style, cancel) as (work, fitted):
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
    notes = [*subtitle.notes, *fitted, *_font_notes(log)]
    if not any(start <= seconds + 0.001 < end for start, end in subtitle.cues):
        notes.append("Não há fala neste instante.")
    return data, tuple(notes)


# -- queima -------------------------------------------------------------------
@dataclass
class Status:
    stage: str = ""
    fraction: float = 0.0


@dataclass(frozen=True)
class Result:
    path: Path
    duration: float
    notes: tuple[str, ...]


def burn(
    video: Path,
    subtitle: Subtitle,
    style: Style,
    partial: Path,
    folder: Path,
    *,
    quality: str = "alta",
    tools: media.Tools | None = None,
    status: Status | None = None,
    cancel: threading.Event | None = None,
    gpu: bool = False,
) -> Result:
    """Grava em ``partial``, .mp4 ou .mkv, o vídeo com a legenda desenhada na imagem.

    ``partial`` deve vir de ``files.saving_to``: em erro ele pode ter conteúdo que não presta.
    ``folder`` é uma pasta temporária de quem chama. ``tools`` vem de ``check_support``. Com
    ``gpu``, o vídeo é codificado na placa de vídeo, se ela passar no teste; se não passar ou
    falhar, é feito no processador, como sem a opção, e as notas avisam.
    """
    partial, status = Path(partial), status or Status()
    suffix = partial.suffix.lower()
    if suffix not in OUTPUTS:
        raise BurnError("O resultado precisa ser .mp4 ou .mkv.")
    if quality not in QUALITIES:
        raise BurnError("A qualidade precisa ser alta, media ou baixa.")
    if same_file(partial, video):
        raise BurnError("O arquivo original nunca é alterado. Escolha outro destino.")

    def progress(fraction: float) -> None:
        status.fraction = fraction

    status.stage, status.fraction = "Preparando", 0.0
    with _readable_errors():
        tools = tools or check_support()
        info = _video(tools, video, cancel)
        media.check_space(partial.parent, info.size * 2)  # recodificado, pode ficar maior
        sound, notes = _sound(info, suffix)
        encoder, unavailable = h264.choose(tools.ffmpeg, gpu, cancel)
        with _workspace(tools, folder, info, subtitle, style, cancel) as (work, fitted):

            def encode(chosen: str) -> tuple[str, media.Info]:
                """Grava o vídeo inteiro e confere; ``chosen`` é o codificador da placa."""
                video = ["-c:v", "libx264", "-preset", "medium", "-crf", QUALITIES[quality]]
                status.stage, status.fraction = "Gravando a legenda", 0.0
                if chosen:
                    video = h264.hardware_arguments(chosen, int(QUALITIES[quality]))
                    status.stage = "Gravando a legenda na placa de vídeo"
                elif encoder:
                    status.stage = "Refazendo no processador"
                log = media.run(
                    tools,
                    [
                        *media.input_arguments(info.path),
                        *("-map", "0:V:0", *sound, "-vf", f"{_EVEN},{_BURN}"),
                        *video,
                        *("-pix_fmt", "yuv420p", *OUTPUTS[suffix], str(partial.resolve())),
                    ],
                    total=info.duration,
                    on_progress=progress,
                    cancel=cancel,
                    cwd=work,
                    verbose=True,
                )
                made = media.probe(tools, partial, cancel)
                if made.video is None:
                    raise BurnError("O ffmpeg não gravou a imagem; nada foi salvo.")
                return log, made

            # Uma falha da placa, ou um resultado dela sem imagem, refaz tudo no libx264.
            (log, result), fallen = h264.with_fallback(
                encode,
                encoder,
                errors=(media.MediaError, BurnError),
                cancelled=(media.MediaCancelled, Cancelled),
            )
        notes += [*unavailable, *fallen]
    if result.duration < info.duration - 1:
        notes.append("O resultado ficou mais curto que o original, que pode estar danificado.")
    late = sum(start >= info.duration for start, _ in subtitle.cues)
    if late:
        notes.append(f"Falas que começam depois do fim do vídeo não aparecem: {late}.")
    return Result(partial, result.duration, (*subtitle.notes, *fitted, *_font_notes(log), *notes))


def _sound(info: media.Info, suffix: str) -> tuple[list[str], list[str]]:
    """Faixas de som, copiadas sem perda quando o formato aceita, e os avisos da conversão."""
    options: list[str] = []
    notes: list[str] = []
    kept = converted = 0
    for stream in info.audios:
        if stream.codec in ("", "unknown", "none"):
            continue  # o ffmpeg não sabe ler esta faixa, como o som espacial de alguns celulares
        options += ["-map", f"0:{stream.index}"]
        if stream.codec in _COPIED[suffix]:
            options += [f"-c:a:{kept}", "copy"]
        else:
            options += [f"-c:a:{kept}", "aac", f"-b:a:{kept}", "192k"]
            converted += 1
        kept += 1
    if converted:
        notes.append(f"O som foi convertido para AAC, porque o {suffix} não aceita o original.")
    if kept < len(info.audios):
        notes.append("Uma faixa de som em formato desconhecido ficou de fora.")
    if any(stream.kind == "subtitle" for stream in info.streams):
        notes.append("As legendas que já vinham no vídeo, em faixa separada, ficaram de fora.")
    if info.video and info.video.hdr:
        notes.append("O vídeo é HDR: as cores mudam no resultado.")
    return options, notes
