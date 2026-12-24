"""Leitura de HTML/CSS e extração de cores e fontes. Sem Qt e sem rede.

Todo o conteúdo analisado vem de terceiros: é só lido, nunca interpretado como código.
"""

from __future__ import annotations

import colorsys
import json
import math
import re
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass, field
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit

from . import roles

MAX_COLORS = 200
MAX_FONTS = 100
MAX_VARIABLES = 200


# -- HTML ---------------------------------------------------------------------
@dataclass
class PageSources:
    styles: list[str] = field(default_factory=list)  # blocos <style> (ou o próprio CSS)
    # atributos style=""; o de <html> e o de <body> vêm como regra, "body{...}"
    inline: list[str] = field(default_factory=list)
    links: list[str] = field(default_factory=list)  # folhas de estilo referenciadas
    base: str = ""
    title: str = ""
    theme_color: str = ""


class _PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.sources = PageSources()
        self._inside = ""
        self._buffer: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: value or "" for name, value in attrs}
        if values.get("style"):
            style = values["style"]
            self.sources.inline.append(f"{tag}{{{style}}}" if tag in ("html", "body") else style)
        if tag in ("style", "title"):
            self._inside, self._buffer = tag, []
        elif tag == "link":
            if "stylesheet" in values.get("rel", "").lower().split() and values.get("href"):
                self.sources.links.append(values["href"])
        elif tag == "base" and not self.sources.base:
            self.sources.base = values.get("href", "")
        elif tag == "meta" and values.get("name", "").lower() == "theme-color":
            self.sources.theme_color = self.sources.theme_color or values.get("content", "")

    def handle_data(self, data: str) -> None:
        if self._inside:
            self._buffer.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == self._inside:
            self.flush()

    def flush(self) -> None:
        text = "".join(self._buffer)
        if self._inside == "style":
            self.sources.styles.append(text)
        elif self._inside == "title" and not self.sources.title:
            self.sources.title = " ".join(text.split())[:200]
        self._inside, self._buffer = "", []


def parse_html(text: str) -> PageSources:
    parser = _PageParser()
    try:
        parser.feed(text)
        parser.close()
    except (AssertionError, ValueError):
        pass  # HTML muito quebrado: vale o que já foi lido
    parser.flush()
    return parser.sources


_META_CHARSET = re.compile(rb"<meta[^>]{0,200}?charset\s*=\s*[\"']?([A-Za-z0-9_-]{2,40})", re.I)
_ENCODINGS = {
    "utf-8", "utf8", "utf-16", "us-ascii", "ascii", "iso-8859-1", "iso-8859-15", "latin-1",
    "windows-1250", "windows-1251", "windows-1252", "cp1252", "shift_jis", "euc-jp", "euc-kr",
    "gbk", "gb2312", "gb18030", "big5", "koi8-r",
}  # fmt: skip


def decode(body: bytes, charset: str = "") -> str:
    if not charset:
        found = _META_CHARSET.search(body[:4096])
        charset = found.group(1).decode("ascii") if found else ""
    charset = charset.strip().lower()
    return body.decode(charset if charset in _ENCODINGS else "utf-8", "replace")


# -- CSS ----------------------------------------------------------------------
_TOKEN = re.compile(
    r"/\*[^*]*\*+(?:[^/*][^*]*\*+)*/"  # comentário
    r"|/\*.*"  # comentário sem fim
    r"|\"(?:\\.|[^\"\\\n])*\"?"
    r"|'(?:\\.|[^'\\\n])*'?"
    r"|[{};()]"
    r"|[^\"'{};()/]+"
    r"|/",
    re.S,
)


def statements(css: str) -> Iterator[tuple[str, tuple[str, ...]]]:
    """(declaração ou regra @, blocos que a envolvem: os 4 de fora e os 3 de dentro)."""
    context: list[str] = []

    def around() -> tuple[str, ...]:
        return (*context[:4], *context[max(4, len(context) - 3) :])

    buffer: list[str] = []
    depth = 0
    for match in _TOKEN.finditer(css):
        token = match.group()
        if token.startswith("/*"):
            buffer.append(" ")
            continue
        if token == "{":
            context.append("".join(buffer).strip()[:200].lower())
            buffer, depth = [], 0
            continue
        if token == "}" or (token == ";" and depth == 0):
            text = "".join(buffer).strip()
            if text:
                yield text, around()
            buffer, depth = [], 0
            if token == "}" and context:
                context.pop()
            continue
        if token == "(":
            depth += 1
        elif token == ")" and depth:
            depth -= 1
        buffer.append(token)
    text = "".join(buffer).strip()
    if text:
        yield text, around()


