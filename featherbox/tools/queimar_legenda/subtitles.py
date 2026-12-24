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
import unicodedata
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

SUFFIXES = (".srt", ".vtt", ".ass", ".ssa")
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
_ASS_CLOCK = re.compile(r"(\d{1,4}):(\d{1,2}):(\d{1,2})[.:,](\d{1,3})", re.ASCII)
_JOINER = "\u2060"  # sem largura: depois da barra, impede que ela e a letra seguinte virem comando

_TOKEN = re.compile(rf"\\N|\\[{{}}]|\\{_JOINER}|\{{[^}}]*\}}|.", re.DOTALL)  # do texto já protegido
_ASS_PART = re.compile(r"\{[^}]*\}|\\[Nn]|.", re.DOTALL)  # do texto de um ASS recebido
RULER = (640, 40)  # largura da imagem e tamanho da letra em que as larguras são medidas
_SMALLEST = 0.7  # quanto a letra de uma fala pode encolher para a palavra caber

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

_SCRIPT_KEYS = {
    key.lower(): key
    for key in (
        "ScriptType",
        "PlayResX",
        "PlayResY",
        "LayoutResX",
        "LayoutResY",
        "WrapStyle",
        "ScaledBorderAndShadow",
        "Collisions",
        "Kerning",
        "YCbCr Matrix",
    )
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
    kind: str  # "srt", "vtt" ou "ass" (também para .ssa)
    encoding: str  # "UTF-8", "UTF-16" ou "Windows-1252"
    cues: tuple[tuple[float, float], ...]  # início e fim, em segundos, por ordem de início
    notes: tuple[str, ...]


# -- leitura ------------------------------------------------------------------
def read(path: Path) -> Subtitle:
    """Lê e confere a legenda; ``SubtitleError`` diz o que há de errado."""
    path = Path(path)
    if path.suffix.lower() not in SUFFIXES:
        raise SubtitleError("Escolha uma legenda .srt, .vtt, .ass ou .ssa.")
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
    if kind == "ass":
        script = _parse_ass(text)
        cues, notes = [event.time for event in script.events], script.notes
    else:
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
    if re.match(r"\s*[\[;!]", text) and re.search(
        r"^[ \t]*\[(?:Script Info|Events)\]", text, re.M | re.I
    ):
        return "ass"
    if any(_TIMING.match(line) for line in text.split("\n")):
        return "srt"
    return "ass" if suffix == ".ssa" else suffix[1:]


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


# -- ASS recebido -------------------------------------------------------------
@dataclass(frozen=True)
class _Event:
    time: tuple[float, float]
    fields: dict[str, str]


@dataclass(frozen=True)
class _Script:
    info: dict[str, str]
    old: bool  # [V4 Styles], do SSA: o alinhamento tem outra numeração
    style_fields: list[str]
    styles: list[dict[str, str]]
    events: list[_Event]
    notes: tuple[str, ...]


def _names(value: str) -> list[str]:
    return [re.sub(r"[^a-z]", "", name.lower()) for name in value.split(",")]


def _parse_ass(text: str) -> _Script:
    section, info, old = "", {}, False
    default = _names(_STYLE_FIELDS)
    style_fields, event_fields = default, _names(_EVENT_FIELDS)
    styles: list[dict[str, str]] = []
    events: list[_Event] = []
    removed = wrong = 0
    for raw in text.split("\n"):
        line = _CONTROLS.sub("", raw).strip()
        if line.startswith("["):
            section = line.lower()
            removed += section.startswith(("[fonts", "[graphics"))
            old = old or section.startswith("[v4 styles")
            continue
        key, colon, value = line.partition(":")
        key, value = key.strip().lower(), value.strip()
        if not colon:
            continue
        if section.startswith("[script info") and key in _SCRIPT_KEYS:
            info[_SCRIPT_KEYS[key]] = value[:40]
        elif section.startswith(("[v4 styles", "[v4+ styles")):
            if key == "format":
                names = _names(value)
                known = {*default, "tertiarycolour", "alphalevel"}
                if set(names) <= known and {"name", "fontname", "fontsize"} <= set(names):
                    style_fields = names
            elif key == "style" and len(styles) < MAX_CUES:
                values = [part.strip() for part in value.split(",")]
                if len(values) >= len(style_fields):
                    styles.append(dict(zip(style_fields, values, strict=False)))
        elif section.startswith("[events"):
            if key == "format":
                names = _names(value)
                if {"start", "end", "text"} <= set(names) and names[-1] == "text":
                    event_fields = names
            elif key == "dialogue":
                values = value.split(",", len(event_fields) - 1)
                fields = dict(zip(event_fields, values, strict=False))
                times = [
                    _ASS_CLOCK.fullmatch(fields.get(name, "").strip()) for name in ("start", "end")
                ]
                if not all(times) or "text" not in fields:
                    wrong += 1
                    continue
                start, end = (_seconds(*match.groups()) for match in times)
                if end <= start:
                    wrong += 1
                    continue
                events.append(_Event((start, end), fields))
                if len(events) > MAX_CUES:
                    raise _too_many()
    notes = []
    if removed:
        notes.append(
            "Fontes e imagens embutidas na legenda não são usadas, por segurança: as letras podem "
            "sair diferentes."
        )
    if wrong:
        notes.append(f"Falas com tempo inválido foram ignoradas: {wrong}.")
    return _Script(info, old, style_fields, styles, events, tuple(notes))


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
    keep_original: bool = True,
    widths: Mapping[str, float] | None = None,
) -> str:
    """O ASS a desenhar num vídeo que aparece com ``width`` por ``height`` pontos.

    ``size`` é a porcentagem do lado menor da imagem: num vídeo deitado, a altura; em pé, a
    largura, para a frase caber. ``keep_original`` só vale para ASS e mantém os estilos dele.
    ``widths``, para ``wide_letters``, é a largura de cada letra em relação ao tamanho; com ela, a
    fala que tem uma palavra mais larga que a imagem sai menor ou com a palavra quebrada.
    """
    check_style(font, size, position)
    if subtitle.kind == "ass":
        lines = _restyled(_parse_ass(subtitle.text), font, size, position, keep_original)
    else:
        lines = _converted(subtitle, width, height, font, size, position, widths)
    return "\n".join(lines) + "\n"


