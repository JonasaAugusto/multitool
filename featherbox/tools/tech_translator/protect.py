"""O que não se traduz: acha os trechos técnicos e confere se voltaram (só biblioteca padrão).

Os trechos viram marcadores antes do envio, com ``featherbox_kit.outgoing.protect``: a IA não vê o
código nem pode mudá-lo. Ela ainda pode perder, repetir ou inventar um marcador; ``Part.review``
aponta cada caso.

Fica de fora o que não tem cara de código no meio do texto: código sem cercas nem crases,
identificador de uma palavra só (``total``) e o texto dentro de atributos de HTML, que não é
traduzido.
"""

from __future__ import annotations

import re
from bisect import bisect_left
from collections import Counter
from collections.abc import Collection, Iterator, Sequence
from dataclasses import dataclass, replace

from featherbox_kit.outgoing import Outgoing, Span, protect
from featherbox_kit.sensitive import merge_spans

MARK = re.compile(r"\[\[[A-Z][A-Z0-9_]{0,30}-[0-9a-f]{4,32}-[0-9]{1,9}\]\]")
BLOCK = "BLOCO"  # parte de um bloco de código que não é comentário
# Tipo do marcador: como dizer um e vários. Os outros tipos são segredos e dados pessoais.
KINDS = {
    BLOCK: ("bloco de código", "partes de blocos de código"),
    "CODIGO": ("trecho de código", "trechos de código"),
    "LINK": ("link", "links"),
    "CAMINHO": ("caminho", "caminhos"),
    "VARIAVEL": ("nome de variável", "nomes de variáveis"),
    "OPCAO": ("parâmetro", "parâmetros"),
    "HTML": ("trecho HTML", "trechos HTML"),
}
_SHOWN = 60  # caracteres de um trecho citado num aviso
_LISTED = 5  # trechos citados por aviso

