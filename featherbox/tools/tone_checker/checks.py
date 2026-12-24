"""Confere, no computador, o que a IA citou e o que ela mudou. Só biblioteca padrão e o kit.

A comparação reconhece formatos e listas fixas de palavras, não significados: sem aviso não quer
dizer que nada mudou.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator

from featherbox_kit.quotes import unsupported_numbers

_CLASSES = ('"“”„‟«»', "'‘’‚‛`´", "-–—―‒‐‑")
_ELLIPSIS = r"(?:…|\.{3})"
_GAP = re.compile(rf"\s*[\[(]?{_ELLIPSIS}[\])]?\s*")
_EDGES = " \t\r\n\"“”„‟«»'‘’‚‛`´"
_CLUSTER = re.compile(r"\s+|…|\.{3}|.[\u0300-\u036f]*", re.DOTALL)
_BEFORE = re.compile(r"\b(?:n[ãa]o|nem|nunca|jamais|sem)\s+[\"“'‘]?$", re.IGNORECASE)
_QUOTED = re.compile(
    r"“([^“”\n]{1,400})”|\"([^\"\n]{1,400})\"|«([^«»\n]{1,400})»|‘([^‘’\n]{2,400})’(?!\w)"
    r"|(?<!\w)'([^'\n]{2,400})'(?!\w)"
)
MIN_PIECE = 3  # letras e números de cada lado das reticências


# -- citação -------------------------------------------------------------------
def find_excerpt(message: str, quote: str) -> str | None:
    """O trecho como está em ``message``, ou None se ele não existir lá.

    Tolera espaço, maiúscula, desenho das aspas e do travessão. Com reticências no meio, cada parte
    precisa existir, na ordem. A negação logo antes entra no trecho, para não inverter o sentido.
    """
    quote = quote.strip(_EDGES)
    if not quote:
        return None
    if span := _find(message, quote, 0):
        return message[slice(*span)]
    pieces = [piece.strip(_EDGES) for piece in _GAP.split(quote)]
    pieces = [piece for piece in pieces if piece]
    if not pieces or len(pieces) > 1 and any(_solid(piece) < MIN_PIECE for piece in pieces):
        return None
    found, position = [], 0
    for piece in pieces:
        span = _find(message, piece, position)
        if span is None:
            return None
        found.append(message[slice(*span)])
        position = span[1]
    return " […] ".join(found)


def unquote_missing(message: str, text: str) -> str:
    """Tira as aspas do que o texto da IA cita e não está em ``message``, e diz isso."""

    def replace(match: re.Match[str]) -> str:
        quote = next(filter(None, match.groups()))
        if find_excerpt(message, quote):
            return match[0]
        return f"{quote} (não está na sua mensagem)"

    return _QUOTED.sub(replace, text)


def _solid(text: str) -> int:
    return sum(map(str.isalnum, text))


def _find(message: str, quote: str, start: int) -> tuple[int, int] | None:
    pattern = "".join(map(_loose, _CLUSTER.findall(unicodedata.normalize("NFC", quote))))
    # Nem palavra nem número cortado ao meio: "500" não é citação de "1.500".
    if quote[0].isalnum():
        pattern = r"(?<!\w)(?<!\d[.,:/])" + pattern
    if quote[-1].isalnum():
        pattern += r"(?![\w\u0300-\u036f])(?![.,:/]\d)"
    match = re.compile(pattern, re.IGNORECASE).search(message, start)
    if match is None:
        return None
    negation = _BEFORE.search(message, max(start, match.start() - 12), match.start())
    return (negation or match).start(), match.end()


def _loose(cluster: str) -> str:
    if cluster.isspace():
        return r"\s+"
    if cluster in ("…", "..."):
        return _ELLIPSIS
    for group in _CLASSES:
        if cluster in group:
            return f"[{re.escape(group)}]"
    apart = unicodedata.normalize("NFD", cluster)
    if apart == cluster:
        return re.escape(cluster)
    return f"(?:{re.escape(cluster)}|{re.escape(apart)})"


# -- o que a reescrita mudou ---------------------------------------------------
_LINK = re.compile(
    r"(?i)(?:https?://|ftp://|www\.|mailto:)[^\s<>\"“”]+"
    r"|[\w.+%-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){1,8}|(?<!\w)@\w[\w.]+"
    r"|\b[\w-]{1,63}(?:\.[\w-]{1,63}){0,8}\.(?:com|br|net|org|gov|edu|io|app|dev|me|ai|pdf|docx?|xlsx?|pptx?|csv"
    r"|txt|zip|png|jpe?g)\b(?:/[^\s<>\"“”]*)?"
)
_WEEKDAYS = {
    "segunda": "segunda(?:-feira)?",
    "terça": "ter[çc]a(?:-feira)?",
    "quarta": "quarta(?:-feira)?",
    "quinta": "quinta(?:-feira)?",
    "sexta": "sexta(?:-feira)?",
    "sábado": "s[áa]bado",
    "domingo": "domingo",
}
_MONTHS = {
    name: rf"{name}|{name[:3]}(?=/\d)|(?<=\d/){name[:3]}"
    for name in (
        "janeiro fevereiro abril maio junho julho agosto setembro outubro novembro dezembro"
    ).split()
}
_POLITE = re.compile(  # saudação e cortesia: não são data, condição nem negação
    r"\b(?:bo[am]|[óo]tim[oa]|excelente)\s+(?:dia|tarde|noite|semana|fim de semana|final de semana|"
    + "|".join(_WEEKDAYS.values())
    + r")\b|\bse (?:n[ãa]o for|n[ãa]o se importar|puder\w*|poss[íi]vel|der|quiser\w*|preferir\w*)\b"
    r"|\bcaso (?:possa|prefira|queira)\w*|\bsem problemas?\b|\bn[ãa]o é\?"
)
_TIMES = {
    **_WEEKDAYS,
    **_MONTHS,
    "março": r"março|(?<=\bde )marco|(?<=\bem )marco|mar(?=/\d)|(?<=\d/)mar",
    "hoje": "hoje",
    "ontem": "ontem",
    "anteontem": "anteontem|antes de ontem",
    "amanhã": r"(?<!depois de )amanh[ãa]",
    "depois de amanhã": "depois de amanh[ãa]",
    "manhã": r"(?:de|da|pela) manh[ãa]",
    "tarde": r"(?:à|a|de|da|pela) tarde",
    "noite": r"(?:à|a|de|da|pela) noite",
    "meio-dia": "meio[- ]dia",
    "meia-noite": "meia[- ]noite",
    "semana que vem": "semana que vem|pr[óo]xima semana",
    "semana passada": "semana passada|[úu]ltima semana",
    "mês que vem": "m[êe]s que vem|pr[óo]ximo m[êe]s",
    "mês passado": "m[êe]s passado|[úu]ltimo m[êe]s",
    "fim do mês": "(?:fim|final) do m[êe]s",
    "dias úteis": "dias? [úu]t(?:il|eis)",
}
_WHEN = r"(?:o |a |as |às |ao |dia |de )*(?:\d\w*|" + "|".join(_TIMES.values()) + ")"
_TERMS = {
    "até (prazo)": rf"at[ée] {_WHEN}",
    "antes de": "antes d[aeo]s?",
    "depois de": r"(?:depois|ap[óo]s) (?:d[aeo]s? )?(?!amanh)\w+",
    "a partir de": "a partir d[aeo]",
    "se / caso": r"(?:(?<![^\n])|(?<=[.,;:!?(] )|(?<=\be )|(?<=\bmas )|(?<=\bs[óo] ))(?:se|caso)"
    r"|se (?:eu|voc[êe]s?|el[ea]s?|a gente|n[óo]s|for|houver|tiver|inclu[ií]\w*)",
    "exceto": "exceto|salvo|a n[ãa]o ser",
    "desde que": "desde que|contanto que",
    "a menos que": "a menos que",
    "somente": "somente|exclusivamente",
    "mínimo": r"m[íi]nim[oa]",
    "máximo": r"m[áa]xim[oa]",
    "maior": "maior(?:es)?",
    "menor": "menor(?:es)?",
    "por dia": "(?:por|ao) dia|di[áa]ri[oa]s?",
    "por mês": "(?:por|ao) m[êe]s|mensa(?:l|is)",
    "por ano": "(?:por|ao) ano|anua(?:l|is)",
    "por minha conta": "por (?:minha|nossa) conta",
    "por sua conta": "por (?:sua|tua) conta",
    "metade": "metade",
    "dobro": "dobro",
    "multa": "multas?",
    "juros": "juros",
    "desconto": "descontos?",
    "reembolso": r"reembols\w+|estorn\w+",
    "garantia": r"garant\w+",
    "contrato": r"contrat\w+",
    "cláusula": r"cl[áa]usulas?",
    "prazo": "prazos?",
    "rescisão": r"rescis\w+|rescind\w+",
    "cancelamento": r"cancel\w+",
    "processo": r"process(?:o|os|ar|arei|amos|aremos|ando)",
    "justiça": r"judicia\w+|justi[çc]a|procon",
    "advogado": r"advogad\w+",
    "promessa": r"promet[eo]\w*|promessas?|compromet\w+|compromissos?",
    "gratuito": r"gr[áa]tis|gratuit\w+",
    "obrigatório": r"obrigat[óo]ri\w+",
    "proibição": r"pro[ií]b\w+",
    "autorização": r"autoriz\w+",
    "demissão": r"demiss\w+|demit\w+",
    "pagamento": r"pag(?:o|a|os|as|ar|amentos?|amos|uei|ou|aram|arei|aremos|ue|uem|ando)",
    "sigilo": r"sigilos?\w*|confidencia\w+",
}
_UNITS = {
    "minutos": r"min(?:utos?)?",
    "dias": "dias?",
    "semanas": "semanas?",
    "quinzenas": "quinzenas?",
    "meses": "m[êe]s(?:es)?",
    "anos": "anos?",
    "parcelas": "parcelas?|vezes|x",
    "reais": "reais|real",
    "dólares": "d[óo]lar(?:es)?",
    "euros": "euros?",
    "%": "%|por cento",
    "mil": "mil",
    "milhões": "milh(?:ão|ao|ões|oes)",
    "kg": "kg|quilos?",
    "km": r"km|quil[ôo]metros?",
}
_SYMBOLS = {"reais": r"(?<![\w])r\$", "dólares": r"us\$", "euros": "€"}
_SMALL = {  # "um" e "uma" ficam de fora: quase sempre são artigos
    "zero": 0,
    "dois": 2,
    "duas": 2,
    "três": 3,
    "tres": 3,
    "quatro": 4,
    "cinco": 5,
    "seis": 6,
    "sete": 7,
    "oito": 8,
    "nove": 9,
    "dez": 10,
    "onze": 11,
    "doze": 12,
    "treze": 13,
    "quatorze": 14,
    "catorze": 14,
    "quinze": 15,
    "dezesseis": 16,
    "dezessete": 17,
    "dezoito": 18,
    "dezenove": 19,
}
_TENS = {
    "vinte": 20,
    "trinta": 30,
    "quarenta": 40,
    "cinquenta": 50,
    "sessenta": 60,
    "setenta": 70,
    "oitenta": 80,
    "noventa": 90,
}
_SPELLED = re.compile(
    rf"\b(?:({'|'.join(_TENS)})(?: e (um|uma|{'|'.join(_SMALL)}))?|({'|'.join(_SMALL)}))\b"
)
_ROUND = re.compile(r"(?<!\d )(?<!\w)(cem|mil)\b(?! vezes)")  # "mil vezes" é força de expressão
_HOUR = re.compile(r"(\d)\s?(?:h|hs|hrs?|horas?)(?!\w)")
_WORD = re.compile(r"[\w\u0300-\u036f]+")
_CLAUSE = re.compile(r"[.,;:!?\n()]+")
_NOT = frozenset("nao nem nunca jamais sem tampouco".split())
_NOBODY = frozenset("ninguem nenhum nenhuma".split())  # com outra negação, não conta de novo
_AUXILIARIES = frozenset(
    "vamos posso pode podem podemos devo deve devem quero quer querem precisa preciso tenho temos "
    "mais ainda para essa esse isso esta este isto estou estao estamos fosse seria sera como "
    "voce voces nosso nossa minha meus muito nada".split()
)
_TITLES = re.compile(r"(?:^|\W)(?:sr|sra|srta|dr|dra|prof|profa|eng)\.$", re.IGNORECASE)
_NAME = re.compile(r"[^\W\d_][\w\u0300-\u036f]+")
_NOT_NAMES = frozenset(
    "oi ola bom boa sim nao entao bem enfim obrigado obrigada valeu certo ok beleza opa ei hey "
    "abraco abracos abs att atte beijo beijos grato grata por ah poxa nossa gente pessoal galera "
    "time equipe amigo amiga cara mano hoje amanha ontem agora assim porem contudo dito inclusive "
    "alias desculpe desculpa perfeito entendi entendo tudo claro depois primeiro antes fala segue "
    "saudacoes cumprimentos cliente senhor senhora senhores senhoras sr sra srta dr dra prof voce "
    "voces prezado prezada prezados prezadas caro cara caros caras colega colegas whatsapp "
    "tchau aqui alo combinado otimo otima".split()
)
COPIED_WORDS = 8


def rewrite_alerts(before: str, after: str) -> tuple[str, ...]:
    """O que a reescrita ``after`` tirou, trouxe ou mudou em relação a ``before``."""
    old, new = _Facts(before), _Facts(after)
    alerts = [
        _difference("Link, e-mail ou arquivo", old.links, new.links),
        _difference(
            "Número",
            unsupported_numbers(old.numbers, new.numbers),
            unsupported_numbers(new.numbers, old.numbers),
        ),
    ]
    if alerts[1] is None and _order(old.numbers) != _order(new.numbers):
        alerts.append("Os números mudaram de ordem. Confira se cada um continua com o seu item.")
    alerts += (
        _difference("Unidade ou moeda", old.units, new.units),
        _difference("Data ou horário", old.found(_TIMES), new.found(_TIMES)),
        _difference("Nome", *_names(before, after)),
        _negations(old.words, new.words),
        _difference("Condição ou compromisso", old.found(_TERMS), new.found(_TERMS)),
        _size(len(_WORD.findall(before)), len(_WORD.findall(after))),
    )
    return tuple(filter(None, alerts))


def copied_from_style(after: str, style: str, before: str) -> str | None:
    """Alerta se a reescrita repete uma sequência do estilo que não está na mensagem."""
    known = set(_runs(before))
    own = {run for run in _runs(style) if run not in known}
    for run in _runs(after):
        if run in own:
            return f"A reescrita copiou um trecho das suas amostras de estilo: {' '.join(run)}…"
    return None


class _Facts:
    def __init__(self, text: str) -> None:
        self.links = [link.rstrip(".,;:!?)") for link in _LINK.findall(text)]
        lowered = _LINK.sub(" ", unicodedata.normalize("NFC", text)).lower()
        self.words = _POLITE.sub(" ", re.sub(r"[^\S\n]+", " ", lowered))
        spelled = _SPELLED.sub(_digits, self.words)
        spelled = _ROUND.sub(lambda m: "100" if m[1] == "cem" else "1000", spelled)
        self.numbers = _HOUR.sub(r"\1h00", spelled)
        self.units = [
            name
            for name, pattern in _UNITS.items()
            if re.search(rf"(?:\d|\bum|\buma)\s?(?:{pattern})(?!\w)", spelled)
            or name in _SYMBOLS
            and re.search(_SYMBOLS[name], spelled)
        ]

    def found(self, table: dict[str, str]) -> list[str]:
        return [
            name
            for name, pattern in table.items()
            if re.search(rf"(?<!\w)(?:{pattern})(?!\w)", self.words)
        ]


def _digits(match: re.Match[str]) -> str:
    tens, unit, small = match.groups()
    if small:
        return str(_SMALL[small])
    return str(_TENS[tens] + (_SMALL.get(unit, 1) if unit else 0))


def _difference(label: str, old: object, new: object) -> str | None:
    """``old`` e ``new`` podem trazer itens em comum: só a diferença aparece."""
    old, new = list(dict.fromkeys(old)), list(dict.fromkeys(new))
    parts = []
    for verb, values, others in (("saiu", old, new), ("entrou", new, old)):
        if left := [value for value in values if value not in others]:
            shown = ", ".join(re.sub(r"(?<=\d)h00$", "h", value)[:80] for value in left[:5])
            parts.append(f"{verb} {shown}" + (f" e mais {len(left) - 5}" if len(left) > 5 else ""))
    return f"{label}: {'; '.join(parts)}." if parts else None


def _order(text: str) -> list[str]:
    """Os números na ordem em que aparecem, com 1.500,00 igual a 1500 e 15:00 igual a 15h00."""
    values = []
    for written in re.findall(r"\d+(?:[.,:/h]\d+)*", text):
        plain = re.sub(r"\.(?=\d{3}(?!\d))", "", written.replace(":", "h"))
        values.append(re.sub(r",0+$", "", plain).lstrip("0"))
    return list(dict.fromkeys(values))


def _size(before: int, after: int) -> str | None:
    if before >= 40 and after < before / 2:
        return "A reescrita ficou bem mais curta. Confira se nada importante saiu."
    if after > before * 1.8 + 15:
        return "A reescrita ficou bem mais longa. Confira se nada foi acrescentado."
    return None


def _runs(text: str) -> Iterator[tuple[str, ...]]:
    words = _WORD.findall(_fold(text))
    return zip(*(words[start:] for start in range(COPIED_WORDS)), strict=False)


def _fold(text: str) -> str:
    apart = unicodedata.normalize("NFD", text.casefold())
    return "".join(char for char in apart if not unicodedata.combining(char))


# -- palavras ------------------------------------------------------------------
_EMPTY = frozenset(  # artigos, preposições, ligações, verbos de apoio e cortesia
    "a o as os um uma uns umas de da do das dos em na no nas nos num numa por pela pelo pelas "
    "pelos para pra pro com ao aos e ou mas que se como quando porque pois entao ja la ai aqui "
    "isso isto esse essa esses essas este esta estes estas aquele aquela aquilo voce voces "
    "me te lhe lhes ser sao foi era sera estar esta estao estou ta tem ter tenho "
    "ha vai vou vao ir oi ola bom boa dia tarde noite obrigado obrigada favor puder poderia pode "
    "podem consegue conseguem".split()
)


def content_words(before: str, after: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Palavras de conteúdo que só há em ``before`` e as que só há em ``after``, na ordem.

    É uma lista neutra: mudar palavras é o esperado numa reescrita. Serve para achar a troca que
    nenhuma regra reconhece, como cor, lugar, pessoa ou produto.
    """
    old, new = _content(before), _content(after)
    return (
        tuple(word for key, word in old.items() if key not in new),
        tuple(word for key, word in new.items() if key not in old),
    )


