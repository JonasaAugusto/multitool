"""O que sai do computador numa consulta à IA: máscara reversível e prévia (biblioteca padrão).

Uso típico: ``protect`` no texto inteiro, antes de dividir ou cortar; mensagens montadas com
``Outgoing.text``; ``sending`` com essas mesmas mensagens, para mostrar ao usuário; depois do envio,
``check`` e ``restore`` na resposta.

A máscara reconhece formatos, não significados. Ficam de fora, entre outros: nomes de pessoas,
endereços por extenso, datas de nascimento, RG, CNH, passaporte, conta bancária, telefone de outro
país ou de 8 dígitos sem DDD, CEP sem hífen e sem a palavra "CEP", número escrito por extenso ou
partido em linhas, e-mail disfarçado ("ana arroba...") e as senhas que ``secret_spans`` não acha.
Por isso, mostre sempre a prévia.
"""

from __future__ import annotations

import re
import secrets
from collections import Counter, deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .ai_cost import estimate_tokens
from .chunks import split_text
from .sensitive import merge_spans, secret_spans, without_invisible


@dataclass(frozen=True)
class Span:
    """Trecho a mascarar. ``kind`` aparece no marcador: maiúsculas sem acento, números e "_"."""

    start: int
    end: int
    kind: str


# -- dados pessoais ------------------------------------------------------------
_GAP = r"[ \u00a0]?[.\-\u2010-\u2015/ \u00a0]?[ \u00a0]?"  # separadores que as pessoas digitam
_DDD = (
    r"(?:1[1-9]|2[12478]|3[1-578]|4[1-9]|5[1345]|6[1-9]|7[134579]|8[1-9]|9[1-9])"  # os que existem
)
_DOMAIN = re.compile(
    r"(?:@|\uff20|%40)(?:[\w-]{1,63}\.){1,20}(?:xn--[\w-]{1,59}|[^\W\d_]{2,63})", re.IGNORECASE
)
_LOCAL = re.compile(r"[\w.+%'-]")


def _digits(text: str) -> str:
    return "".join(char for char in text if char.isalnum()).upper()


def _check_digits(value: str, weights: tuple[int, ...]) -> bool:
    """Confere os dois dígitos de CPF e CNPJ; a letra do CNPJ novo vale o código dela menos 48."""
    if len(set(value)) == 1:
        return False
    numbers = [ord(char) - 48 if char.isascii() else int(char) for char in value]
    for size in (len(value) - 2, len(value) - 1):
        total = sum(
            number * weight for number, weight in zip(numbers[:size], weights[-size:], strict=True)
        )
        if numbers[size] != (11 - total % 11) % 11 % 10:
            return False
    return True


def _is_cpf(found: str) -> bool:
    return bool(re.fullmatch(r"\d{3}\.\d{3}\.\d{3}\D{1,3}\d{2}|\d{9}-\d{2}", found)) or (
        _check_digits(_digits(found), tuple(range(11, 1, -1)))
    )


def _is_cnpj(found: str) -> bool:
    if re.fullmatch(r"\w{2}\.\w{3}\.\w{3}/\w{4}\D\d{2}", found):
        return any(char.isdigit() for char in found[:-3])
    if " " in found and re.search("[A-Za-z]", found):
        return False  # palavras seguidas de um número
    return _check_digits(_digits(found), (6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2))


def _is_card(found: str) -> bool:
    numbers = [int(char) for char in found if char.isdigit()]
    if len(set(numbers)) == 1 or (len(numbers) == 14 and numbers[0] != 3):
        return False
    doubled = sum(sum(divmod(number * 2, 10)) for number in numbers[-2::-2])
    return (sum(numbers[-1::-2]) + doubled) % 10 == 0


def _is_pix_code(found: str) -> bool:
    return "br.gov.bcb.pix" in found.lower()


