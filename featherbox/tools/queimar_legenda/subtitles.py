r"""Leitura de legendas e geração do ASS que o libass desenha (só biblioteca padrão).

A legenda pode ser hostil. O arquivo recebido nunca vai para o ffmpeg: o ASS é escrito do zero, só
com as linhas que esta ferramenta conhece. Fontes embutidas, figuras e seções desconhecidas ficam
de fora. No SRT e no VTT, "{", "}" e "\" do texto são protegidos, para não virarem marcação.
"""

from __future__ import annotations

import codecs
import html
import math
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

SUFFIXES = (".srt", ".vtt")
MAX_BYTES = 5_000_000
MAX_CUES = 20_000
MAX_FONT_NAME = 64
POSITIONS = ("base", "topo")

_BOMS = (
    (codecs.BOM_UTF8, "utf-8-sig", "UTF-8"),
    (codecs.BOM_UTF16_LE, "utf-16", "UTF-16"),
    (codecs.BOM_UTF16_BE, "utf-16", "UTF-16"),
)
_CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_CLOCK = r"(?:(\d{1,4}):)?(\d{1,2}):(\d{1,2})[,.](\d{1,3})"
_TIMING = re.compile(rf"[ \t]*{_CLOCK}[ \t]*-->[ \t]*{_CLOCK}(?:[ \t]+(.*))?", re.ASCII)
_JOINER = "\u2060"  # sem largura: depois da barra, impede que ela e a letra seguinte virem comando

_ITALIC_AND_CO = r"</?[ibus]>"
_FONT_TAG = r"<font\b[^<>]*>|</font>"
_SRT_PARTS = re.compile(rf"(\{{\\[^{{}}\n]*\}}|{_ITALIC_AND_CO}|{_FONT_TAG})", re.IGNORECASE)
_VTT_PARTS = re.compile(r"(</?[A-Za-z][^<>]*>|</?[\d:.]+>)")
_SIMPLE_OVERRIDE = r"\\(?:an[1-9]|[ibus][01])(?!\d)"
_OVERRIDE = re.compile(  # marcação do ASS; outro texto entre "{\" e "}" é só texto
    r"\{(?:\\(?:(?:pos|move|org|i?clip|fade?|t)\([^(){}]*\)|fn[^\\{}]*|r"
    r"|[1-4]?(?:c|a|alpha)(?:&H?[0-9A-Fa-f]*&?)?"
    r"|(?:fs(?:c[xy]|p)?|fr[xyz]?|fa[xy]|fe|[xy]?(?:bord|shad)|be|blur|[kK][fo]?|[pq]|an?|[ibus])"
    r"-?[\d.]*))+\}"
)
_COLORS = {
    "white": "ffffff",
    "black": "000000",
    "red": "ff0000",
    "green": "008000",
    "lime": "00ff00",
    "blue": "0000ff",
    "yellow": "ffff00",
    "cyan": "00ffff",
    "magenta": "ff00ff",
    "orange": "ffa500",
    "gray": "808080",
    "grey": "808080",
}

_STYLE_FIELDS = (
    "Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
    "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
    "Alignment, MarginL, MarginR, MarginV, Encoding"
)
_EVENT_FIELDS = "Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"


class SubtitleError(Exception):
    """Legenda ou estilo recusado. A mensagem pode ser mostrada ao usuário."""


@dataclass(frozen=True)
class Subtitle:
    text: str  # como está no arquivo, já decodificado e com "\n" no fim das linhas
    kind: str  # "srt" ou "vtt"
    encoding: str  # "UTF-8", "UTF-16" ou "Windows-1252"
    cues: tuple[tuple[float, float], ...]  # início e fim, em segundos, por ordem de início
    notes: tuple[str, ...]