# -- trechos no meio do texto --------------------------------------------------
_EXT = (
    r"(?:py|pyi|js|mjs|cjs|ts|jsx|tsx|json|jsonl|ya?ml|toml|ini|cfg|conf|env|md|rst|txt|csv|tsv|xml"
    r"|html?|css|scss|less|java|kt|c|h|cpp|hpp|cs|go|rs|rb|php|sql|sh|bash|bat|cmd|ps1|exe|dll|so"
    r"|zip|gz|tar|lock|log|vue|svelte|swift|dart|lua|ipynb|pdf|png|jpe?g|svg|gif|webp)"
)
_NAME = r"[^\W\d_]"  # letra
_NOT_CODE = {"macOS", "watchOS", "tvOS", "visionOS", "iPadOS", "eBay"}
_TAIL = ".,;:!?*'\"”’»"
_INLINE = [
    (kind, re.compile(pattern))
    for kind, pattern in (
        ("LINK", r"(?i)(?<![a-z0-9])(?:[a-z][a-z0-9+.-]{1,20}://|mailto:|www\.)[^\s<>\"`]+"),
        ("LINK", r"(?<=\]\()[^\s()]+(?:\([^\s()]*\)[^\s()]*)?"),  # destino de [texto](destino)
        ("LINK", r"(?m)(?<=\]:) ?(?=\S*[./#])[^\s<>]+$"),  # [referência]: destino
        (
            "LINK",
            r"(?i)(?<![\w.@-])(?:[a-z0-9](?:[a-z0-9-]{0,62})\.){1,8}(?:com|org|net|io|dev|app|br|gov"
            r"|edu)(?![\w-])(?:[/:][^\s<>\"`]*)?",
        ),
        ("EMAIL", r"(?<![\w.+-])[\w.+-]{1,64}@(?:[\w-]{1,63}\.){1,8}[^\W\d_]{2,63}"),
        (
            "CAMINHO",
            r"(?<!\w)(?:[A-Za-z]:[\\/]|\\\\(?=\w)|\.{1,2}\\|%\w{1,40}%\\)"
            r"(?:[^\s\\/\"'<>|*?:]{1,120}(?: [^\s\\/\"'<>|*?:]{1,60}){0,2}[\\/]){0,30}"
            r"[^\s\\/\"'<>|*?:]{0,120}",
        ),
        (
            "CAMINHO",
            r"(?<![\w/.<~\\])(?:~|\.{1,2})?/(?:[\w.@%+:{}-]{1,120}/){0,40}[\w.@%+:{}-]{1,120}/?",
        ),
        ("CAMINHO", rf"(?<![\w/.\\-])(?:[\w.@-]{{1,80}}/){{0,20}}[\w@.-]{{1,80}}\.{_EXT}(?!\w)"),
        ("VARIAVEL", r"\{\{[^{}\r\n]{1,200}\}\}|\{%[^%\r\n]{1,200}%\}"),
        ("VARIAVEL", r"\$\{[^{}\r\n]{1,200}\}|\$\([^()\r\n]{1,200}\)|\$(?:env:)?[A-Za-z_]\w*"),
        ("VARIAVEL", r"\{[^\W\d][\w.\[\]]{0,80}(?:![rsa])?(?::[^{}\s]{0,20})?\}|\{\d{0,3}\}"),
        ("VARIAVEL", r"%[A-Za-z_]\w{0,60}%(?!\w)"),
        (
            "VARIAVEL",
            r"(?<![\d%])%(?:\(\w{1,60}\)|\d{1,2}\$)?[-+#0]{0,3}\d{0,3}(?:\.\d{1,3})?"
            r"(?:l{1,2}|h|z)?[sdiufgxXeEr@](?![^\W\d_])",
        ),
        ("OPCAO", r"(?<![\w-])--[A-Za-z][\w-]*(?:=[^\s,;`)]+)?"),
        ("OPCAO", r"(?<!\S)-[A-Za-z](?![\w-])"),
        ("VARIAVEL", rf"(?<!\w)_{{0,2}}{_NAME}[^\W_]*(?:_{{1,2}}[^\W_]+)+(?!\w)(?:\(\))?"),
        ("VARIAVEL", r"(?<!\w)__(?:init|main|name|file|all|call|str|repr|enter|exit|new)__(?!\w)"),
        ("VARIAVEL", r"(?<!\w)[a-z]{2}[a-z0-9]*[A-Z][A-Za-z0-9]*(?!\w)(?:\(\))?"),
        ("VARIAVEL", r"(?<!\w)(?:[A-Z][a-z0-9]+){2,}(?!\w)(?:\(\))?"),
        ("VARIAVEL", rf"(?<![\w.]){_NAME}\w{{0,80}}(?:\.\w{{1,80}}){{0,8}}\(\)"),
        ("HTML", r"</?[A-Za-z][\w:-]*(?:\s[^<>]*)?/?>|&(?:#\w{1,8}|[A-Za-z]\w{1,30});"),
    )
]
_ELEMENT = re.compile(r"(?i)<(code|pre|script|style|kbd|samp)\b[^<>]*>|<!--")
_TICKS = re.compile(r"`+")
_BLANK = re.compile(r"\n[^\S\n]*\n")


def _inline(text: str, start: int, end: int) -> Iterator[tuple[int, int, str]]:
    yield from _elements(text, start, end)
    yield from _ticked(text, start, end)
    for kind, pattern in _INLINE:
        for match in pattern.finditer(text, start, end):
            first, last = match.span()
            if kind == "LINK" and text[first] == " ":
                first += 1
            if kind in ("LINK", "CAMINHO"):
                last = _without_tail(text, first, last)
            if last > first and text[first:last] not in _NOT_CODE:
                yield first, last, kind


def _without_tail(text: str, start: int, end: int) -> int:
    """Tira a pontuação da frase e o parêntese que não foi aberto dentro do trecho."""
    opened, closed = text.count("(", start, end), text.count(")", start, end)
    while end > start:
        if text[end - 1] in _TAIL:
            end -= 1
        elif text[end - 1] == ")" and closed > opened:
            end, closed = end - 1, closed - 1
        else:
            break
    return end


def _elements(text: str, start: int, end: int) -> Iterator[tuple[int, int, str]]:
    """Comentários e elementos de HTML cujo conteúdo é código."""
    lowered = text.lower() if len(text.lower()) == len(text) else text
    without_end = set()  # não procura de novo um fim que já não existe
    while match := _ELEMENT.search(text, start, end):
        start = match.end()
        closing = f"</{match[1].lower()}>" if match[1] else "-->"
        if closing in without_end:
            continue
        found = lowered.find(closing, start, end)
        if found < 0:
            without_end.add(closing)
            continue
        start = found + len(closing)
        yield match.start(), start, "HTML"


