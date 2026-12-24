"""Junta contagem e custo e escreve os valores para a tela e a linha de comando, sem Qt.

Número estimado leva "cerca de"; preço desconhecido é dito com essas palavras, nunca como zero.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from .logic import Count, TokenError
from .prices import BANDS, UPDATE_SOURCE, Cost, Price, PriceTable, Usage, estimate_cost

OLD_DAYS = 60
EXACT = "Contagem exata do texto. A chamada à API soma alguns tokens de formatação."
NO_PRICE = "Sem preço cadastrado. Informe o preço ou atualize a tabela."
UNKNOWN = "preço desconhecido"
NOT_APPLICABLE = "não se aplica"
CHECK_SOURCE = "confira na fonte"
EMPTY = "—"  # ainda não há texto
RATES = {
    "input": "entrada",
    "cache_read": "cache lido",
    "cache_write": "cache gravado",
    "output": "saída",
}
PARTS = RATES | {"input": "entrada sem cache"}


@dataclass(frozen=True)
class Line:
    """O que se sabe de um modelo para um texto. Sem custo, ``problem`` diz por quê."""

    model: str
    label: str
    count: Count | None  # None: ainda não há texto contado
    prices: tuple[Price, ...]
    costs: tuple[Cost, ...]
    problem: str = ""

    @property
    def shown_prices(self) -> tuple[Price, ...]:
        """Os preços usados na conta ou, sem conta, os gerais de cada faixa."""
        return tuple(c.price for c in self.costs) or tuple(p for p in self.prices if not p.above)


def evaluate(
    table: PriceTable, model: str, count: Count | None, *, cached: int = 0, output: int = 0
) -> Line:
    name = table.resolve(model) or model
    prices = tuple(table.prices(name))
    label = prices[0].label if prices else name
    if not prices:
        return Line(name, label, count, (), (), NO_PRICE)
    if count is None:
        return Line(name, label, count, prices, ())
    try:
        usage = Usage(count.tokens, cached=cached, output=output)
        costs = tuple(estimate_cost(table, name, usage))
    except TokenError as error:
        return Line(name, label, count, prices, (), str(error))
    return Line(name, label, count, prices, costs)


def number(value: int) -> str:
    return f"{value:,}".replace(",", ".")


def money(value: Decimal) -> str:
    """Dólares com três algarismos significativos ou centavos: um valor pequeno não vira zero."""
    if value == 0:
        return "US$ 0"
    if value >= 1:
        text = f"{value:,.2f}"
    else:
        rounded = value.quantize(Decimal(1).scaleb(value.adjusted() - 2))
        text = f"{rounded:f}".rstrip("0").rstrip(".")
    return "US$ " + text.translate(str.maketrans(",.", ".,"))


def rate(value: Decimal | None) -> str:
    """Preço por 1 milhão de tokens, sem arredondar."""
    if value is None:
        return "desconhecido"
    return f"US$ {value.normalize():f}".replace(".", ",")


def _about(count: Count) -> str:
    return "" if count.exact else "cerca de "


def tokens_text(count: Count | None) -> str:
    if count is None:
        return EMPTY
    return _about(count) + number(count.tokens)


def kind_text(count: Count | None) -> str:
    if count is None:
        return EMPTY
    return "Exata" if count.exact else "Estimativa"


def explanation(count: Count) -> str:
    return EXACT if count.exact else count.explanation


def cost_text(line: Line, *, peak: bool) -> str:
    """Custo na coluna do pico ou na de fora dele."""
    if not line.prices:
        return UNKNOWN
    if peak and any(p.band == "padrao" for p in line.prices):
        return NOT_APPLICABLE
    bands = ("pico",) if peak else ("padrao", "fora_do_pico")
    if not any(p.band in bands for p in line.prices):
        return UNKNOWN
    if line.count is None:
        return EMPTY
    cost = next((c for c in line.costs if c.band in bands), None)
    return _about(line.count) + money(cost.total) if cost else "não calculado"


def part_lines(line: Line, cost: Cost) -> list[str]:
    """Uma linha por parcela que entrou na conta."""
    found = []
    for field, name in PARTS.items():
        if part := cost.parts[field]:
            about = _about(line.count) if field == "input" else ""  # o resto foi informado
            price = getattr(cost.price, field)
            found.append(f"{name}: {about}{money(part)} (preço: {rate(price)} por 1 milhão)")
    return found


def source_text(price: Price) -> str:
    """De onde veio o preço, sem deixar o que não é oficial parecer oficial."""
    if price.origin == "atualizado":
        return f"{UPDATE_SOURCE}, não oficial"
    return "página oficial" if price.origin == "embutido" else "informado por você"


def is_old(price: Price, today: date) -> bool:
    return (today - price.checked).days > OLD_DAYS


def date_text(price: Price, today: date) -> str:
    text = f"{price.checked:%d/%m/%Y}"
    return f"{text}, {CHECK_SOURCE}" if is_old(price, today) else text


def joined(texts: Iterable[str]) -> str:
    return " / ".join(dict.fromkeys(texts))


def band_text(price: Price) -> str:
    tier = f", acima de {number(price.above)} tokens de entrada" if price.above else ""
    return BANDS[price.band] + tier


def origin_text(price: Price, today: date) -> str:
    address = f": {price.source}" if price.origin == "embutido" else ""
    return f"preço de {date_text(price, today)}; {source_text(price)}{address}"