# -- leitura ------------------------------------------------------------------
def read(path: Path) -> Subtitle:
    """Lê e confere a legenda; ``SubtitleError`` diz o que há de errado."""
    path = Path(path)
    if path.suffix.lower() not in SUFFIXES:
        raise SubtitleError("Escolha uma legenda .srt ou .vtt.")
    try:
        with path.open("rb") as file:
            data = file.read(MAX_BYTES + 1)
    except FileNotFoundError:
        raise SubtitleError("A legenda não foi encontrada.") from None
    except OSError:
        raise SubtitleError("Não foi possível ler a legenda.") from None
    if len(data) > MAX_BYTES:
        raise SubtitleError("A legenda tem mais de 5 MB, e esse é o limite.")
    text, encoding = _decode(data)
    kind = _kind(text, path.suffix.lower())
    found, notes = _parse_cues(text, kind)
    cues = [time for time, _ in found]
    if kind == "srt" and any(
        _OVERRIDE.fullmatch(part) and re.sub(_SIMPLE_OVERRIDE, "", part) != "{}"
        for _, body in found
        for part in _SRT_PARTS.split(body)[1::2]
    ):
        notes = (*notes, "Posições e efeitos escritos dentro da legenda foram ignorados.")
    if not cues:
        raise SubtitleError("Não há nenhuma fala com início e fim válidos nesta legenda.")
    return Subtitle(text, kind, encoding, tuple(sorted(cues)), tuple(notes))


def _decode(data: bytes) -> tuple[str, str]:
    options = [(codec, name) for bom, codec, name in _BOMS if data.startswith(bom)]
    for codec, name in options or (("utf-8", "UTF-8"), ("cp1252", "Windows-1252")):
        try:
            text = data.decode(codec)
        except UnicodeDecodeError:
            continue
        if "\0" in text:
            break
        return text.replace("\r\n", "\n").replace("\r", "\n"), name
    raise SubtitleError(
        "Não foi possível ler o texto da legenda. Salve-a em UTF-8 e tente de novo."
    )


def _kind(text: str, suffix: str) -> str:
    """O conteúdo decide; a extensão só vale quando ele não diz nada."""
    if re.match(r"\s*WEBVTT(?:\s|$)", text):
        return "vtt"
    if any(_TIMING.match(line) for line in text.split("\n")):
        return "srt"
    return suffix[1:]


def _seconds(hours: str | None, minutes: str, seconds: str, fraction: str) -> float:
    whole = int(hours or 0) * 3600 + int(minutes) * 60 + int(seconds)
    return whole + int(fraction.ljust(3, "0")) / 1000


def _too_many() -> SubtitleError:
    return SubtitleError("A legenda tem mais de 20.000 falas, e esse é o limite.")


def _parse_cues(
    text: str, kind: str
) -> tuple[list[tuple[tuple[float, float], str]], tuple[str, ...]]:
    """Tempo e texto de cada fala de um SRT ou VTT, com os avisos."""
    lines = text.split("\n")
    marks = [(n, match) for n, line in enumerate(lines) if (match := _TIMING.match(line))]
    if len(marks) > MAX_CUES:
        raise _too_many()
    found, wrong, placed = [], 0, False
    ends = [*(number for number, _ in marks[1:]), len(lines) + 1]
    for (number, match), following in zip(marks, ends, strict=False):
        body = lines[number + 1 : max(number + 1, following - 1)]
        between = lines[following - 1 : following] if following > number + 1 else []
        if kind == "vtt":
            body += between
            blank = next((n for n, line in enumerate(body) if not line.strip()), len(body))
            body = body[:blank]  # o que vem depois é nome de fala, comentário ou estilo
        elif not (between and between[0].strip().isdecimal()):
            body += between  # não era o número da fala seguinte
        parts = match.groups()
        time = _seconds(*parts[:4]), _seconds(*parts[4:8])
        placed = placed or bool((parts[8] or "").strip())
        if time[1] <= time[0]:
            wrong += 1
            continue
        content = "\n".join(body).strip()
        if content:
            found.append((time, content))
    notes = []
    if wrong:
        notes.append(f"Falas que terminam antes de começar foram ignoradas: {wrong}.")
    if placed or kind == "vtt" and re.search(r"<[cv][ .]|^(?:STYLE|REGION)\b", text, re.M):
        notes.append("Posição, cores e nomes de quem fala, próprios da legenda, foram ignorados.")
    return found, tuple(notes)


# -- texto protegido ----------------------------------------------------------
def _protect(text: str) -> str:
    text = _CONTROLS.sub("", text).replace("\\", "\\" + _JOINER)
    return text.replace("{", "\\{").replace("}", "\\}").replace("\n", "\\N").replace("\t", " ")