_IMPORT = re.compile(r"@import\s+(?:url\(\s*)?[\"']?([^\"')\s;]{1,2000})", re.I)


def find_imports(css: str) -> list[str]:
    if "@import" not in css.lower():
        return []
    found = (_IMPORT.match(text) for text, context in statements(css) if not context)
    return [match.group(1) for match in found if match]


_PROPERTY = re.compile(r"--[\w-]{1,80}|-?[a-zA-Z][a-zA-Z-]{0,60}")
_IMPORTANT = re.compile(r"!\s*important\s*$", re.I)


def declaration(text: str) -> tuple[str, str] | None:
    name, separator, value = text.partition(":")
    name = name.strip()
    if not separator or not _PROPERTY.fullmatch(name):
        return None
    if not name.startswith("--"):
        name = name.lower()
    return name, _IMPORTANT.sub("", value.strip()).strip()


# -- cores --------------------------------------------------------------------
_NAMED_TABLE = """
aliceblue f0f8ff antiquewhite faebd7 aqua 00ffff aquamarine 7fffd4 azure f0ffff beige f5f5dc
bisque ffe4c4 black 000000 blanchedalmond ffebcd blue 0000ff blueviolet 8a2be2 brown a52a2a
burlywood deb887 cadetblue 5f9ea0 chartreuse 7fff00 chocolate d2691e coral ff7f50
cornflowerblue 6495ed cornsilk fff8dc crimson dc143c cyan 00ffff darkblue 00008b darkcyan 008b8b
darkgoldenrod b8860b darkgray a9a9a9 darkgreen 006400 darkgrey a9a9a9 darkkhaki bdb76b
darkmagenta 8b008b darkolivegreen 556b2f darkorange ff8c00 darkorchid 9932cc darkred 8b0000
darksalmon e9967a darkseagreen 8fbc8f darkslateblue 483d8b darkslategray 2f4f4f
darkslategrey 2f4f4f darkturquoise 00ced1 darkviolet 9400d3 deeppink ff1493 deepskyblue 00bfff
dimgray 696969 dimgrey 696969 dodgerblue 1e90ff firebrick b22222 floralwhite fffaf0
forestgreen 228b22 fuchsia ff00ff gainsboro dcdcdc ghostwhite f8f8ff gold ffd700 goldenrod daa520
gray 808080 green 008000 greenyellow adff2f grey 808080 honeydew f0fff0 hotpink ff69b4
indianred cd5c5c indigo 4b0082 ivory fffff0 khaki f0e68c lavender e6e6fa lavenderblush fff0f5
lawngreen 7cfc00 lemonchiffon fffacd lightblue add8e6 lightcoral f08080 lightcyan e0ffff
lightgoldenrodyellow fafad2 lightgray d3d3d3 lightgreen 90ee90 lightgrey d3d3d3 lightpink ffb6c1
lightsalmon ffa07a lightseagreen 20b2aa lightskyblue 87cefa lightslategray 778899
lightslategrey 778899 lightsteelblue b0c4de lightyellow ffffe0 lime 00ff00 limegreen 32cd32
linen faf0e6 magenta ff00ff maroon 800000 mediumaquamarine 66cdaa mediumblue 0000cd
mediumorchid ba55d3 mediumpurple 9370db mediumseagreen 3cb371 mediumslateblue 7b68ee
mediumspringgreen 00fa9a mediumturquoise 48d1cc mediumvioletred c71585 midnightblue 191970
mintcream f5fffa mistyrose ffe4e1 moccasin ffe4b5 navajowhite ffdead navy 000080 oldlace fdf5e6
olive 808000 olivedrab 6b8e23 orange ffa500 orangered ff4500 orchid da70d6 palegoldenrod eee8aa
palegreen 98fb98 paleturquoise afeeee palevioletred db7093 papayawhip ffefd5 peachpuff ffdab9
peru cd853f pink ffc0cb plum dda0dd powderblue b0e0e6 purple 800080 rebeccapurple 663399
red ff0000 rosybrown bc8f8f royalblue 4169e1 saddlebrown 8b4513 salmon fa8072 sandybrown f4a460
seagreen 2e8b57 seashell fff5ee sienna a0522d silver c0c0c0 skyblue 87ceeb slateblue 6a5acd
slategray 708090 slategrey 708090 snow fffafa springgreen 00ff7f steelblue 4682b4 tan d2b48c
teal 008080 thistle d8bfd8 tomato ff6347 turquoise 40e0d0 violet ee82ee wheat f5deb3 white ffffff
whitesmoke f5f5f5 yellow ffff00 yellowgreen 9acd32
""".split()
NAMED = dict(zip(_NAMED_TABLE[::2], _NAMED_TABLE[1::2], strict=True))