def _converted(
    subtitle: Subtitle,
    width: int,
    height: int,
    font: str,
    size: float,
    position: str,
    widths: Mapping[str, float] | None,
) -> Iterator[str]:
    side = min(width, height)
    points, outline = side * size / 100, max(1.0, side * size / 1600)
    room = _room(width, height, size)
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
    for (start, end), text in _texts(subtitle):
        if widths:
            text = _fit(text, widths, room, points)
        yield f"Dialogue: 0,{_clock(start)},{_clock(end)},Default,,0,0,0,,{text}"


def _texts(subtitle: Subtitle) -> Iterator[tuple[tuple[float, float], str]]:
    markup = _vtt_markup if subtitle.kind == "vtt" else _srt_markup
    for time, text in _parse_cues(subtitle.text, subtitle.kind)[0]:
        yield time, markup(text)


# -- palavra mais larga que a imagem ------------------------------------------
# O libass só quebra linha em espaço: sem isto, a palavra que não cabe sairia cortada.
def _room(width: int, height: int, size: float) -> float:
    """Largura de uma linha, em tamanhos de letra, com folga para o contorno."""
    return 0.88 * width / (min(width, height) * size / 100)


def write_ruler(letters: Sequence[str], font: str, times: int) -> str:
    """ASS que escreve cada letra ``times`` vezes, uma letra a cada 0,1 s, para ser medida."""
    check_style(font, 5, "base")
    side, points = RULER
    lines = ["[Script Info]", "ScriptType: v4.00+", f"PlayResX: {side}", "PlayResY: 100"]
    lines += ["WrapStyle: 2", "", "[V4+ Styles]", f"Format: {_STYLE_FIELDS}"]
    lines.append(
        f"Style: Default,{font.strip()},{points},&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,"
        "0,0,0,0,100,100,0,0,1,0,0,5,0,0,0,-1"
    )
    lines += ["", "[Events]", f"Format: {_EVENT_FIELDS}"]
    for n, letter in enumerate(letters):
        text = _protect(letter) * times
        lines.append(f"Dialogue: 0,{_clock(n / 10)},{_clock((n + 1) / 10)},Default,,0,0,0,,{text}")
    return "\n".join(lines) + "\n"


