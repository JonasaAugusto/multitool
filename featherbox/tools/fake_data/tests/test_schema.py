import json
import time

import pytest

from .. import schema as schemas
from ..schema import FakeDataError, infer, parse_schema, to_dict


def one(**options):
    return {"campos": [{"nome": "x", **options}]}


def nested(levels):
    item = {"nome": "fim", "tipo": "inteiro"}
    for level in range(levels):
        item = {"nome": f"n{level}", "tipo": "objeto", "campos": [item]}
    return {"campos": [item], "quantidade": 1}


def test_round_trip_with_every_type():
    needs = {
        "opcao": {"opcoes": ["a", {"valor": 2, "peso": 3}, None, True]},
        "modelo": {"modelo": "{inteiro}-x"},
        "objeto": {"campos": [{"nome": "a", "tipo": "cpf", "nulos": 5}]},
        "lista": {"campos": [{"nome": "", "tipo": "email"}]},
    }
    items = [{"nome": kind, "tipo": kind, **needs.get(kind, {})} for kind in schemas.TYPES]
    first = parse_schema({"quantidade": 7, "campos": items})
    text = json.dumps(to_dict(first))
    assert parse_schema(json.loads(text)) == first
    assert first.count == 7 and first.notes == ()


def test_defaults_do_not_depend_on_today():
    assert parse_schema(one(tipo="data")).count == 10
    assert parse_schema(one(tipo="data")).fields[0].options == {
        "inicio": "2020-01-01",
        "fim": "2025-12-31",
    }
    later = parse_schema(one(tipo="data_hora", inicio="2030-05-01T10:00:00Z")).fields[0].options
    assert later == {"inicio": "2030-05-01T10:00:00", "fim": "2031-05-01T10:00:00"}
    assert parse_schema(one(tipo="data", fim="0001-01-02")).fields[0].options["fim"] == "0001-01-02"
    assert parse_schema(one(tipo="data", inicio="9999-12-31")).fields[0].type == "data"


@pytest.mark.parametrize(
    "data,expected",
    [
        (one(tipo="inteiro", minimo=5, maximo=1), "maior que"),
        (one(tipo="texto", minimo=5, maximo=1), "maior que"),
        (one(tipo="data", inicio="2025-01-01", fim="2024-01-01"), "depois de"),
        (one(tipo="regex"), "não existe"),
        (one(tipo=["inteiro"]), "vazio"),
        (one(tipo="inteiro", maximo=10**400), "número aceito"),
        (one(tipo="inteiro", maximo=float("inf")), "número aceito"),
        (one(tipo="inteiro", maximo=float("nan")), "número aceito"),
        (one(tipo="inteiro", maximo="10"), "número aceito"),
        (one(tipo="inteiro", minimo=1.2, maximo=1.8), "nenhum valor"),
        (one(tipo="decimal", casas=9), "casas"),
        (one(tipo="decimal", maximo=2**53), "grandes demais"),
        (one(tipo="data", inicio="ontem"), "2024-12-31"),
        (one(tipo="data", inicio="2024-02-31"), "2024-12-31"),
        (one(tipo="texto", maximo=10**6), "maximo"),
        (one(tipo="opcao"), "opcoes"),
        (one(tipo="opcao", opcoes=[[1]]), "opções"),
        (one(tipo="opcao", opcoes=["a" * 501]), "500"),
        (one(tipo="opcao", opcoes=list(range(501))), "500"),
        (one(tipo="opcao", opcoes=[{"valor": "a", "peso": -1}]), "peso"),
        (one(tipo="opcao", opcoes=[{"valor": "a", "peso": 0}]), "peso"),
        (one(tipo="nome", nulos=101), "nulos"),
        (one(tipo="nome", unico="sim"), "unico"),
        (one(tipo="modelo"), "modelo"),
        (one(tipo="modelo", modelo="a" * 501), "500"),
        (one(tipo="modelo", modelo="{nada}"), "nada"),
        (one(tipo="modelo", modelo="{x}"), "a si mesmo"),
        (one(tipo="modelo", modelo="{x.__class__}"), "não existe"),
        (one(tipo="objeto"), "campos"),
        (one(tipo="lista", campos=[{"nome": "", "tipo": "cpf"}], maximo=101), "maximo"),
        ({"campos": [{"nome": "x", "tipo": "uf"}] * 2}, "repetido"),
    ],
)
def test_errors_name_the_field(data, expected):
    with pytest.raises(FakeDataError) as error:
        parse_schema(data)
    assert '"x"' in str(error.value) and expected in str(error.value)


@pytest.mark.parametrize(
    "data",
    [
        None,
        [],
        {},
        {"campos": {}},
        {"campos": []},
        {"campos": ["x"]},
        {"campos": [{"tipo": "nome"}]},
        {"campos": [{"nome": "", "tipo": "nome"}]},
        {"campos": [{"nome": "a{b}", "tipo": "nome"}]},
        {"campos": [{"nome": "a\nb", "tipo": "nome"}]},
        {"campos": [{"nome": "a" * 65, "tipo": "nome"}]},
        *({**one(tipo="nome"), "quantidade": n} for n in (0, -1, 1.5, "5", True, 10_001)),
    ],
)
def test_bad_shapes(data):
    with pytest.raises(FakeDataError):
        parse_schema(data)