_FUNCTIONS = r"(?:rgba?|hsla?|oklab|oklch)\([^()]{0,120}\)"
_COLOR = re.compile(rf"#[0-9a-fA-F]{{3,8}}(?![\w-])|(?<![\w-]){_FUNCTIONS}", re.I)
_WORD = re.compile(r"(?<![\w#.-])[a-zA-Z]{3,20}(?![\w(.-])")
# Os "*+" e "++" não voltam atrás: num valor enorme sem o ")" final, a busca termina na primeira
# passada em vez de testar cada divisão possível entre dois trechos que aceitam as mesmas letras.
_NOISE = re.compile(r"url\(\s*+(?:\"[^\"]*\"|'[^']*'|[^()\"']*+)\)|\"[^\"]*\"|'[^']*'", re.I)
_VAR = re.compile(r"var\(\s*(--[\w-]{1,80})\s*(?:,[^()]*+(?:\([^()]*+\)[^()]*+)?)?\)")


def _number(text: str, percent_of: float = 1.0) -> float:
    text = text.strip().lower()
    if text == "none":
        return 0.0
    if text.endswith("%"):
        value = float(text[:-1]) / 100 * percent_of
    else:
        value = float(text)
    if not math.isfinite(value) or abs(value) > 1e6:
        raise ValueError(text)
    return value


def _angle(text: str) -> float:
    """Ângulo em graus."""
    text = text.strip().lower()
    for unit, factor in (("deg", 1.0), ("grad", 0.9), ("rad", 180 / math.pi), ("turn", 360.0)):
        if text.endswith(unit):
            return _number(text[: -len(unit)]) * factor
    return _number(text)


def _clamp(value: float, top: float = 1.0) -> float:
    return min(max(value, 0.0), top)


def _from_oklab(lightness: float, a: float, b: float) -> tuple[float, float, float]:
    long = (lightness + 0.3963377774 * a + 0.2158037573 * b) ** 3
    medium = (lightness - 0.1055613458 * a - 0.0638541728 * b) ** 3
    short = (lightness - 0.0894841775 * a - 1.2914855480 * b) ** 3
    linear = (
        4.0767416621 * long - 3.3077115913 * medium + 0.2309699292 * short,
        -1.2684380046 * long + 2.6097574011 * medium - 0.3413193965 * short,
        -0.0041960863 * long - 0.7034186147 * medium + 1.7076147010 * short,
    )
    gamma = (
        12.92 * v if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055
        for v in (_clamp(v) for v in linear)
    )
    return tuple(255 * _clamp(v) for v in gamma)


def _channels(name: str, args: list[str]) -> tuple[float, float, float]:
    first, second, third = args
    if name.startswith("rgb"):
        return tuple(_clamp(_number(v, 255), 255) for v in args)
    if name.startswith("hsl"):
        hue = (_angle(first) % 360) / 360
        saturation = _clamp(_number(second.rstrip("%")) / 100)
        lightness = _clamp(_number(third.rstrip("%")) / 100)
        return tuple(255 * v for v in colorsys.hls_to_rgb(hue, lightness, saturation))
    lightness = _clamp(_number(first, 1.0))
    if name == "oklab":
        return _from_oklab(lightness, _number(second, 0.4), _number(third, 0.4))
    chroma, hue = _number(second, 0.4), math.radians(_angle(third))
    return _from_oklab(lightness, chroma * math.cos(hue), chroma * math.sin(hue))