def _ticked(text: str, start: int, end: int) -> Iterator[tuple[int, int, str]]:
    """`código` e ``código``, dentro do mesmo parágrafo."""
    edges = [start, *(match.end() for match in _BLANK.finditer(text, start, end)), end]
    for first, last in zip(edges, edges[1:], strict=False):
        runs = [match.span() for match in _TICKS.finditer(text, first, last)]
        later: dict[int, list[int]] = {}
        for index in range(len(runs) - 1, -1, -1):
            later.setdefault(runs[index][1] - runs[index][0], []).append(index)
        index = 0
        while index < len(runs):
            same = later[runs[index][1] - runs[index][0]]
            while same and same[-1] <= index:
                same.pop()
            if same:
                yield runs[index][0], runs[same[-1]][1], "CODIGO"
                index = same[-1]
            index += 1


# -- blocos de código ----------------------------------------------------------
_LINE = re.compile(r"[^\n]*\n|[^\n]+")
_FENCE = re.compile(r"([ \t>]*(?:(?:[-*+]|\d{1,9}[.)])[ \t]+)?)(`{3,}|~{3,})([^\r\n]*)")


@dataclass(frozen=True)
class _Fence:
    start: int
    end: int  # sem a quebra de linha final
    language: str
    body: int  # onde começa o código
    body_end: int


def _fences(text: str) -> list[_Fence]:
    """Blocos entre cercas; sem a cerca final, o bloco vai até o fim do texto."""
    found = []
    opened: tuple[int, int, str, str] | None = None  # início, corpo, cerca, linguagem
    for line in _LINE.finditer(text):
        match = _FENCE.match(text, *line.span())
        if not match:
            continue
        _, marks, rest = match.groups()
        if opened is None:
            if marks[0] == "~" or "`" not in rest:  # ```assim``` é código dentro da linha
                language = re.match(r"\s*\{?\.?([\w+#-]*)", rest)
                opened = (line.start(), line.end(), marks, language[1].lower() if language else "")
        elif marks.startswith(opened[2]) and not rest.strip():
            found.append(_Fence(opened[0], match.end(), opened[3], opened[1], line.start()))
            opened = None
    if opened is not None:
        body = min(opened[1], len(text))
        found.append(_Fence(opened[0], len(text), opened[3], body, len(text)))
    return found


def _languages(names: str) -> frozenset[str]:
    return frozenset(names.split())


_HASH = _languages(
    "python py python3 sh bash zsh shell console yaml yml toml ruby rb perl r dockerfile docker "
    "make makefile ini conf powershell ps1 pwsh elixir nix php"
)
_SLASH = _languages(
    "js javascript mjs ts typescript jsx tsx java c h cpp c++ cc cs csharp c# go golang rust rs "
    "kotlin kt swift php scala dart scss less jsonc json5 proto groovy"
)
_DASH = _languages("sql mysql postgresql postgres plsql tsql sqlite lua haskell hs")
_STAR = _SLASH | _languages("css sql mysql postgresql postgres plsql tsql sqlite")
_RAW_QUOTES = _languages(
    "sql mysql postgresql postgres plsql tsql sqlite powershell ps1 pwsh"
)  # nelas a barra invertida não escapa as aspas, ou depende do banco
_LONG_QUOTES = _languages("sh bash zsh shell console ruby rb perl php") | _RAW_QUOTES
_DIRECTIVE = re.compile(
    r"(?i)[!/+<>\[]|type:|noqa|pylint|pragma|-\*-|coding[:=]|eslint|@?ts-|prettier|go:|nolint|region"
    r"|endregion|requires|shellcheck|fmt:|isort|mypy|ruff|vim:|syntax=|escape=|source(mapping)?url"
    r"|include\b|define\b|if(n?def)?\b[^.]*$|endif\b"
)
_LETTER = re.compile(r"[^\W\d_]")
_STARS = r"/\*[\s\S]*?(?:\*/|\Z)"


