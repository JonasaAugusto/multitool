"""Teto de custo de uma consulta à DeepSeek (só biblioteca padrão).

É uma estimativa: usa o preço de pico e ignora o desconto de cache, então, com a tabela da data
abaixo, a cobrança é igual ou menor. Se o preço mudar depois dela, o valor fica errado.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_UP, Decimal

from .ai import Usage

CHECKED = date(2026, 12, 24)
SOURCE = "https://api-docs.deepseek.com/quick_start/pricing"

# Única tabela da DeepSeek no app: o tokens_custo também a lê daqui. US$ por 1 milhão de tokens, em
# texto, para virar Decimal sem arredondamento.
DEEPSEEK = {
    "deepseek-flash": {
        "fora_do_pico": {"entrada": "0.15", "cache_lido": "0.003", "saida": "0.60"},
        "pico": {"entrada": "0.30", "cache_lido": "0.006", "saida": "1.20"},
    },
    "deepseek-v4-pro": {
        "fora_do_pico": {"entrada": "0.66", "cache_lido": "0.022", "saida": "1.98"},
        "pico": {"entrada": "1.32", "cache_lido": "0.044", "saida": "3.96"},
    },
}
_MILLION = 1_000_000
_SMALLEST = Decimal("0.0001")


def estimate_tokens(text: str) -> int:
    """Tokens aproximados, para mais: 0,6 por caractere, a maior razão que a DeepSeek informa.

    Não há razão oficial para o português. O número certo é o que volta em ``usage``.
    """
    return (len(text) * 6 + 9) // 10


def ceiling(model: str, usage: Usage) -> Decimal | None:
    """Teto em US$, ou ``None`` se não há preço para o modelo ou não se sabe quanto foi usado."""
    prices = DEEPSEEK.get(model)
    if prices is None or usage.input_tokens <= 0:
        return None
    peak = prices["pico"]
    # Tokens que só aparecem no total contam como saída, que é a parte mais cara.
    output = max(usage.output_tokens, usage.total_tokens - usage.input_tokens)
    return (
        usage.input_tokens * Decimal(peak["entrada"]) + output * Decimal(peak["saida"])
    ) / _MILLION


def describe(model: str, usage: Usage) -> str:
    """Frase com o teto e a data da tabela; "" se não houver preço, para não parecer de graça."""
    cost = ceiling(model, usage)
    if cost is None:
        return ""
    if cost < _SMALLEST:
        value = "menos de US$ 0,0001"
    else:
        number = f"{cost.quantize(_SMALLEST, ROUND_UP):,}"
        value = "até US$ " + number.translate({ord(","): ".", ord("."): ","})
    return f"Custo: {value} (preço de pico da DeepSeek em {CHECKED:%d/%m/%Y})"
