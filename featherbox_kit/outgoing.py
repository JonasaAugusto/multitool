"""O que sai do computador numa consulta à IA: máscara reversível e prévia (biblioteca padrão).

Uso típico: ``protect`` no texto inteiro, antes de dividir ou cortar; mensagens montadas com
``Outgoing.text``; ``sending`` com essas mesmas mensagens, para mostrar ao usuário; depois do envio,
``check`` e ``restore`` na resposta.

A máscara reconhece formatos, não significados. Ficam de fora, entre outros: nomes de pessoas,
endereços por extenso, datas de nascimento, RG, CNH, passaporte, telefone sem DDD de 8 dígitos ou de
outro país, CEP sem hífen e sem a palavra "CEP", número escrito por extenso ou partido em linhas,
e-mail disfarçado ("ana arroba...") e senha solta no texto. Por isso, mostre sempre a prévia.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from .sensitive import merge_spans, without_invisible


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