def parse_color(text: str) -> str | None:
    """Normaliza para #rrggbb (ou #rrggbbaa). None se inválida ou totalmente transparente."""
    text = text.strip().lower()
    if text in NAMED:
        return "#" + NAMED[text]
    if text.startswith("#"):
        digits = text[1:]
        if len(digits) not in (3, 4, 6, 8) or any(c not in "0123456789abcdef" for c in digits):
            return None
        if len(digits) < 6:
            digits = "".join(c * 2 for c in digits)
        if digits[6:] == "00":
            return None
        return "#" + (digits[:6] if digits[6:] == "ff" else digits)
    name, separator, rest = text.partition("(")
    if not separator or not rest.endswith(")"):
        return None
    args = [a for a in re.split(r"[\s,/]+", rest[:-1].strip()) if a]
    if len(args) not in (3, 4) or name not in ("rgb", "rgba", "hsl", "hsla", "oklab", "oklch"):
        return None
    try:
        red, green, blue = _channels(name, args[:3])
        alpha = _clamp(_number(args[3], 1.0)) if len(args) == 4 else 1.0
    except (ValueError, OverflowError):
        return None
    opacity = round(alpha * 255)
    if opacity == 0:
        return None
    result = f"#{round(red):02x}{round(green):02x}{round(blue):02x}"
    return result if opacity == 255 else f"{result}{opacity:02x}"


def _category(name: str) -> str:
    if name in ("color", "caret-color", "-webkit-text-fill-color"):
        return "texto"
    if name.startswith("background"):
        return "fundo"
    if name.startswith(("border", "outline", "column-rule")):
        return "borda"
    return "outros"


def _takes_color(name: str) -> bool:
    return _category(name) != "outros" or name in (
        "fill",
        "stroke",
        "box-shadow",
        "text-shadow",
        "accent-color",
        "text-decoration",
        "text-decoration-color",
        "scrollbar-color",
        "stop-color",
    )


def _resolve(value: str, variables: dict[str, str], depth: int = 0) -> str:
    """Substitui var(--x) pelo valor da variável, com profundidade e tamanho limitados."""
    if depth >= 5 or "var(" not in value or len(value) > 4000:
        return value
    replaced = _VAR.sub(lambda m: variables.get(m.group(1), "")[:500], value)
    return value if replaced == value else _resolve(replaced, variables, depth + 1)


def _colors_in(value: str, named: bool) -> Iterator[str]:
    cleaned = _NOISE.sub(" ", value)
    for match in _COLOR.finditer(cleaned):
        if color := parse_color(match.group()):
            yield color
    if named:
        for match in _WORD.finditer(_COLOR.sub(" ", cleaned)):
            word = match.group().lower()
            if word in NAMED:
                yield "#" + NAMED[word]


# -- fontes -------------------------------------------------------------------
_GENERIC = {
    "serif", "sans-serif", "monospace", "cursive", "fantasy", "system-ui", "ui-serif",
    "ui-sans-serif", "ui-monospace", "ui-rounded", "math", "emoji", "fangsong", "inherit",
    "initial", "unset", "revert", "revert-layer", "-apple-system", "blinkmacsystemfont",
}  # fmt: skip
_SIZE = re.compile(
    r"(?:^|\s)(?:\d{0,6}\.?\d{1,6}(?:px|em|rem|%|pt|vw|vh|ex|ch)|(?:xx?-)?(?:small|large)|medium"
    r"|smaller|larger|(?:calc|clamp|min|max|var)\([^()]*(?:\([^()]*\))?[^()]*\))"
    r"(?:\s*/\s*[^\s,]+)?\s+(?=\S)",
    re.I,
)
_UNSAFE_IN_NAME = re.compile(r"[\x00-\x1f\x7f\"';{}<>\\]")