# A busca olha à frente sem consumir: um número recusado não esconde o que começa dentro dele.
_PERSONAL: list[tuple[str, re.Pattern[str], Callable[[str], bool] | None]] = [
    (kind, re.compile(pattern), check)
    for kind, pattern, check in (
        ("PIX", r"(?=(000201[^\r\n]{10,600}?6304[0-9A-Fa-f]{4}))", _is_pix_code),
        (  # chave aleatória do Pix: um UUID da versão 4
            "PIX",
            r"(?i)(?<![0-9a-f])(?=([0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}"
            r"-[0-9a-f]{12})(?![0-9a-f]))",
            None,
        ),
        (  # de outra versão, só com a palavra por perto
            "PIX",
            r"(?i)(?<=pix)(?=[^\r\n]{0,30}?(?<![0-9a-f])([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})"
            r"(?![0-9a-f]))",
            None,
        ),
        (
            "CNPJ",
            rf"(?<![^\W_])(?=([0-9A-Za-z]{{2}}{_GAP}[0-9A-Za-z]{{3}}{_GAP}[0-9A-Za-z]{{3}}{_GAP}"
            rf"[0-9A-Za-z]{{4}}{_GAP}\d{{2}})(?!\d))",
            _is_cnpj,
        ),
        ("CPF", rf"(?<!\d)(?=(\d{{3}}{_GAP}\d{{3}}{_GAP}\d{{3}}{_GAP}\d{{2}})(?!\d))", _is_cpf),
        (
            "CARTAO",
            r"(?<!\d)(?=(\d{4}([ .-]?)\d{4}\2\d{4}\2\d{1,4}(?:\2\d{1,3})?|\d{4}([ -])\d{6}\3\d{4,5}"
            r"|\d{13,19})(?!\d))",
            _is_card,
        ),
        (
            "TELEFONE",
            rf"(?<!\d)(?=((?:\+?55{_GAP})?(?:\(0?{_DDD}\)|0?{_DDD}){_GAP}"
            rf"(?:9{_GAP}\d{{4}}|[2-5]\d{{3}}){_GAP}\d{{4}})(?!\d))",
            None,
        ),
        ("TELEFONE", r"(?<!\d)(?=(9[ .]?\d{4}-\d{4})(?!\d))", None),
        ("CEP", r"(?<!\d)(?<!\d[.-])(?=(\d{2}\.?\d{3}-\d{3})(?![\d-]))", None),
        ("CEP", r"(?i)(?<=cep)(?=\D{0,5}?(\d{2}\.?\d{3}[ -]?\d{3})(?!\d))", None),
    )
]


def personal_spans(text: str) -> list[Span]:
    """E-mail, CPF, CNPJ, telefone, CEP, cartão e chave Pix, em ordem e sem cruzamento.

    Só formatos brasileiros; o que não é reconhecido está na descrição do módulo.
    """
    spans = _personal(text)
    clean, positions = without_invisible(text)
    if len(clean) < len(text) and positions:
        spans += [(positions[a], positions[b - 1] + 1, kind) for a, b, kind in _personal(clean)]
    return [Span(*span) for span in merge_spans(spans)]


def _personal(text: str) -> list[tuple[int, int, str]]:
    spans = list(_emails(text))
    for kind, pattern, check in _PERSONAL:
        for match in pattern.finditer(text):
            if check is None or check(match[1]):
                spans.append((*match.span(1), kind))
    return spans


def _emails(text: str) -> list[tuple[int, int, str]]:
    spans = []
    last = 0
    for match in _DOMAIN.finditer(text):
        start = match.start()
        while start > last and _LOCAL.match(text[start - 1]):
            start -= 1
        if text[start - 1 : start] == "\\" and text[start] in "nrt":
            start += 1  # "\nana@..." num texto em JSON: o "n" é da quebra de linha
        while start < match.start() and text[start] in ".'":
            start += 1
        if start < match.start():
            spans.append((start, match.end(), "EMAIL"))
        last = match.end()
    return spans


# -- máscara -------------------------------------------------------------------
_KIND = re.compile(r"[A-Z][A-Z0-9_]{0,30}")
_MARKER = re.compile(r"\[\[[A-Z][A-Z0-9_]{0,30}-[0-9a-f]{4,32}-[0-9]{1,9}\]\]")
_ACCENT = "\u0301"  # split_text nunca separa um acento da letra
_recent: deque[str] = deque(maxlen=1000)  # dois textos no mesmo pedido não repetem o marcador


