"""Tabela de preços com fonte e data, e custo estimado. Valores sempre em Decimal.

Preço ausente é desconhecido: a conta é recusada ou fica vazia, nunca zero nem o preço de outro
modelo.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal, localcontext
from functools import lru_cache
from pathlib import Path

from .logic import TokenError

BANDS = {"padrao": "padrão", "fora_do_pico": "fora do pico", "pico": "pico"}
MAX_PRICE = 10_000
_MAX_DECIMALS = 20
_MAX_TOKENS = 10**12
_PER = 1_000_000
_VERSION = 1
_MAX_SAVED = 5000
_ORIGINS = ("embutido", "atualizado", "editado")
_MODEL = re.compile(r"[a-z0-9][a-z0-9_-]*/[A-Za-z0-9][\w.:@/+-]{0,150}", re.ASCII)
_VALUES = {
    "input": "entrada",
    "cache_read": "cache lido",
    "cache_write": "cache gravado",
    "output": "saída",
}


@dataclass(frozen=True)
class Price:
    """Dólares por 1 milhão de tokens. ``None`` no cache é preço desconhecido."""

    model: str  # "provedor/modelo"
    label: str
    band: str  # "padrao" | "pico" | "fora_do_pico"
    above: int  # vale quando a entrada passa deste número de tokens; 0 no geral
    input: Decimal
    output: Decimal
    cache_read: Decimal | None
    cache_write: Decimal | None
    source: str
    checked: date
    origin: str  # "embutido" | "atualizado" | "editado"
    note: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.model, str) or not _MODEL.fullmatch(self.model):
            raise TokenError("O modelo precisa estar no formato provedor/modelo.")
        if self.band not in BANDS or self.origin not in _ORIGINS:
            raise TokenError(f"Faixa ou origem de preço inválida em {self.model}.")
        if type(self.above) is not int or not 0 <= self.above <= _MAX_TOKENS:
            raise TokenError(f"Limite de tokens inválido em {self.model}.")
        if type(self.checked) is not date or not self.source or not self.label:
            raise TokenError(f"O preço de {self.model} precisa de nome, fonte e data.")
        for field, name in _VALUES.items():
            value = getattr(self, field)
            if not (value is None and field.startswith("cache")) and not _valid(value):
                raise TokenError(
                    f"Preço de {name} inválido em {self.model}: use um valor de 0 a {MAX_PRICE}."
                )


def _valid(value: object) -> bool:
    return (
        isinstance(value, Decimal)
        and value.is_finite()
        and not value.is_signed()
        and value <= MAX_PRICE
        and -value.as_tuple().exponent <= _MAX_DECIMALS
    )


def _group(prices: Iterable[Price]) -> dict[str, tuple[Price, ...]]:
    """Agrupa por modelo e recusa um conjunto em que a escolha da linha seria ambígua."""
    rows: dict[str, dict[tuple[str, int], Price]] = {}
    for price in prices:
        model = rows.setdefault(price.model, {})
        if (price.band, price.above) in model:
            raise TokenError(f"Há dois preços para a mesma faixa de {price.model}.")
        model[price.band, price.above] = price
    for name, model in rows.items():
        bands = {band for band, _ in model}
        if "padrao" in bands and len(bands) > 1:
            raise TokenError(f"{name} não pode ter preço padrão e preço de pico ao mesmo tempo.")
        if any((band, 0) not in model for band in bands):
            raise TokenError(f"Falta o preço geral de {name}, que vale desde o primeiro token.")
    order = list(BANDS)
    return {
        name: tuple(sorted(model.values(), key=lambda p: (order.index(p.band), p.above)))
        for name, model in rows.items()
    }


def _optional(value: str | None) -> Decimal | None:
    return None if value is None else Decimal(value)


@lru_cache(maxsize=1)
def _builtin() -> dict[str, tuple[Price, ...]]:
    data = tomllib.loads(Path(__file__).with_name("precos.toml").read_text(encoding="utf-8"))
    return _group(
        Price(
            model=model["id"],
            label=model["nome"],
            band=row["faixa"],
            above=row.get("acima_de", 0),
            input=Decimal(row["entrada"]),
            output=Decimal(row["saida"]),
            cache_read=_optional(row.get("cache_lido")),
            cache_write=_optional(row.get("cache_gravado")),
            source=provider["fonte"],
            checked=provider["conferido_em"],
            origin="embutido",
            note=model.get("nota", ""),
        )
        for model in data["modelos"]
        for provider in [data["provedores"][model["id"].partition("/")[0]]]
        for row in model["precos"]
    )


def _to_row(price: Price) -> dict:
    row = {
        "modelo": price.model,
        "faixa": price.band,
        "acima_de": price.above,
        "origem": price.origin,
    }
    if price.origin == "embutido":  # o valor é lido do arquivo embutido, que pode ser mais novo
        return row
    return row | {
        "nome": price.label,
        "entrada": str(price.input),
        "saida": str(price.output),
        "cache_lido": None if price.cache_read is None else str(price.cache_read),
        "cache_gravado": None if price.cache_write is None else str(price.cache_write),
        "fonte": price.source,
        "conferido_em": price.checked.isoformat(),
        "nota": price.note,
    }


def _from_rows(model: str, rows: list[dict]) -> tuple[Price, ...]:
    """Remonta um modelo salvo. Qualquer linha inválida invalida o modelo inteiro."""
    builtin = {(p.band, p.above): p for p in _builtin().get(model, ())}
    prices = []
    for row in rows:
        if row["origem"] == "embutido":
            if price := builtin.get((row["faixa"], row["acima_de"])):
                prices.append(price)
            continue
        prices.append(
            Price(
                model=model,
                label=str(row["nome"]),
                band=row["faixa"],
                above=row["acima_de"],
                input=Decimal(row["entrada"]),
                output=Decimal(row["saida"]),
                cache_read=_optional(row["cache_lido"]),
                cache_write=_optional(row["cache_gravado"]),
                source=str(row["fonte"]),
                checked=date.fromisoformat(row["conferido_em"]),
                origin=row["origem"],
                note=str(row["nota"]),
            )
        )
    newest = max((p.checked for p in builtin.values()), default=date.min)
    if any(p.origin == "atualizado" and p.checked < newest for p in prices):
        # O app trouxe preços oficiais mais novos que os da última atualização.
        edited = {(p.band, p.above): p for p in prices if p.origin == "editado"}
        prices = list((builtin | edited).values())
    return _group(prices)[model]


class PriceTable:
    """Imutável: cada mudança devolve outra tabela."""

    def __init__(self, rows: dict[str, tuple[Price, ...]], notices: tuple[str, ...] = ()) -> None:
        self._rows = rows
        self.notices = notices  # preços salvos que foram ignorados, para mostrar ao usuário

    @classmethod
    def load(cls, saved: dict | None = None) -> PriceTable:
        """Tabela embutida mais o que ``to_dict`` guardou. Dado inválido é ignorado com aviso."""
        rows = dict(_builtin())
        if not saved:
            return cls(rows)
        lost = "Os preços salvos estão num formato inválido e foram ignorados."
        if not isinstance(saved, dict) or saved.get("versao") != _VERSION:
            return cls(rows, (lost,))
        entries = saved.get("precos")
        if not isinstance(entries, list) or len(entries) > _MAX_SAVED:
            return cls(rows, (lost,))
        groups: dict[str, list[dict]] = {}
        nameless = False
        for entry in entries:
            model = entry.get("modelo") if isinstance(entry, dict) else None
            if isinstance(model, str) and _MODEL.fullmatch(model):
                groups.setdefault(model, []).append(entry)
            else:
                nameless = True
        notices = ["Um preço salvo sem modelo válido foi ignorado."] if nameless else []
        for model, group in groups.items():
            try:
                rows[model] = _from_rows(model, group)
            except (ArithmeticError, KeyError, TypeError, ValueError):
                notices.append(f"O preço salvo de {model} é inválido e foi ignorado.")
        return cls(rows, tuple(notices))

    def to_dict(self) -> dict:
        """Só os modelos que diferem do embutido, em valores que cabem em JSON."""
        changed = [r for model, r in self._rows.items() if r != _builtin().get(model)]
        return {"versao": _VERSION, "precos": [_to_row(p) for rows in changed for p in rows]}

    def edited(self, price: Price, *, today: date | None = None) -> PriceTable:
        """Troca ou acrescenta um preço informado pelo usuário."""
        price = replace(
            price, origin="editado", source="informado por você", checked=today or date.today()
        )
        rows = {(p.band, p.above): p for p in self._rows.get(price.model, ())}
        rows[price.band, price.above] = price
        return PriceTable({**self._rows, **_group(rows.values())}, self.notices)

    def restored(self, model: str) -> PriceTable:
        """Volta ao preço embutido; modelo que não existe no embutido sai da tabela."""
        name = self.resolve(model)
        rows = {key: value for key, value in self._rows.items() if key != name}
        if name in _builtin():
            rows = {**self._rows, name: _builtin()[name]}
        return PriceTable(rows, self.notices)

    def models(self) -> list[str]:
        return list(self._rows)

    def resolve(self, model: str) -> str | None:
        """Id completo. Sem o provedor, só vale nome idêntico e único; nada é aproximado."""
        model = model.strip()
        if model in self._rows:
            return model
        found = [name for name in self._rows if name.partition("/")[2] == model]
        return found[0] if len(found) == 1 else None

    def prices(self, model: str) -> list[Price]:
        """Vazia quando o preço é desconhecido."""
        return list(self._rows.get(self.resolve(model) or "", ()))


@dataclass(frozen=True)
class Usage:
    """Tokens de uma chamada. A entrada inclui os que vieram do cache e os gravados nele."""

    input: int
    cached: int = 0
    cache_written: int = 0
    output: int = 0

    def __post_init__(self) -> None:
        for value in (self.input, self.cached, self.cache_written, self.output):
            if type(value) is not int or not 0 <= value <= _MAX_TOKENS:
                raise TokenError(
                    "As quantidades de tokens precisam ser números inteiros positivos."
                )
        if self.cached + self.cache_written > self.input:
            raise TokenError("Os tokens do cache não podem passar do total de entrada.")


@dataclass(frozen=True)
class Cost:
    """Dólares de uma chamada. ``parts``: input (sem cache), cache_read, cache_write e output."""

    band: str
    total: Decimal
    parts: dict[str, Decimal]
    price: Price


def estimate_cost(table: PriceTable, model: str, usage: Usage) -> list[Cost]:
    """Um custo por faixa de horário; vazia se o preço do modelo é desconhecido."""
    chosen: dict[str, Price] = {}
    for price in table.prices(model):  # em ordem crescente de "above"
        # Acima do limite, o preço maior vale para a chamada inteira.
        if price.above == 0 or usage.input > price.above:
            chosen[price.band] = price
    return [_cost(price, usage) for price in chosen.values()]


def _cost(price: Price, usage: Usage) -> Cost:
    amounts = {
        "input": usage.input - usage.cached - usage.cache_written,
        "cache_read": usage.cached,
        "cache_write": usage.cache_written,
        "output": usage.output,
    }
    parts = {}
    with localcontext(prec=60):  # o bastante para nenhum valor aceito ser arredondado
        for field, tokens in amounts.items():
            value = getattr(price, field)
            if value is None and tokens:
                raise TokenError(
                    f"O preço de {_VALUES[field]} de {price.model} é desconhecido. "
                    "Informe esse preço ou calcule sem o cache."
                )
            parts[field] = tokens * value / _PER if tokens else Decimal(0)
        total = sum(parts.values(), Decimal(0))
    return Cost(price.band, total, parts, price)