def clean_font_name(text: str) -> str:
    name = " ".join(_UNSAFE_IN_NAME.sub(" ", text).split())[:80]
    return "" if "(" in name or "*/" in name or name.startswith(("!", "$")) else name


def first_family(stack: str) -> str:
    """Primeira família que não é genérica, ou vazio."""
    for part in stack.split(",")[:20]:
        name = clean_font_name(part)
        if name and name.lower() not in _GENERIC:
            return name
    return ""


def google_fonts(url: str) -> list[str]:
    try:
        parts = urlsplit(url)
    except ValueError:
        return []
    if parts.hostname != "fonts.googleapis.com":
        return []
    names = []
    for value in parse_qs(parts.query).get("family", [])[:30]:
        for family in value.split("|")[:30]:
            if name := clean_font_name(family.split(":", 1)[0]):
                names.append(name)
    return names


# -- resultado ----------------------------------------------------------------
@dataclass
class ColorUse:
    value: str
    count: int
    contexts: dict[str, int]


@dataclass
class FontUse:
    name: str
    count: int  # vezes como primeira opção em font-family/font
    declared: bool  # tem @font-face
    google: bool


@dataclass
class Palette:
    colors: list[ColorUse] = field(default_factory=list)
    fonts: list[FontUse] = field(default_factory=list)
    variables: list[tuple[str, str]] = field(default_factory=list)  # (--nome, cor)
    url: str = ""
    title: str = ""
    theme_color: str = ""
    stylesheets: int = 0
    warnings: list[str] = field(default_factory=list)
    roles: tuple[roles.Role, ...] = ()


_PAGE = {"body", "html"}
_ROLE_PROPERTIES = {"background", "background-color", "color", "accent-color"}


def _selector(context: tuple[str, ...]) -> str:
    return " ".join(block for block in context if not block.startswith("@"))


def analyze(
    sheets: Iterable[str], inline: Iterable[str] = (), google: Iterable[str] = ()
) -> Palette:
    declarations: list[tuple[str, str, tuple[str, ...], int]] = []
    variables: dict[str, str] = {}
    defaults: dict[str, str] = {}  # as que valem na página inteira, sem condição
    sources = [(css, False) for css in sheets] + [(f"x{{{style}}}", True) for style in inline]
    for css, in_attribute in sources:
        for text, context in statements(css):
            parsed = declaration(text)
            if parsed is None:
                continue
            name, value = parsed
            if name.startswith("--"):
                variables.setdefault(name, value)  # a primeira definição costuma ser a padrão
                if not roles.condition(context) and roles.kinds(_selector(context)) & _PAGE:
                    defaults.setdefault(name, value)
                continue
            strength = roles.NORMAL
            if in_attribute:
                context, strength = context[1:], roles.INLINE
            elif _IMPORTANT.search(text[-40:]):
                strength = roles.IMPORTANT
            declarations.append((name, value, context, strength))
    variables.update(defaults)

    colors: dict[str, Counter] = {}
    fonts: Counter = Counter()
    spelling: dict[str, str] = {}
    declared: set[str] = set()

    def add_color(color: str, category: str) -> None:
        colors.setdefault(color, Counter())[category] += 1

    def font_key(name: str) -> str:
        spelling.setdefault(name.casefold(), name)
        return name.casefold()

    tokens: list[tuple[str, str]] = []
    for name, value in variables.items():
        resolved = _resolve(value, variables).strip()
        found = list(_colors_in(resolved, named=True))
        if len(found) == 1 and (_COLOR.fullmatch(resolved) or resolved.lower() in NAMED):
            tokens.append((name, found[0]))
        for color in found if _COLOR.search(resolved) else []:
            add_color(color, "variável")

    uses: list[roles.Use] = [roles.Use(c, name, "") for name, c in tokens if name in defaults]
    for name, value, context, strength in declarations:
        if name in ("font-family", "font"):
            stack = value
            if name == "font":
                size = _SIZE.search(value[:500])
                stack = value[:500][size.end() :] if size else ""
            family = first_family(_resolve(stack, variables))
            if not family:
                continue
            if context and context[-1] == "@font-face":
                declared.add(font_key(family))
            else:
                fonts[font_key(family)] += 1
            continue
        takes = _takes_color(name)
        for color in _colors_in(_resolve(value, variables), named=takes):
            add_color(color, _category(name))
        if name in _ROLE_PROPERTIES:
            # Variável definida só em um tema ou componente não diz a cor da página.
            resolved = _resolve(value, defaults)
            found = list(_colors_in(resolved, named=True))
            if len(found) == 1 and "gradient(" not in resolved.lower():
                condition = roles.condition(context)
                uses.append(roles.Use(found[0], name, _selector(context), condition, strength))

    from_google = {font_key(name) for name in google}
    all_fonts = set(fonts) | declared | from_google
    font_list = [
        FontUse(spelling[key], fonts[key], key in declared, key in from_google) for key in all_fonts
    ]
    font_list.sort(key=lambda f: (-f.count, f.name.casefold()))
    color_list = [ColorUse(c, sum(places.values()), dict(places)) for c, places in colors.items()]
    color_list.sort(key=lambda c: (-c.count, c.value))
    palette = Palette(color_list[:MAX_COLORS], font_list[:MAX_FONTS], tokens[:MAX_VARIABLES])
    shown = {color.value for color in palette.colors}
    palette.roles = roles.assign([use for use in uses if use.color in shown])
    return palette