def _words(text: str) -> Iterator[list[tuple[str, str]]]:
    """As palavras do texto protegido: cada pedaço e a letra que ele desenha, vazia na marcação."""
    word: list[tuple[str, str]] = []
    for part in _TOKEN.findall(text):
        if part in (" ", "\\N"):
            yield [*word, (part, "")]
            word = []
        elif part[0] == "{":
            word.append((part, ""))
        else:
            word.append((part, part[1] if part[1:] in ("{", "}") else part[0]))
    yield word


def wide_letters(subtitle: Subtitle, width: int, height: int, size: float) -> frozenset[str]:
    """As letras a medir: as das palavras que talvez não caibam na largura da imagem."""
    if subtitle.kind == "ass":
        return frozenset()  # o ASS tem posições e quebras próprias: só avisa, por ``long_words``
    room = _room(width, height, size)
    found: set[str] = set()
    for _, text in _texts(subtitle):
        if len(text) > room:
            for word in _words(text):
                letters = [letter for _, letter in word if letter]
                if len(letters) > room:  # nenhuma letra comum é mais larga que o tamanho dela
                    found.update(letters)
    return frozenset(found)


def _fit(text: str, widths: Mapping[str, float], room: float, points: float) -> str:
    """Diminui a letra só desta fala, até ``_SMALLEST``; se não bastar, quebra a palavra."""

    def measure(letter: str) -> float:
        if not letter or unicodedata.category(letter) in ("Mn", "Me", "Cf"):
            return 0.0  # acento solto: fica junto da letra anterior
        return widths.get(letter, 1.0)

    words = [[(part, measure(letter)) for part, letter in word] for word in _words(text)]
    widest = max(sum(width for _, width in word) for word in words)
    if widest <= room:
        return text
    scale = max(_SMALLEST, room / widest)
    result = [f"{{\\fs{points * scale:.2f}}}"]
    for word in words:
        line = 0.0
        for part, width in word:
            if line and line + width > room / scale + 1e-6:
                result.append("\\N")
                line = 0.0
            line += width
            result.append(part)
    return "".join(result)


def long_words(ass: str, width: int, height: int) -> list[list[tuple[str, str, float]]]:
    """Por fala do ASS, as palavras que talvez não caibam na imagem: fonte, letras e espaço.

    O espaço é a largura da imagem em tamanhos da letra. Só valem o estilo e as trocas de fonte e
    de tamanho; posição, negrito e espaço entre letras ficam de fora, por isso serve só de aviso.
    """
    script = _parse_ass(ass)
    canvas = _canvas_height(script.info) * width / height
    styles = {style.get("name", "").lstrip("*"): style for style in script.styles}
    found = []
    for event in script.events:
        style = styles.get(event.fields.get("style", "").strip().lstrip("*"))
        style = style or styles.get("Default", {})
        font, size = style.get("fontname", ""), _positive(style.get("fontsize", ""), 18)
        stretch = _positive(style.get("scalex", ""), 100)
        words, word, room = [], "", math.inf
        for part in [*_ASS_PART.findall(event.fields["text"]), " "]:
            if part[0] == "{":
                if re.search(r"\\p[1-9]", part):
                    break  # daqui em diante é desenho, e não texto
                for name, value in re.findall(r"\\(fn|fscx|fs(?![cp]))([^\\})]*)", part):
                    if name == "fn":
                        font = value.strip() or style.get("fontname", "")
                    elif name == "fs":
                        size = _positive(value, _positive(style.get("fontsize", ""), 18))
                    else:
                        stretch = _positive(value, _positive(style.get("scalex", ""), 100))
            elif part in (" ", "\\N", "\\n"):
                if len(word) > room:  # nenhuma letra comum é mais larga que o tamanho dela
                    words.append((font.lstrip("@"), word, room))
                word, room = "", math.inf
            else:
                word += part
                room = min(room, canvas / (size * stretch / 100))
        if words:
            found.append(words)
    return found


