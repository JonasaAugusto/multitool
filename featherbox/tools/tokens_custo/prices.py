"""Tabela de preços com fonte e data, e custo estimado. Valores sempre em Decimal.

Preço ausente é desconhecido: a conta é recusada ou fica vazia, nunca zero nem o preço de outro
modelo.
"""

from __future__ import annotations

import asyncio
import json
import re
import tomllib
import unicodedata
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal, localcontext
from functools import lru_cache
from pathlib import Path

from featherbox_kit import ai_cost

from .logic import TokenError

BANDS = {"padrao": "padrão", "fora_do_pico": "fora do pico", "pico": "pico"}
MAX_PRICE = 10_000
_MAX_DECIMALS = 20
_MAX_TOKENS = 10**12
_PER = 1_000_000
_VERSION = 1
_MAX_SAVED = 5000
UPDATE_URL = "https://models.dev/api.json"
UPDATE_SOURCE = "models.dev"
UPDATE_NOTE = "Lido do models.dev, que não é a página oficial do provedor."
PEAK_NOTE = "O preço de pico deste modelo é desconhecido."
_UPDATE_BYTES = 20 * 1024 * 1024
_UPDATE_SECONDS = 60
_UPDATE_MODELS = 300
_UPDATE_PROVIDERS = ("deepseek", "anthropic", "openai", "google")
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


def _official(model: dict, providers: dict) -> tuple[list[dict], str, date]:
    """Linhas de preço, fonte e data. As da DeepSeek são as do kit, para haver uma tabela só."""
    provider, _, name = model["id"].partition("/")
    if provider == "deepseek":
        rows = [{"faixa": band, **values} for band, values in ai_cost.DEEPSEEK[name].items()]
        return rows, ai_cost.SOURCE, ai_cost.CHECKED
    return model["precos"], providers[provider]["fonte"], providers[provider]["conferido_em"]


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
            source=source,
            checked=checked,
            origin="embutido",
            note=model.get("nota", ""),
        )
        for model in data["modelos"]
        for rows, source, checked in [_official(model, data["provedores"])]
        for row in rows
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


@dataclass(frozen=True)
class Update:
    """Proposta de atualização: quem chama mostra as mudanças e só então usa a tabela."""

    table: PriceTable
    changes: tuple[str, ...]  # "modelo: antes → depois"


async def fetch_updates(
    table: PriceTable,
    *,
    fetch: Callable[..., Awaitable] | None = None,
    today: date | None = None,
) -> Update:
    """Baixa a lista pública do models.dev. O pedido não leva nada do usuário."""
    if fetch is None:
        from featherbox_kit.net import fetch
    from featherbox_kit.net import NetError

    try:
        async with asyncio.timeout(_UPDATE_SECONDS):
            answer = await fetch(UPDATE_URL, max_bytes=_UPDATE_BYTES, accept="application/json")
    except TimeoutError as error:
        raise TokenError("O models.dev demorou demais para responder.") from error
    except NetError as error:
        raise TokenError(f"Os preços não foram atualizados: {error}") from error
    try:
        # NaN e Infinity viram None, que não é preço válido.
        data = json.loads(
            answer.data, parse_float=Decimal, parse_int=Decimal, parse_constant=lambda _: None
        )
    except (ArithmeticError, ValueError, RecursionError) as error:
        raise TokenError("O models.dev enviou uma resposta que não pôde ser lida.") from error

    fresh = _read_update(data, today or date.today())
    if not fresh:
        raise TokenError("O models.dev não trouxe nenhum preço confiável. Nada foi alterado.")
    rows = {model: tuple(table.prices(model)) for model in table.models()}
    changes: list[str] = []
    for model, prices in fresh.items():
        before = rows.get(model, ())
        rows[model] = _merge(before, prices)
        changes += _describe(model, before, rows[model])
    return Update(PriceTable(rows, table.notices), tuple(changes))


def _read_update(data: object, today: date) -> dict[str, tuple[Price, ...]]:
    found: dict[str, tuple[Price, ...]] = {}
    for provider in _UPDATE_PROVIDERS:
        entry = data.get(provider) if isinstance(data, dict) else None
        models = entry.get("models") if isinstance(entry, dict) else None
        for raw_id, item in models.items() if isinstance(models, dict) else ():
            if len(found) >= _UPDATE_MODELS:
                return found
            model = f"{provider}/{_clean(raw_id)}"
            try:
                prices = _group(_read_item(model, item, today))[model]
            except (ArithmeticError, AttributeError, KeyError, TypeError, ValueError):
                continue  # item sem preço ou estranho: fica como estava
            found.setdefault(model, prices)
    return found


