import json
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

from .. import generator
from ..generator import build_records
from ..schema import FakeDataError, parse_schema

BASE = [
    {"nome": "id", "tipo": "sequencia"},
    {"nome": "nome", "tipo": "nome"},
    {"nome": "email", "tipo": "email", "unico": True},
    {"nome": "valor", "tipo": "decimal", "minimo": 10, "maximo": 99.9},
]
FIXED = {
    "id": 1,
    "nome": "Breno Rochedal Solarinho",
    "email": "yara.ilhavento398@example.net",
    "valor": 43.42,
}  # semente 42
PACKAGE = generator.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]


def make(fields, count=10, seed=42, previous=()):
    return build_records(parse_schema({"campos": fields, "quantidade": count}), seed, previous)


def column(kind, count=300, **options):
    return [r["x"] for r in make([{"nome": "x", "tipo": kind, **options}], count)]


def test_exact_quantity():
    records = make(BASE, 1000)
    assert [r["id"] for r in records] == list(range(1, 1001))
    assert list(records[0]) == ["id", "nome", "email", "valor"]
    domains = {r["email"].split("@")[1] for r in records}
    assert domains == {"example.com", "example.org", "example.net"}
    assert len({r["email"] for r in records}) == 1000
    assert all(10 <= r["valor"] <= 99.9 for r in records)
    assert all(r["email"].isascii() for r in records)


def test_same_seed_in_another_process():
    code = (
        "import json, sys, importlib\n"
        f"g = importlib.import_module('{PACKAGE}.generator')\n"
        f"s = importlib.import_module('{PACKAGE}.schema')\n"
        "schema = s.parse_schema({'campos': json.loads(sys.argv[1]), 'quantidade': 50})\n"
        "print(json.dumps(g.build_records(schema, 42)))"
    )
    done = subprocess.run(
        [sys.executable, "-c", code, json.dumps(BASE)], capture_output=True, cwd=ROOT, timeout=60
    )
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    assert json.loads(done.stdout) == make(BASE, 50)
    assert make(BASE, 50, seed=43) != make(BASE, 50)


def test_fixed_values_do_not_change_between_versions():
    assert make(BASE, 1) == [FIXED]


def test_new_column_and_larger_quantity_keep_the_rest():
    before = make(BASE, 50)
    extra = make([{"nome": "uf", "tipo": "uf"}, *BASE], 50)
    assert [{k: v for k, v in r.items() if k != "uf"} for r in extra] == before
    assert make(BASE, 80)[:50] == before


def _digits(numbers, weights):
    rest = sum(n * w for n, w in zip(numbers, weights, strict=True)) % 11
    return 0 if rest < 2 else 11 - rest


def test_documents_and_phones_cannot_be_real():
    for text in column("cpf", 2000):
        assert re.fullmatch(r"\d{3}\.\d{3}\.\d{3}-\d\d", text)
        n = [int(c) for c in text if c.isdigit()]
        first = _digits(n[:9], range(10, 1, -1))
        assert n[9] != first and n[10] != _digits([*n[:9], first], range(11, 1, -1))
    for text in column("cnpj", 2000):
        assert re.fullmatch(r"\d\d\.\d{3}\.\d{3}/\d{4}-\d\d", text)
        n = [int(c) for c in text if c.isdigit()]
        weights = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
        first = _digits(n[:12], weights)
        assert n[12] != first and n[13] != _digits([*n[:12], first], [6, *weights])
    assert all(re.fullmatch(r"\(00\) 9\d{4}-\d{4}", text) for text in column("telefone"))
    assert all(re.fullmatch(r"00000-\d{3}", text) for text in column("cep"))
    assert all(re.match(r"https://example\.(com|org|net)/", text) for text in column("url"))


def test_city_and_state_match():
    fields = [
        {"nome": "uf_entrega", "tipo": "uf"},
        {"nome": "uf", "tipo": "uf"},
        {"nome": "cidade", "tipo": "cidade"},
        {"nome": "cidade_entrega", "tipo": "cidade"},
    ]
    records = make(fields, 200)
    states = dict(generator.CITIES)
    assert len(states) == len(generator.CITIES)
    assert all(states[r["cidade"]] == r["uf"] for r in records)
    assert all(states[r["cidade_entrega"]] == r["uf_entrega"] for r in records)
    assert any(r["cidade"] != r["cidade_entrega"] for r in records)


def test_simple_types():
    assert set(column("booleano")) == {True, False}
    assert set(column("inteiro", minimo=-2, maximo=2)) == {-2, -1, 0, 1, 2}
    assert all(isinstance(v, float) for v in column("decimal", casas=0))
    assert all(2 <= len(v.split()) <= 4 for v in column("texto", minimo=2, maximo=4))
    days = column("data", inicio="2024-02-28", fim="2024-03-01")
    assert set(days) == {"2024-02-28", "2024-02-29", "2024-03-01"}
    moments = column("data_hora", inicio="2024-01-01", fim="2024-01-01")
    assert all(re.fullmatch(r"2024-01-01T\d\d:\d\d:\d\d", v) for v in moments)
    pattern = r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
    assert all(re.fullmatch(pattern, v) for v in column("uuid"))
    nulls = column("nome", 2000, nulos=25).count(None)
    assert 400 < nulls < 600
    assert column("nome", nulos=100) == [None] * 300


def test_weights():
    values = column("opcao", 2000, opcoes=[{"valor": "a", "peso": 9}, {"valor": "b", "peso": 1}])
    assert 1700 < values.count("a") < 1900