def _scanner(language: str, code: str) -> re.Pattern[str]:
    """Acha textos entre aspas (ignorados) e comentários, estes no grupo 1.

    Na dúvida, só o comentário que começa a linha conta: é melhor deixar um comentário sem traduzir
    do que oferecer código à IA.
    """
    known = language in _HASH | _DASH | _STAR
    if not known or (language in _RAW_QUOTES and re.search(r"\\['\"]", code)):
        return re.compile(rf"(?m)^[^\S\n]*((?:#|//|--)[^\S\r\n][^\r\n]*|{_STARS})")
    quotes = []
    if language.startswith("py"):
        quotes = [rf"{mark}(?:\\[\s\S]|(?!{mark})[^\\])*(?:{mark}|\Z)" for mark in ('"""', "'''")]
    if language in _SLASH:
        quotes.append(r"`(?:\\[\s\S]|[^`\\])*`?")
    line = "" if language in _LONG_QUOTES else r"\n"
    escape, plain = ("", "") if language in _RAW_QUOTES else (r"\\[\s\S]|", r"\\")
    quotes += [rf"{mark}(?:{escape}[^{mark}{plain}{line}])*{mark}?" for mark in "\"'"]
    comments = [
        *([r"(?<!\S)#[^\r\n]*"] if language in _HASH else ()),
        *([r"(?<!\S)//[^\r\n]*"] if language in _SLASH else ()),
        *([r"(?<!\S)--[^\r\n]*"] if language in _DASH else ()),
        *([_STARS] if language in _STAR else ()),
    ]
    return re.compile(f"{'|'.join(quotes)}|({'|'.join(comments)})")


def _comments(text: str, fence: _Fence) -> Iterator[tuple[int, int]]:
    """O texto de cada comentário, linha a linha, sem o sinal nem os espaços das pontas."""
    pattern = _scanner(fence.language, text[fence.body : fence.body_end])
    doubtful = re.compile(r"[\"`]|'\)" if fence.language in _SLASH else r"\"|'\)")
    for match in pattern.finditer(text, fence.body, fence.body_end):
        if match.start(1) < 0:
            continue
        start, end = match.span(1)
        first = text.rfind("\n", 0, start) + 1
        starred = text.startswith("/*", start)
        alone = not text[first:start].strip(" \t>")
        if not alone and not starred and doubtful.search(text, start, end):
            continue  # pode ser um texto entre aspas que o leitor simples não entendeu
        if starred and text.endswith("*/", start + 2, end):
            end -= 2
        position = start
        for line in text[start:end].splitlines(keepends=True):
            sign = re.match(r"\s*(?:#+|/\*+|//|--+|\*+(?!\w))?!?\s*", line)
            left = position + (sign.end() if sign else 0)
            right = position + len(line.rstrip())
            position += len(line)
            if left < right and _LETTER.search(text, left, right):
                if not _DIRECTIVE.match(text, left, right):
                    yield left, right


# -- linhas de código sem cercas -------------------------------------------------
_LOOSE = re.compile(
    r"""(?x)
    (?:async\ )?def\ \w+\( | class\ \w+(?:\([^()]*\))?:$ | (?:export\ |async\ )*function\b[^()]*\(
    | (?:from\ [\w.]+\ )?import\ [\w.*]+(?:,\ ?[\w.*]+)*(?:\ as\ \w+)?;?$
    | import\ .{1,80}\ from\ ['"] | \#include\ [<"] | <\?php
    | (?:const|let|var)\ [\w$,{}\[\]\ ]{1,60}=
    | (?:public|private|protected)\ .*[({;]$
    | .*\)\ ?\{$ | \}.*\{$ | [.\#]?[\w-]+\ ?\{.*\}$
    | (?:if|elif|while)\ .*(?:==|!=|<=|>=|\().*:$
    | for\ \w+\ in\ \S*[(\[._]\S*:$ | (?:try|else|finally):$
    | [a-z_][\w.\[\]]*\ ?(?:[-+*/]=|:=|=)\ ?
        (?:["'\[{(]|-?\d|[\w.]+\(|True|False|None|null|true|false|new\ )
    | .*\ =\ .*;$ | [\w.]+\((?!(?:s|es|a|as|o|os)\)).*\);?$
    | \$\ \S | >>>\ \S | PS\ [A-Z]:.*>
    | git\ (?:clone|add|commit|push|pull|checkout|switch|merge
        |rebase|status|log|diff|init|fetch|reset)\b
    | (?:npm|yarn|pnpm)\ (?:install|i|run|start|test|ci|add)\b | pip3?\ install\b
    | docker\ (?:run|build|compose|pull|push|exec|ps)\b | (?:sudo\ )?apt(?:-get)?\ install\b
    | curl\ (?:-|http) | python3?\ (?:-m\ |\S+\.py) | cd\ [\w./~\\-]+$ | echo\ ["'$]
    | SELECT\ .+\ FROM\b | INSERT\ INTO\ | UPDATE\ \w+\ SET\b
    | DELETE\ FROM\ | (?:CREATE|ALTER|DROP)\ TABLE\b
    """
)