@dataclass(frozen=True)
class Integrity:
    """Marcadores que não voltaram como foram. Nenhum campo traz o valor original."""

    missing: tuple[str, ...] = ()  # voltou menos vezes do que foi
    repeated: tuple[str, ...] = ()  # voltou mais vezes
    unknown: tuple[str, ...] = ()  # alterado ou inventado: não vira valor nenhum

    @property
    def ok(self) -> bool:
        return not (self.missing or self.repeated or self.unknown)


@dataclass(frozen=True)
class Outgoing:
    """Texto pronto para enviar e o caminho de volta. Crie com ``protect``."""

    text: str
    counts: Mapping[str, int]  # trechos mascarados por tipo, contando as repetições
    _values: Mapping[str, str] = field(default_factory=dict, repr=False)
    _nonce: str = ""

    def restore(self, reply: str) -> str:
        """Troca cada marcador intacto pelo valor; um alterado fica como veio (veja ``check``).

        Um valor pode ter aspas ou quebras de linha: em resposta JSON, leia antes o JSON e use
        ``restore_data``.
        """
        return _MARKER.sub(lambda match: self._values.get(match[0], match[0]), reply)

    def restore_data(self, data: Any) -> Any:
        """``restore`` em cada texto de um JSON já lido, inclusive nas chaves dos dicionários.

        Se duas chaves ficariam iguais, a segunda mantém o marcador, para nada se perder.
        """
        if isinstance(data, str):
            return self.restore(data)
        if isinstance(data, list):
            return [self.restore_data(item) for item in data]
        if not isinstance(data, dict):
            return data
        restored: dict[Any, Any] = {}
        for key, value in data.items():
            name = self.restore(key) if isinstance(key, str) else key
            if name != key and (name in restored or name in data):
                name = key
            restored[name] = self.restore_data(value)
        return restored

    def check(self, reply: str) -> Integrity:
        """Confere se cada marcador voltou igual e o mesmo número de vezes.

        Com mais de um texto no pedido, restaure os outros antes: ``a.check(b.restore(reply))``.
        """
        sent = Counter(self._own(self.text))
        back = Counter(self._own(reply))
        rest = _MARKER.sub(lambda match: "\n" if match[0] in self._values else match[0], reply)
        unknown = [mark for mark in _MARKER.findall(rest) if mark not in self.text]
        if self._nonce:
            altered = re.compile(
                r"(?i)(?:(?<!\[)\[{1,3}[^\[\]\r\n]{0,60}|[\w-]{0,60})(?<![0-9a-z])"
                + self._nonce
                + r"(?![0-9a-z])(?:[^\[\]\r\n]{0,60}\]{1,3}|[\w-]{0,20})"
            )
            unknown += altered.findall(rest)
        return Integrity(
            tuple(mark for mark in sent if back[mark] < sent[mark]),
            tuple(mark for mark in back if back[mark] > sent[mark]),
            tuple(dict.fromkeys(unknown)),
        )

    def parts(self, limit: int) -> list[Outgoing]:
        """Divide como ``split_text``, sem cortar marcador; cada parte só conhece os seus.

        Divida sempre depois de proteger: um dado cortado ao meio não seria reconhecido.
        """
        if limit < max(map(len, self._values), default=1):
            raise ValueError("O limite é menor que um marcador.")
        shadow = _MARKER.sub(
            lambda match: (
                "[" + _ACCENT * (len(match[0]) - 1) if match[0] in self._values else match[0]
            ),
            self.text,
        ).replace("\u200d[" + _ACCENT, "x[" + _ACCENT)
        parts = []
        start = 0
        for chunk in split_text(shadow, limit):
            text = self.text[start : start + len(chunk)]
            start += len(chunk)
            own = self._own(text)
            values = {mark: self._values[mark] for mark in own}
            parts.append(Outgoing(text, _count(own), values, self._nonce))
        return parts

    def _own(self, text: str) -> list[str]:
        return [mark for mark in _MARKER.findall(text) if mark in self._values]