def test_models_in_a_circle():
    items = [
        {"nome": "a", "tipo": "modelo", "modelo": "{b}"},
        {"nome": "b", "tipo": "modelo", "modelo": "{a}"},
    ]
    with pytest.raises(FakeDataError, match='"a".*a si mesmo'):
        parse_schema({"campos": items})


def test_limits_of_fields_levels_and_cells():
    items = [{"nome": f"c{i}", "tipo": "inteiro"} for i in range(61)]
    with pytest.raises(FakeDataError, match='"c60".*60 campos'):
        parse_schema({"campos": items})
    assert len(parse_schema({"campos": items[:60]}).fields) == 60
    parse_schema(nested(3))
    with pytest.raises(FakeDataError, match="3 níveis"):
        parse_schema(nested(4))
    with pytest.raises(FakeDataError, match="3 níveis"):
        parse_schema(nested(300))
    with pytest.raises(FakeDataError, match="600.000.*500.000"):
        parse_schema({"campos": items[:60], "quantidade": 10_000})
    inner = {"nome": "l", "tipo": "lista", "maximo": 100, "campos": items[:2]}
    outer = {"nome": "m", "tipo": "lista", "maximo": 100, "campos": [inner]}
    with pytest.raises(FakeDataError, match="valores demais"):
        parse_schema({"campos": [outer], "quantidade": 100})


def test_unknown_options_are_reported_not_obeyed():
    schema = parse_schema(one(tipo="inteiro", padrao="(a+)+$", casas=2, inicio="", modelo=None))
    assert len(schema.notes) == 2
    assert '"padrao"' in schema.notes[0] and '"casas"' in schema.notes[1]
    assert set(schema.fields[0].options) == {"minimo", "maximo"}


def test_fixed_texts_do_not_point_to_real_contacts():
    choices = ["ana@gmail.com", "https://loja.com.br/x", "b@example.org", "@apelido", "oi"]
    schema = parse_schema(one(tipo="opcao", opcoes=choices))
    assert [value for value, _ in schema.fields[0].options["opcoes"]] == [
        "ana@example.com",
        "https://example.com/x",
        "b@example.org",
        "@apelido",
        "oi",
    ]
    assert "example.com" in schema.notes[0]
    assert schemas.safe_contacts("a@example.com.br, b@notexample.com.") == (
        "a@example.com, b@example.com."
    )
    for text in ("(11) 98765-4321", "529.982.247-25", 11987654321):
        assert "documento" in parse_schema(one(tipo="opcao", opcoes=[text])).notes[0]


def test_hostile_texts_are_fast():
    start = time.perf_counter()
    for text in ("@" * 500, "@a." * 160, "{" * 500, "1" * 500, "www." * 125, "{}" * 250):
        parse_schema(one(tipo="opcao", opcoes=[text] * 500))
        with pytest.raises(FakeDataError):
            parse_schema(one(tipo="modelo", modelo=text + "{y}"))
    assert time.perf_counter() - start < 3


def test_infer_keeps_only_names_and_types():
    record = {
        "id": 71234,
        "nome": "Zuleica Real",
        "email": "zuleica@empresa-real.com.br",
        "cpf": "529.982.247-25",
        "saldo": 98765.43,
        "ativo": True,
        "nascimento": "1987-03-21",
        "criado": "1999-03-21T10:20:30",
        "obs": "segredo-guardado",
        "vazio": None,
        "endereço": {"rua": "Rua Verdadeira", "uf": "PE"},
        "tags": ["vip-real"],
        "itens": [{"preco": 4321}],
    }
    schema = infer([record, {**record, "id": 71235}])
    kinds = {field.name: field.type for field in schema.fields}
    assert kinds == {
        "id": "sequencia",
        "nome": "nome",
        "email": "email",
        "cpf": "cpf",
        "saldo": "decimal",
        "ativo": "booleano",
        "nascimento": "data",
        "criado": "data_hora",
        "obs": "texto",
        "vazio": "texto",
        "endereço": "objeto",
        "tags": "lista",
        "itens": "lista",
    }
    text = json.dumps(to_dict(schema), ensure_ascii=False)
    for value in ("71234", "Zuleica", "empresa-real", "529", "98765", "1987", "1999", "segredo"):
        assert value not in text
    for value in ("Verdadeira", "PE", "vip", "4321"):
        assert value not in text
    assert parse_schema(json.loads(text)) == schema


def test_infer_limits():
    with pytest.raises(FakeDataError, match="60 campos"):
        infer([{f"c{i}": 1 for i in range(61)}])
    deep = {"a": 1}
    for _ in range(8):
        deep = {"a": deep}
    schema = infer([deep])
    assert parse_schema(to_dict(schema)) == schema
