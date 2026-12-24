"""Diz quais mudanças da correção por IA pedem conferência (só biblioteca padrão).

Entra sozinha só a mudança que parece erro de leitura: acento, "rn" lido no lugar de "m", espaço no
meio da palavra. Na dúvida, a mudança pede conferência. O que o código não sabe ver: uma palavra
comum trocada por outra quase igual ("filhos" e "filhas"), que entra na lista sem aviso.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from difflib import SequenceMatcher

from featherbox_kit.textdiff import Edit, apply

NUMBER = "muda número, data, valor ou código"
NAME = "muda nome ou sigla"
ADDRESS = "muda endereço de site, e-mail ou arquivo"
NEGATION = "pode inverter o sentido"
DELETES, ADDS, SWAPS = "apaga texto", "acrescenta texto", "troca palavra"

# Número com o sinal, o parêntese e a porcentagem, que também dizem quanto ele vale.
_NUMBER = re.compile(r"[-−(]?[ \u00a0]?\d+(?:[.,/:-]\d+)*(?:[ \u00a0]?%)?")
_WORD = re.compile(r"[^\W_]+(?:[\u0300-\u036f]+[^\W_]*)*")
_CURRENCY = set("$€£¥₿¢%‰°ºª§#@&_=<>^~*+±×÷\\")
_NUMERALS = set(
    "zero dois duas tres quatro cinco seis sete oito nove dez onze doze treze quatorze catorze "
    "quinze dezesseis dezessete dezoito dezenove vinte trinta quarenta cinquenta sessenta setenta "
    "oitenta noventa cem cento duzentos duzentas trezentos trezentas quatrocentos quatrocentas "
    "quinhentos quinhentas seiscentos seiscentas setecentos setecentas oitocentos oitocentas "
    "novecentos novecentas mil milhao milhoes bilhao bilhoes meio meia metade dobro triplo duzia "
    "primeiro primeira segundo segunda terceiro terceira quarto quarta quinto quinta sexto sexta "
    "setimo setima oitavo oitava nono nona decimo decima "
    "janeiro fevereiro marco abril maio junho julho agosto setembro outubro novembro dezembro "
    "domingo sabado hoje ontem amanha real reais centavo centavos dolar dolares euro euros".split()
)
_NEGATIONS = set("nao nem nunca jamais sem nenhum nenhuma ninguem nada exceto salvo".split())
_PREFIXES = {"a", "i", "in", "im", "ir", "il", "des", "dis", "anti", "contra", "ex"}
# Palavras de documento que aparecem com maiúscula e não são nome de ninguém.
_COMMON = set(
    "nao numero codigo endereco preco servico servicos saida medico medica credito debito periodo "
    "inicio termino veiculo pagina paginas orgao municipio bairro predio cedula cartorio "
    "matricula hospedagem varios agencia referencia tambem ate apos sera esta voce ja so "
    "area unico unica ultimo ultima proximo proxima publico publica juridico juridica fisica "
    "eletronico eletronica telefone usuario usuaria gerencia historico".split()
)
_COMMON_ENDINGS = tuple(
    "cao coes sao soes mente mento mentos dade dades encia ancia avel ivel orio".split()
)
_NAMES = set(  # nomes que terminam como as palavras comuns
    "conceicao assuncao anunciacao encarnacao ascensao simao romao falcao nascimento sarmento "
    "livramento sacramento trindade piedade soledade natividade caridade".split()
)


def fold(text: str) -> str:
    """Minúsculas e sem acento."""
    parts = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in parts if not unicodedata.combining(char))


def _shape(word: str) -> str:
    """Une o que o OCR confunde: a mesma forma quer dizer "pode ser só erro de leitura"."""
    word = fold(word)
    for read, meant in (("rn", "m"), ("vv", "w"), ("cl", "d"), ("ii", "u"), ("l", "i"), ("j", "i")):
        word = word.replace(read, meant)
    return word


def review(before: str, after: str, edits: Sequence[Edit]) -> dict[int, str]:
    """Posição e motivo de cada mudança que pede conferência. ``edits`` vêm de ``diff``."""
    risks = {}
    shift = 0  # quanto o texto novo já andou em relação ao antigo
    for index, edit in enumerate(edits):
        start = edit.start + shift
        reason = _risk(
            edit,
            (before[: edit.start][-200:], before[edit.end : edit.end + 200]),
            (after[:start][-200:], after[start + len(edit.after) :][:200]),
        )
        if reason:
            risks[index] = reason
        shift += len(edit.after) - len(edit.before)
    # Cada uma foi olhada sozinha; sem as recusadas, as que sobram podem formar outro número.
    for loose in (lambda edit: not _WORD.search(edit.before + edit.after), lambda edit: True):
        safe = apply(before, [edit for index, edit in enumerate(edits) if index not in risks])
        if numbers(safe) == numbers(before):
            break
        risks |= {i: NUMBER for i, edit in enumerate(edits) if i not in risks and loose(edit)}
    return dict(sorted(risks.items()))


def numbers(text: str) -> list[str]:
    """Os números do texto, na ordem, sem os espaços que não mudam o valor."""
    return [re.sub(r"\s", "", found) for found in _NUMBER.findall(text)]


def _risk(edit: Edit, old_sides: tuple[str, str], new_sides: tuple[str, str]) -> str:
    both = edit.before + edit.after
    if any(char.isnumeric() for char in both) or _symbols(edit.before) != _symbols(edit.after):
        return NUMBER
    if _chunk_has_digit(edit.before, *old_sides) or _chunk_has_digit(edit.after, *new_sides):
        return NUMBER
    if _is_address(edit.before, *old_sides) or _is_address(edit.after, *new_sides):
        return ADDRESS
    old, new = _WORD.findall(edit.before), _WORD.findall(edit.after)
    if not old and not new:
        return ""
    return _words_risk(old, new, re.search(r"[^\W_]\s*$", old_sides[0]) is not None)


def _symbols(text: str) -> list[str]:
    return sorted(char for char in text if char in _CURRENCY)


def _chunk_has_digit(piece: str, left: str, right: str) -> bool:
    """Se a mudança encosta num número e pode mudar como ele se lê.

    O ponto, a vírgula ou os dois-pontos depois do número, no fim da frase, não o mudam.
    """
    previous, following = left[-1:], right[:1]
    if _WORD.search(piece):
        # Palavra colada a número ("12-A", "7kg") ou curta depois dele ("10 kg"): código ou unidade.
        left_chunk = re.search(r"\S*$", left)[0]
        right_chunk = re.match(r"\S*", right)[0]
        if re.search(r"\s", piece):
            left_chunk = left_chunk if not piece[:1].isspace() else ""
            right_chunk = right_chunk if not piece[-1:].isspace() else ""
        if any(char.isnumeric() for char in left_chunk + right_chunk):
            return True
        word = _WORD.findall(piece)
        return len(word[0]) <= 3 and bool(re.search(r"\d[ \u00a0]*$", left))
    before_digit, after_digit = previous.isnumeric(), following.isnumeric()
    if not piece.strip():
        near_left = left.rstrip(" \u00a0")[-1:].isnumeric()
        near_right = right.lstrip(" \u00a0")[:1].isnumeric()
        return near_left and near_right or (near_right and left.rstrip()[-1:] in tuple("+-−–($"))
    if after_digit or right.lstrip(" \u00a0")[:1].isnumeric():
        return True
    return before_digit and bool(piece.strip(" \u00a0\n.,;:!?"))


def _is_address(piece: str, left: str, right: str) -> bool:
    if not piece.strip():
        return False
    chunk = re.search(r"\S*$", left)[0] + piece + re.match(r"\S*", right)[0]
    return bool(
        re.search(r"@|://|(?i:\bwww\.)|\\|\w\.(?i:com|br|org|net|gov|pdf|docx?|xlsx?)\b", chunk)
    )


def _words_risk(old: list[str], new: list[str], inside: bool) -> str:
    folded_old, folded_new = [fold(w) for w in old], [fold(w) for w in new]
    for group, reason in ((_NUMERALS, NUMBER), (_NEGATIONS, NEGATION)):
        if [w for w in folded_old if w in group] != [w for w in folded_new if w in group]:
            return reason
    if folded_old != folded_new and any(map(_is_name, old + new)):
        return NAME
    if len(old) != len(new):
        # "de ntro" e "dentro": o espaço mudou de lugar, as letras não.
        if old and new and "".join(folded_old) == "".join(folded_new):
            return ""
        if not new:
            return DELETES
        if not old:
            return ADDS
        return DELETES if len(old) > len(new) else ADDS
    for one, other in zip(old, new, strict=True):
        if reason := _pair_risk(one, other):
            return reason
    return ""


def _is_name(word: str) -> bool:
    """Maiúscula é sinal de nome, sigla ou código; as palavras comuns de documento ficam fora."""
    if not any(char.isupper() for char in word):
        return False
    meant = fold(word).replace("rn", "m")  # "Pagarnento" também é palavra comum
    return meant in _NAMES or not (meant in _COMMON or meant.endswith(_COMMON_ENDINGS))


def _pair_risk(one: str, other: str) -> str:
    if one.casefold() == other.casefold():
        return ""
    old, new = fold(one), fold(other)
    if old == new:  # só acento
        return NAME if _is_name(one) or _is_name(other) else ""
    longer, shorter = (old, new) if len(old) > len(new) else (new, old)
    if longer.endswith(shorter) and longer[: -len(shorter)] in _PREFIXES:
        return NEGATION
    if _shape(one) == _shape(other):
        return ""
    if len(shorter) < 5 or {old[-1:], new[-1:]} == {"a", "o"}:
        return SWAPS
    matcher = SequenceMatcher(None, _shape(one), _shape(other), autojunk=False)
    return "" if matcher.ratio() >= 0.8 else SWAPS