def protect(text: str, *, personal: bool = True, extra: Sequence[Span] = ()) -> Outgoing:
    """Troca segredos, dados pessoais e os trechos de ``extra`` por marcadores ``[[TIPO-xxxx-n]]``.

    Valores iguais recebem o mesmo marcador. ``personal=False`` libera só os dados pessoais: os
    segredos são sempre mascarados. Trechos que se cruzam viram um só, com o tipo do segredo, do
    dado pessoal ou do extra, nessa ordem. Para mascarar um JSON, gere-o com ``ensure_ascii=False``.
    """
    spans = [(start, end, _secret_kind(kind)) for start, end, kind in secret_spans(text)]
    if personal:
        spans += [(span.start, span.end, span.kind) for span in personal_spans(text)]
    for span in extra:
        if not (0 <= span.start < span.end <= len(text) and _KIND.fullmatch(span.kind)):
            raise ValueError("Trecho a mascarar inválido.")
        spans.append((span.start, span.end, span.kind))

    nonce = _new_nonce(text)
    pieces, marks = [], {}  # valor original -> marcador
    last = 0
    for start, end, kind in merge_spans(spans):
        value = text[start:end]
        mark = marks.setdefault(value, f"[[{kind}-{nonce}-{len(marks) + 1}]]")
        pieces += (text[last:start], mark)
        last = end
    pieces.append(text[last:])
    return Outgoing(
        "".join(pieces), _count(pieces[1::2]), {mark: value for value, mark in marks.items()}, nonce
    )


def _secret_kind(kind: str) -> str:
    if "senha" in kind:
        return "SENHA"
    return "CHAVE" if "chave" in kind else "TOKEN"


def _count(marks: Sequence[str]) -> dict[str, int]:
    return dict(Counter(mark[2:].partition("-")[0] for mark in marks))


def _new_nonce(text: str) -> str:
    """Código que não está no texto; com letra e número, para não parecer uma palavra ou valor."""
    lowered = text.lower()
    attempt = 0
    while True:
        attempt += 1
        # Um texto feito para conter todos os códigos curtos só consegue deixá-los mais longos.
        nonce = secrets.token_hex(2 + attempt // 100)
        mixed = not (nonce.isdigit() or nonce.isalpha())
        if mixed and nonce not in lowered and nonce not in _recent:
            _recent.append(nonce)
            return nonce


# -- prévia --------------------------------------------------------------------
@dataclass(frozen=True)
class Sending:
    """O que será enviado. ``tokens`` é uma estimativa e não inclui a resposta, imprevisível."""

    text: str  # o conteúdo das mensagens, sem nenhuma mudança
    instructions: str  # as instruções de sistema, que também são enviadas
    masked: Mapping[str, int]
    requests: int
    tokens: int


def sending(
    requests: Sequence[Sequence[Mapping[str, str]]], protected: Sequence[Outgoing] = ()
) -> Sending:
    """Descreve os pedidos a partir das próprias mensagens que o cliente receberá.

    Passe aqui e a ``chat`` as mesmas listas, sem montar de novo. Com mais de um pedido, uma linha
    "--- Pedido 1 de 2 ---" separa cada um; ela não é enviada. ``protected`` só serve à contagem
    do que foi mascarado: um texto que não passou por ``protect`` aparece, e sai, como é.
    """
    texts, instructions = [], []
    tokens = 0
    for number, messages in enumerate(requests, 1):
        contents = []
        for message in messages:
            content = message["content"]
            tokens += estimate_tokens(content)
            if message["role"] != "system":
                contents.append(content)
            elif content not in instructions:
                instructions.append(content)
        title = f"--- Pedido {number} de {len(requests)} ---\n" if len(requests) > 1 else ""
        texts.append(title + "\n\n".join(contents))
    masked: Counter[str] = Counter()
    for item in protected:
        masked.update(item.counts)
    return Sending(
        "\n\n".join(texts), "\n\n".join(instructions), dict(masked), len(requests), tokens
    )