def _read_item(model: str, item: dict, today: date) -> list[Price]:
    modalities = item["modalities"]
    if "text" not in modalities["input"] or modalities["output"] != ["text"]:
        raise ValueError("não é um modelo de texto")
    cost = item["cost"]
    tiers = cost.get("tiers", [])
    if "context_over_200k" in cost and not tiers:
        raise ValueError("faixa sem o limite exato")
    values = [(0, cost)]
    for tier in tiers:
        size = tier["tier"]["size"]
        # O teto vem antes do int(): um expoente enorme travaria a conversão.
        if tier["tier"]["type"] != "context" or not 0 < size <= _MAX_TOKENS or size % 1:
            raise ValueError("faixa desconhecida")
        values.append((int(size), tier))
    builtin = _builtin().get(model, ())
    note = " ".join(filter(None, (UPDATE_NOTE, builtin[0].note if builtin else "")))
    # Do DeepSeek, a lista só traz o preço fora do pico.
    band = "fora_do_pico" if model.startswith("deepseek/") else "padrao"
    if band == "fora_do_pico" and not builtin:
        note += f" {PEAK_NOTE}"
    return [
        Price(
            model=model,
            label=_clean(item.get("name")) or model.partition("/")[2],
            band=band,
            above=above,
            input=_positive(value["input"]),
            output=_positive(value["output"]),
            cache_read=_cache(value.get("cache_read")),
            cache_write=_cache(value.get("cache_write")),
            source=UPDATE_SOURCE,
            checked=today,
            origin="atualizado",
            note=note,
        )
        for above, value in values
    ]


def _positive(value: Decimal) -> Decimal:
    """Na lista, zero é usado também em modelo sem cobrança por token: não vira preço."""
    if value == 0:
        raise ValueError("preço zerado")
    return value


def _cache(value: Decimal | None) -> Decimal | None:
    return None if value == 0 else value


def _clean(text: object) -> str:
    if not isinstance(text, str):
        return ""
    return "".join(c for c in text if unicodedata.category(c)[0] != "C").strip()[:100]


def _merge(before: tuple[Price, ...], fresh: tuple[Price, ...]) -> tuple[Price, ...]:
    """Preço novo entra; o editado e o de pico, que a lista não traz, ficam.

    Valor igual ao embutido continua oficial, com a fonte e a data dele.
    """
    rows = {(p.band, p.above): p for p in fresh}
    for price in _builtin().get(fresh[0].model, ()):
        same = rows.get((price.band, price.above))
        if same and all(getattr(same, field) == getattr(price, field) for field in _VALUES):
            rows[price.band, price.above] = price
    for price in before:
        if price.origin == "editado" or price.band == "pico":
            rows[price.band, price.above] = price
    try:
        return _group(rows.values())[fresh[0].model]
    except TokenError:  # o usuário cadastrou o modelo com outras faixas: vale o dele
        return before


def _describe(model: str, before: tuple[Price, ...], after: tuple[Price, ...]) -> list[str]:
    """Só o que muda de valor."""
    old = {(p.band, p.above): p for p in before}
    new = {(p.band, p.above): p for p in after}
    lines = []
    for key in old | new:
        name = model + _suffix(*key)
        was, now = old.get(key), new.get(key)
        if was is None:
            lines.append(f"{name}: sem preço → {_values(now)}")
        elif now is None:
            lines.append(f"{name}: {_values(was)} → faixa retirada")
        elif _values(was) != _values(now):
            lines.append(f"{name}: {_values(was)} → {_values(now)}")
    return lines


def _suffix(band: str, above: int) -> str:
    parts = [BANDS[band]] if band != "padrao" else []
    if above:
        parts.append(f"acima de {above:,} tokens".replace(",", "."))
    return f" ({', '.join(parts)})" if parts else ""


def _values(price: Price) -> str:
    texts = []
    for field, name in _VALUES.items():
        value = getattr(price, field)
        shown = "desconhecido" if value is None else f"{value.normalize():f}".replace(".", ",")
        texts.append(f"{name} {shown}")
    return ", ".join(texts)