def test_unique_values():
    assert sorted(column("inteiro", 1000, minimo=1, maximo=1000, unico=True)) == [*range(1, 1001)]
    weighted = [{"valor": "a", "peso": 1_000_000}, {"valor": "b", "peso": 0.0001}, "c"]
    assert sorted(column("opcao", 3, opcoes=weighted, unico=True)) == ["a", "b", "c"]
    for options in (
        {"tipo": "opcao", "opcoes": ["a", "b", "b", "c"]},
        {"tipo": "texto", "minimo": 1, "maximo": 1, "count": 1000},
        {"tipo": "cep", "count": 1001},
        {"tipo": "modelo", "modelo": "fixo"},
    ):
        count = options.pop("count", 10)
        with pytest.raises(FakeDataError, match='"x".*"unico"'):
            make([{"nome": "x", "unico": True, **options}], count)


def test_model_is_only_a_literal_replacement():
    fields = [
        {"nome": "codigo", "tipo": "modelo", "modelo": "{base}/{ok}{vazio} {{%s"},
        {"nome": "base", "tipo": "modelo", "modelo": "P-{id}"},
        {"nome": "id", "tipo": "sequencia", "minimo": 7},
        {"nome": "ok", "tipo": "opcao", "opcoes": [True]},
        {"nome": "vazio", "tipo": "nome", "nulos": 100},
    ]
    assert make(fields, 1)[0]["codigo"] == "P-7/true {{%s"


def test_model_does_not_build_a_real_address():
    fields = [
        {"nome": "site", "tipo": "opcao", "opcoes": ["gmail.com"]},
        {"nome": "contato", "tipo": "modelo", "modelo": "ana@{site}"},
    ]
    assert make(fields, 1)[0]["contato"] == "ana@example.com"


def test_growing_models_are_stopped():
    fields = [{"nome": "m0", "tipo": "texto", "minimo": 100, "maximo": 100}]
    for i in range(1, 30):
        fields.append({"nome": f"m{i}", "tipo": "modelo", "modelo": f"{{m{i - 1}}}" * 100})
    start = time.perf_counter()
    with pytest.raises(FakeDataError, match='"m1".*grande demais'):
        make(fields, 10_000)
    assert time.perf_counter() - start < 5


def test_objects_and_lists():
    fields = [
        {
            "nome": "pedido",
            "tipo": "objeto",
            "campos": [
                {
                    "nome": "itens",
                    "tipo": "lista",
                    "minimo": 0,
                    "maximo": 4,
                    "campos": [
                        {"nome": "n", "tipo": "inteiro"},
                        {"nome": "t", "tipo": "lista", "opcoes": ["a", "b"]},
                    ],
                }
            ],
        }
    ]
    records = make(fields, 100)
    sizes = {len(r["pedido"]["itens"]) for r in records}
    assert sizes == {0, 1, 2, 3, 4}
    items = [item for r in records for item in r["pedido"]["itens"]]
    assert all(isinstance(i["n"], int) and set(i["t"]) <= {"a", "b"} for i in items)


def test_keep_copies_by_position():
    previous = [{"id": 50 + i, "nome": f"Antigo {i}", "cidade": "Recife"} for i in range(5)]
    fields = [
        {"nome": "id", "tipo": "sequencia", "manter": True},
        {"nome": "nome", "tipo": "nome", "manter": True},
        {"nome": "cidade", "tipo": "cidade", "manter": True},
        {"nome": "uf", "tipo": "uf"},
    ]
    records = make(fields, 8, previous=previous)
    assert [{k: v for k, v in r.items() if k != "uf"} for r in records[:5]] == previous
    assert {r["uf"] for r in records[:5]} == {"PE"}
    assert [r["id"] for r in records] == list(range(50, 58))
    assert all(r["nome"] and not r["nome"].startswith("Antigo") for r in records[5:])
    assert make(fields, 3, previous=previous) == records[:3]


def test_new_rows_after_the_kept_ones_do_not_repeat_the_first():
    before = make(BASE, 50)
    records = make([{**item, "manter": True} for item in BASE], 100, previous=before)
    assert records[:50] == before and [r["id"] for r in records] == list(range(1, 101))
    assert not {r["nome"] for r in before} & {r["nome"] for r in records[50:]}


def test_new_city_follows_the_kept_state():
    fields = [{"nome": "cidade", "tipo": "cidade"}, {"nome": "uf", "tipo": "uf", "manter": True}]
    records = make(fields, 4, previous=[{"uf": "PE"}] * 4)
    assert {r["cidade"] for r in records} <= {"Recife", "Caruaru"}


def test_kept_values_count_for_unique():
    field = {"nome": "x", "tipo": "opcao", "opcoes": ["a", "b", "c"], "unico": True, "manter": True}
    records = make([field], 3, previous=[{"x": "b"}])
    assert records[0]["x"] == "b" and {r["x"] for r in records} == {"a", "b", "c"}


def test_new_field_inside_a_kept_list():
    inner = [{"nome": "sku", "tipo": "texto", "manter": True}, {"nome": "n", "tipo": "inteiro"}]
    fields = [{"nome": "itens", "tipo": "lista", "campos": inner}]
    previous = [{"itens": [{"sku": str(i)} for i in range(6)]}, {"itens": []}]
    records = make(fields, 2, previous=previous)
    assert [i["sku"] for i in records[0]["itens"]] == list("012345")
    assert all(isinstance(i["n"], int) for i in records[0]["itens"]) and records[1]["itens"] == []


def test_large_set_is_fast():
    kinds = ["nome", "email", "cpf", "data", "decimal", "texto", "cidade", "uf", "uuid", "endereco"]
    fields = [{"nome": f"c{i}", "tipo": kind} for i, kind in enumerate(kinds * 2)]
    start = time.perf_counter()
    assert len(make(fields, 10_000)) == 10_000
    assert time.perf_counter() - start < 5