def _srt_markup(text: str) -> str:
    result = []
    for n, part in enumerate(_SRT_PARTS.split(text)):
        if n % 2 == 0:
            result.append(_protect(part))
        elif part[0] == "{":
            if not _OVERRIDE.fullmatch(part):
                result.append(_protect(part))
            elif kept := re.findall(_SIMPLE_OVERRIDE, part):
                result.append(f"{{{''.join(kept)}}}")  # os outros dependem da tela do autor
        else:
            result.append(_tag(part))
    return "".join(result)


def _vtt_markup(text: str) -> str:
    result = []
    for n, part in enumerate(_VTT_PARTS.split(text)):
        if n % 2 == 0:
            # Uma quebra escrita como &#10; não pode criar outra linha no ASS sem ser protegida.
            result.append(_protect(html.unescape(part).replace("\r", "\n")))
        elif match := re.match(r"<(/?)([ibu])(?=[\s.>])", part):
            result.append(_tag(f"<{match[1]}{match[2]}>"))
    return "".join(result)


def _tag(tag: str) -> str:
    tag = tag.lower()
    if tag.startswith("</font"):
        return "{\\c}"
    if tag.startswith("<font"):
        match = re.search(r"\bcolor\s*=\s*[\"']?(#?\w+)", tag)
        color = _COLORS.get(match[1], match[1].lstrip("#")) if match else ""
        if not re.fullmatch(r"[0-9a-f]{6}", color):
            return ""
        color = color.upper()
        return f"{{\\c&H{color[4:]}{color[2:4]}{color[:2]}&}}"
    return f"{{\\{tag.strip('</>')}{0 if tag[1] == '/' else 1}}}"


# -- ASS gerado ---------------------------------------------------------------
def check_style(font: str, size: float, position: str) -> None:
    """``SubtitleError`` se o estilo não puder ser escrito com segurança no ASS."""
    if not font.strip() or len(font) > MAX_FONT_NAME:
        raise SubtitleError(f"O nome da fonte precisa ter de 1 a {MAX_FONT_NAME} letras.")
    if not font.isprintable() or any(letter in font for letter in ",{}\\"):
        raise SubtitleError("O nome da fonte não pode ter vírgula, chave, barra nem quebra.")
    if not math.isfinite(size) or not 2 <= size <= 15:
        raise SubtitleError("O tamanho da letra precisa ficar entre 2 e 15.")
    if position not in POSITIONS:
        raise SubtitleError("A posição precisa ser base ou topo.")


def write_ass(
    subtitle: Subtitle,
    width: int,
    height: int,
    *,
    font: str,
    size: float,
    position: str = "base",
) -> str:
    """O ASS a desenhar num vídeo que aparece com ``width`` por ``height`` pontos.

    ``size`` é a porcentagem do lado menor da imagem: num vídeo deitado, a altura; em pé, a
    largura, para a frase caber.
    """
    check_style(font, size, position)
    lines = _converted(subtitle, width, height, font, size, position)
    return "\n".join(lines) + "\n"


def _converted(
    subtitle: Subtitle, width: int, height: int, font: str, size: float, position: str
) -> Iterator[str]:
    side = min(width, height)
    points, outline = side * size / 100, max(1.0, side * size / 1600)
    across, down = round(width * 0.05), round(side * 0.05)
    yield from ("[Script Info]", "ScriptType: v4.00+", f"PlayResX: {width}", f"PlayResY: {height}")
    yield from ("WrapStyle: 0", "ScaledBorderAndShadow: yes", "", "[V4+ Styles]")
    yield f"Format: {_STYLE_FIELDS}"
    # -1 no fim: o sentido da escrita (árabe, hebraico) sai do texto.
    yield (
        f"Style: Default,{font.strip()},{points:.2f},&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,"
        f"0,0,0,0,100,100,0,0,1,{outline:.2f},0,{2 if position == 'base' else 8},"
        f"{across},{across},{down},-1"
    )
    yield from ("", "[Events]", f"Format: {_EVENT_FIELDS}")
    markup = _vtt_markup if subtitle.kind == "vtt" else _srt_markup
    for (start, end), text in _parse_cues(subtitle.text, subtitle.kind)[0]:
        yield f"Dialogue: 0,{_clock(start)},{_clock(end)},Default,,0,0,0,,{markup(text)}"


def _clock(seconds: float) -> str:
    rest, hundredths = divmod(round(seconds * 100), 100)
    minutes, rest = divmod(rest, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{rest:02}.{hundredths:02}"