def loose_code(text: str, spans: Sequence[Span]) -> list[Span]:
    """Linhas que parecem código fora de cercas e crases. Regra simples: erra para os dois lados.

    ``spans`` são os trechos já protegidos: uma linha sem letras fora deles não conta.
    """
    fences = _fences(text)
    found: list[Span] = []
    index = near = 0
    for line in _LINE.finditer(text):
        while index < len(fences) and fences[index].end <= line.start():
            index += 1
        if index < len(fences) and line.end() > fences[index].start:
            continue
        content = line[0].strip()
        if not content or len(content) > 500 or "`" in content or not _LOOSE.match(content):
            continue
        start = line.start() + line[0].index(content)
        end = start + len(content)
        while near < len(spans) and spans[near].end <= start:
            near += 1
        rest, at, last = [], near, start
        while at < len(spans) and spans[at].start < end:
            rest.append(text[last : max(last, spans[at].start)])
            last = max(last, spans[at].end)
            at += 1
        rest.append(text[last:end])
        if _LETTER.search(" ".join(rest)):
            found.append(Span(start, end, "CODIGO"))
    return found


def technical_spans(text: str, *, comments: bool = False) -> list[Span]:
    """Código, links, caminhos, variáveis, opções e tags, em ordem e sem cruzamento.

    ``comments=True`` deixa de fora o texto dos comentários dos blocos de código, para traduzir.
    """
    spans: list[tuple[int, int, str]] = []
    position = 0
    for fence in _fences(text):
        spans += _inline(text, position, fence.start)
        position = fence.start
        for start, end in _comments(text, fence) if comments else ():
            spans.append((position, start, BLOCK))
            spans += _inline(text, start, end)
            position = end
        if position < fence.end:
            spans.append((position, fence.end, BLOCK))
        position = fence.end
    spans += _inline(text, position, len(text))
    return [Span(*span) for span in merge_spans(spans)]


def check_comments(original: str, translated: str, code: Collection[str] | None = None) -> bool:
    """Diz se, entre os marcadores de um bloco de código, só o texto dos comentários mudou.

    Os dois textos têm marcadores no lugar do código. ``code`` diz quais são de código; sem ele,
    todos são. O comentário precisa continuar na mesma linha: uma quebra a mais viraria código.
    """
    before, after = _split(original, code), _split(translated, code)
    if before[1::2] != after[1::2]:
        return False
    for old, new in zip(before[::2], after[::2], strict=True):
        if not old.strip():
            if new.strip() or "\n" in new or "\r" in new:
                return False
        elif not new.strip() or len(new.strip().splitlines()) > 1:
            return False
        elif "*/" in new or "/*" in new:
            return False
    return True


def _split(text: str, code: Collection[str] | None) -> list[str]:
    """Texto, marcador, texto, marcador... Um marcador que não é de código fica no texto."""
    pieces, last = [], 0
    for match in MARK.finditer(text):
        if code is None or match[0] in code:
            pieces += (text[last : match.start()], match[0])
            last = match.end()
    return [*pieces, text[last:]]


# -- partes para enviar --------------------------------------------------------
@dataclass(frozen=True)
class Review:
    text: str  # a tradução, com os trechos de volta
    masked: str  # a mesma, ainda com marcadores
    warnings: tuple[str, ...]
    code_intact: bool  # falso: o bloco de código veio desmontado, e o texto não serve