def _positive(value: str, default: float) -> float:
    """Número comum e maior que zero; tamanho relativo (``+2``) ou inválido vira o padrão."""
    match = re.fullmatch(r"\s*(\d{1,6}(?:\.\d{1,6})?)\s*", value, re.ASCII)
    return float(match[1]) if match and float(match[1]) > 0 else default


def too_wide(word: str, widths: Mapping[str, float], room: float) -> bool:
    marks = ("Mn", "Me", "Cf")
    return sum(widths.get(x, 1.0) for x in word if unicodedata.category(x) not in marks) > room


def _clock(seconds: float) -> str:
    rest, hundredths = divmod(round(seconds * 100), 100)
    minutes, rest = divmod(rest, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{rest:02}.{hundredths:02}"


def _restyled(script: _Script, font: str, size: float, position: str, keep: bool) -> Iterator[str]:
    info = {"ScriptType": "v4.00" if script.old else "v4.00+", **script.info}
    yield "[Script Info]"
    yield from (f"{key}: {value}" for key, value in info.items())
    yield from ("", "[V4 Styles]" if script.old else "[V4+ Styles]")
    yield f"Format: {', '.join(script.style_fields)}"
    top = position == "topo"
    alignment = (6 if top else 2) if script.old else (8 if top else 2)
    mine = {
        "fontname": font.strip(),
        "fontsize": f"{_canvas_height(script.info) * size / 100:.2f}",
        "alignment": str(alignment),
    }
    styles = script.styles
    if not keep and not styles:
        styles = [dict.fromkeys(_names(_STYLE_FIELDS), "0") | {"name": "Default"}]
        styles[0] |= {"primarycolour": "&H00FFFFFF", "scalex": "100", "scaley": "100"}
        styles[0] |= {"borderstyle": "1", "outline": "2"}
    for style in styles:
        if not keep:
            style = {**style, **mine}
        yield "Style: " + ",".join(style.get(name, "") for name in script.style_fields)
    yield from ("", "[Events]", f"Format: {_EVENT_FIELDS}")
    for event in script.events:
        get = {name: value.strip() for name, value in event.fields.items() if name != "text"}.get
        text = event.fields["text"]
        if not keep:
            text = re.sub(r"\{[^}]*\}", _without_font, text)
        layer = get("layer", "0")
        margins = ",".join(get(name) or "0" for name in ("marginl", "marginr", "marginv"))
        start, end = map(_clock, event.time)
        yield (
            f"Dialogue: {layer if layer.isdecimal() else 0},{start},{end},"
            f"{get('style') or 'Default'},{get('name', '')},{margins},{get('effect', '')},{text}"
        )


def _without_font(block: re.Match[str]) -> str:
    return re.sub(r"\\fn[^\\})]*|\\fs[\d.+\-]+", "", block[0])


def _canvas_height(info: dict[str, str]) -> float:
    """A altura em que os tamanhos do ASS são medidos, com os mesmos padrões do libass."""

    def number(key: str) -> int:
        match = re.match(r"\d{1,6}", info.get(key, ""), re.ASCII)
        return int(match[0]) if match else 0

    height, width = number("PlayResY"), number("PlayResX")
    if height:
        return height
    if not width:
        return 288
    return 1024 if width == 1280 else max(1, width * 3 / 4)