def _content(text: str) -> dict[str, str]:
    words: dict[str, str] = {}
    for word in _WORD.findall(_LINK.sub(" ", text)):
        key = _fold(word)
        if key not in _EMPTY and not key.isdigit():
            words.setdefault(key, word.lower() if word.isupper() and len(word) > 4 else word)
    return words


# -- negação -------------------------------------------------------------------
def _negations(before: str, after: str) -> str | None:
    old_count, denied, plain = _denied(before)
    new_count, new_denied, new_plain = _denied(after)
    if old_count != new_count:
        verb = "tirou" if new_count < old_count else "acrescentou"
        return f"A reescrita {verb} negação (“não”, “sem”, “nunca”…). Confira o sentido."
    swapped = (denied - plain) & (new_plain - new_denied)
    swapped |= (new_denied - new_plain) & (plain - denied)
    if swapped:
        return f"A negação mudou de lugar: {', '.join(sorted(swapped)[:5])}. Confira o sentido."
    return None


def _denied(text: str) -> tuple[int, set[str], set[str]]:
    """Quantas negações há, as palavras negadas e as que aparecem sem negação."""
    count, denied, plain = 0, set(), set()
    for clause in _CLAUSE.split(_fold(text)):
        distance = None  # palavras desde a última negação ainda sem alvo
        negated = False
        for word in _WORD.findall(clause):
            if word in _NOT:
                count, distance, negated = count + 1, 0, True
            elif word in _NOBODY:
                count, negated = count + (not negated), True
            elif len(word) >= 4 and word not in _AUXILIARIES:
                (plain if distance is None or distance > 3 else denied).add(word)
                distance = None
            elif distance is not None:
                distance += 1
    return count, denied, plain