def analyze_html(text: str) -> Palette:
    """Analisa uma página já lida, sem rede: folhas de estilo externas só viram aviso."""
    sources = parse_html(text)
    external = len(sources.links) + sum(len(find_imports(style)) for style in sources.styles)
    google = [name for link in sources.links for name in google_fonts(link)]
    palette = analyze(sources.styles, sources.inline, google)
    palette.title = sources.title
    palette.theme_color = parse_color(sources.theme_color) or ""
    if external:
        palette.warnings.append(f"Folhas de estilo externas que não foram lidas: {external}.")
    return palette


# -- exportação ---------------------------------------------------------------
def to_json(palette: Palette) -> bytes:
    data = asdict(palette)
    data["variables"] = dict(palette.variables)
    return json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")


def to_css(palette: Palette) -> bytes:
    """Folha com os valores encontrados. Só entram cores normalizadas e nomes saneados."""
    lines = ["/* Tokens extraídos pelo Featherbox */", ":root {"]
    lines += [f"  --papel-{role.name}: {role.color};" for role in palette.roles if role.color]
    lines += [f"  --cor-{i}: {c.value};" for i, c in enumerate(palette.colors, 1)]
    lines += [f'  --fonte-{i}: "{f.name}";' for i, f in enumerate(palette.fonts, 1)]
    if palette.variables:
        lines.append("  /* variáveis de cor definidas pela página */")
        lines += [f"  {name}: {color};" for name, color in palette.variables]
    lines.append("}")
    return ("\n".join(lines) + "\n").encode("utf-8")


def to_text(palette: Palette) -> str:
    """Listas para ler no terminal, sem caracteres de controle vindos da página."""
    lines = [palette.title, palette.url]
    if palette.theme_color:
        lines.append(f"theme-color {palette.theme_color}")
    if palette.roles:
        lines += ["", "Papéis"]
    for role in palette.roles:
        color = role.color or roles.NOT_FOUND
        lines.append(f"  {role.name:<8}  {color:<9}  {role.describe()}")
    lines += ["", f"Cores ({len(palette.colors)})"]
    for color in palette.colors:
        places = ", ".join(f"{name} {count}" for name, count in color.contexts.items())
        lines.append(f"  {color.value:<9}  {color.count:>4}  {places}")
    lines += ["", f"Fontes ({len(palette.fonts)})"]
    for font in palette.fonts:
        origins = [
            label
            for label, present in (("@font-face", font.declared), ("Google Fonts", font.google))
            if present
        ]
        lines.append(f"  {font.name}  {font.count}  {', '.join(origins)}".rstrip())
    lines += ["", f"Variáveis de cor ({len(palette.variables)})"]
    lines += [f"  {name}  {color}" for name, color in palette.variables]
    safe = ("".join(c if c.isprintable() else " " for c in line) for line in lines)
    return "\n".join(safe).strip() + "\n"