@dataclass(frozen=True)
class Part:
    """Um pedaço do texto. Juntar os ``source`` refaz o original, caractere por caractere."""

    source: str
    outgoing: Outgoing
    lead: str = ""  # espaços das pontas: não são enviados e voltam como eram
    trail: str = ""
    comments: tuple[str, ...] = ()  # blocos de código com comentários à mostra
    code: frozenset[str] = frozenset()  # os marcadores desses blocos

    @property
    def text(self) -> str:
        """O que sai do computador."""
        return self.outgoing.text[len(self.lead) : len(self.outgoing.text) - len(self.trail)]

    @property
    def translatable(self) -> bool:
        return bool(_LETTER.search(MARK.sub(" ", self.text)))

    def review(self, reply: str) -> Review:
        """Tira o que a IA inventou, devolve os trechos e diz o que não voltou como foi."""
        found = self.outgoing.check(reply)
        intact = self._comments_intact(reply)
        text = self._without(reply, found.unknown) if found.unknown else reply
        warnings = []
        if found.missing:
            warnings.append(f"Não voltou na tradução: {self._cite(found.missing)}.")
        if found.repeated:
            warnings.append(f"Aparece mais vezes que no original: {self._cite(found.repeated)}.")
        if count := len(found.unknown):
            what = "1 marcador" if count == 1 else f"{count} marcadores"
            verb = "alterou ou inventou"
            warnings.append(f"A IA {verb} {what}, que foi retirado da tradução.")
            if count > 1:
                warnings[-1] = f"A IA {verb} {what}, que foram retirados da tradução."
        return Review(self.outgoing.restore(text), text, tuple(warnings), intact)

    def out_of_order(self, masked: str) -> tuple[str, ...]:
        """Trechos e números que voltaram em outra ordem, para citar num aviso.

        Só compara o que se confunde: código com código, link com link, número com número. A outra
        língua pode pedir a troca; quem lê decide.
        """
        found = []
        for group, items in _sequences(self.text).items():
            back = _sequences(masked).get(group, [])
            common = Counter(items) & Counter(back)
            before, after = _only(items, common), _only(back, common)
            moved = [old for old, new in zip(before, after, strict=True) if old != new]
            found += [self._name(i) if MARK.fullmatch(i) else i for i in dict.fromkeys(moved)]
        return tuple(found)

    def _comments_intact(self, reply: str) -> bool:
        if not self.comments:
            return True
        sent = Counter(mark for mark in MARK.findall(self.text) if mark in self.code)
        back = Counter(mark for mark in MARK.findall(reply) if mark in self.code)
        if sent != back:
            return False
        cursor = 0
        for fragment in self.comments:
            marks = [mark for mark in MARK.findall(fragment) if mark in self.code]
            first, end = -1, cursor
            for mark in marks:
                at = reply.find(mark, end)
                if at < 0:
                    return False
                first, end = (at if first < 0 else first), at + len(mark)
            # O corte entre pedaços pode cair num comentário: aí o bloco vai até a ponta.
            if not marks or not fragment.startswith(marks[0]):
                first = 0
            if not marks or not fragment.endswith(marks[-1]):
                end = len(reply)
            if not check_comments(fragment, reply[first:end], self.code):
                return False
            cursor = end
        return True

    def _without(self, reply: str, unknown: tuple[str, ...]) -> str:
        """Retira só fora dos marcadores certos: um alterado pode ser parte do nome de outro."""
        wrong = re.compile("|".join(map(re.escape, sorted(unknown, key=len, reverse=True))))
        pieces, last = [], 0
        for match in MARK.finditer(reply):
            if match[0] in self.outgoing.text:
                pieces += (wrong.sub("", reply[last : match.start()]), match[0])
                last = match.end()
        return "".join((*pieces, wrong.sub("", reply[last:])))

    def _cite(self, marks: tuple[str, ...]) -> str:
        names = [self._name(mark) for mark in marks[:_LISTED]]
        if len(marks) > _LISTED:
            names.append(f"e mais {len(marks) - _LISTED}")
        return ", ".join(names)

    def _name(self, mark: str) -> str:
        """O trecho, encurtado; segredo e dado pessoal só pelo tipo, para não se espalharem."""
        kind = mark[2:].partition("-")[0]
        if kind not in KINDS:
            return f"um dado mascarado ({kind.lower()})"
        value = " ".join(self.outgoing.restore(mark).split())
        return f"“{value if len(value) <= _SHOWN else value[:_SHOWN] + '…'}”"