# -- nomes ---------------------------------------------------------------------
def _names(before: str, after: str) -> tuple[list[str], list[str]]:
    old_words, new_words = (set(_WORD.findall(_fold(text))) for text in (before, after))
    gone = [name for name in _proper(before) if _fold(name) not in new_words and _titled(name)]
    came = [name for name in _proper(after) if _fold(name) not in old_words]
    return gone, came


def _titled(word: str) -> bool:
    return word != word.upper()  # em maiúsculas, a mensagem pode só estar gritando


def _proper(text: str) -> Iterator[str]:
    """Palavras com cara de nome. No começo da frase, só chamamento ("Ana, ...") e assinatura."""
    text = unicodedata.normalize("NFC", _LINK.sub(" ", text))
    for match in _NAME.finditer(text):
        word = match[0]
        folded = _fold(word)
        if text[match.end() : match.end() + 1] == "$":  # US$
            continue
        if not word[0].isupper() or folded in _NOT_NAMES or folded.endswith("mente"):
            continue
        if any(re.fullmatch(pattern, word.lower()) for pattern in _TIMES.values()):
            continue
        line = text[text.rfind("\n", 0, match.start()) + 1 : match.start()].rstrip(" \t")
        inside = line and (line[-1].isalnum() or line[-1] in ",;(&/") or _TITLES.search(line)
        rest = text[match.end() :].split("\n", 1)[0].strip()
        called = rest.startswith(",") or not line and not rest.strip(".!")
        if (
            inside or called and not folded.endswith(("ado", "ada", "ido", "ida"))
        ):  # "Atrasado, ..."
            yield word