def _joined(text: str, lines: list[Span]) -> list[Span]:
    """Une linhas seguidas: assim a quebra entre elas também fica protegida."""
    joined: list[Span] = []
    for line in lines:
        if joined and re.fullmatch(r"[^\S\n]*\n[^\S\n]*", text[joined[-1].end : line.start]):
            line = replace(joined.pop(), end=line.end)
        joined.append(line)
    return joined


def split(
    text: str,
    limit: int,
    *,
    comments: bool = False,
    personal: bool = True,
    lines: Sequence[Span] = (),
) -> list[Part]:
    """Protege o texto inteiro e só depois divide, sem cortar nenhum marcador.

    ``lines`` são linhas a proteger inteiras, como as de ``loose_code``.
    """
    spans = [*technical_spans(text, comments=comments), *_joined(text, list(lines))]
    outgoing = protect(text, personal=personal, extra=spans)
    regions, code = _regions(text, outgoing, spans) if comments else ([], frozenset())
    parts, start = [], 0
    for item in outgoing.parts(limit):
        body = item.text.strip()
        at = item.text.find(body)
        lead, trail = item.text[:at], item.text[at + len(body) :]
        first, last = start + at, start + at + len(body)
        shown = [
            outgoing.text[max(a, first) : min(b, last)].strip()
            for a, b in regions
            if a < last and b > first
        ]
        source = item.restore(item.text)
        parts.append(Part(source, item, lead, trail, tuple(filter(None, shown)), code))
        start += len(item.text)
    return parts


def _regions(
    text: str, outgoing: Outgoing, spans: list[Span]
) -> tuple[list[tuple[int, int]], frozenset[str]]:
    """Onde ficaram, no texto com marcadores, os blocos de código, e quais marcadores são deles."""
    fences = _fences(text)
    blocks = [span for span in spans if span.kind == BLOCK]
    starts = [span.start for span in blocks]
    regions, code = [], set()
    shift = 0  # quanto a posição no original está à frente
    index = 0
    opened = -1
    for match in MARK.finditer(outgoing.text):
        value = outgoing.restore(match[0])
        if value == match[0]:
            continue  # já estava escrito assim no texto
        start = match.start() + shift
        shift += len(value) - len(match[0])
        end = match.end() + shift
        while index < len(fences) and fences[index].end <= start:
            index += 1
        if index == len(fences) or end <= fences[index].start:
            continue
        if opened < 0:
            opened = match.start()
        # Um segredo pode ter engolido um pedaço de código: vale a posição, não o tipo do marcador.
        near = bisect_left(starts, end) - 1
        if near >= 0 and blocks[near].end > start:
            code.add(match[0])
        if end >= fences[index].end:
            regions.append((opened, match.end()))
            opened = -1
            index += 1
    if opened >= 0:
        regions.append((opened, len(outgoing.text)))
    return regions, frozenset(code)


# -- números -------------------------------------------------------------------
_NUMBER = re.compile(r"(?:(?<!\S)[-\u2212+])?\d+(?:[.,:/]\d+)*(?:[ \u00a0]?%)?")


def number_changes(source: str, target: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Números que sumiram e que apareceram, fora dos marcadores. A troca de lugar não é vista."""
    before, after = _numbers(source), _numbers(target)
    return tuple((before - after).elements()), tuple((after - before).elements())


def _numbers(text: str) -> Counter[str]:
    return Counter(_sequence_of_numbers(text))


def _sequence_of_numbers(text: str) -> list[str]:
    found = _NUMBER.findall(MARK.sub(" ", text))
    return [re.sub(r"[ \u00a0]", "", number) for number in found]


# -- ordem ---------------------------------------------------------------------
_CODE_LIKE = ("CODIGO", "CAMINHO", "VARIAVEL", "OPCAO")


def _sequences(text: str) -> dict[str, list[str]]:
    """O que pode ser trocado entre si, na ordem em que aparece."""
    groups = {"numero": _sequence_of_numbers(text)}
    for mark in MARK.findall(text):
        kind = mark[2:].partition("-")[0]
        groups.setdefault("codigo" if kind in _CODE_LIKE else kind, []).append(mark)
    return groups


def _only(items: list[str], allowed: Counter[str]) -> list[str]:
    """Tira o que sobrou ou faltou de um lado: isso já tem aviso próprio."""
    left = Counter(allowed)
    kept = []
    for item in items:
        if left[item] > 0:
            left[item] -= 1
            kept.append(item)
    return kept
