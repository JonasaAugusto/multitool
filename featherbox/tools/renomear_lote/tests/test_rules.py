import re
import time
import unicodedata
from datetime import datetime
from pathlib import Path

import pytest

from .. import plan
from ..rules import Rules, apply_rules

FOLDER = Path("C:/ficticia")


def item(name, modified=0, folder=FOLDER):
    return plan.Item(folder / name, 1, 1, 0, modified)


def renamed(name, **rules):
    (new,) = apply_rules([item(name)], Rules(**rules)).values()
    return new


def test_no_rules_change_nothing():
    for name in ("a.txt", " Olá  mundo.TXT", unicodedata.normalize("NFD", "ação.txt")):
        assert renamed(name) == name


@pytest.mark.parametrize(
    ("name", "find", "replace", "match_case", "new"),
    [
        ("IMG_01.jpg", "img_", "Foto ", False, "Foto 01.jpg"),
        ("IMG_01.jpg", "img_", "Foto ", True, "IMG_01.jpg"),
        ("ÁGUA.txt", "água", "x", False, "x.txt"),
        ("a.b*c.txt", ".", "-", False, "a-b*c.txt"),
        ("a.b*c.txt", "*", "+", False, "a.b+c.txt"),
        ("abc.txt", ".*", "x", False, "abc.txt"),
        ("a1.txt", "1", r"\1\n", False, r"a\1\n.txt"),
        ("jpg.jpg", "jpg", "foto", False, "foto.jpg"),
        ("ação.txt", unicodedata.normalize("NFD", "ação"), "x", False, "x.txt"),
    ],
)
def test_replace_is_literal_and_ignores_the_extension(name, find, replace, match_case, new):
    assert renamed(name, find=find, replace=replace, match_case=match_case) == new


@pytest.mark.parametrize(
    ("name", "new"),
    [
        ("relatório de vendas.txt", "Relatório de Vendas.txt"),
        ("RELATÓRIO DE VENDAS.TXT", "Relatório de Vendas.TXT"),
        ("Relatório IBGE DE maio.txt", "Relatório IBGE de Maio.txt"),
        ("o_dia_e_a_noite.txt", "O_Dia_e_a_Noite.txt"),
        ("copo d'água.txt", "Copo d'Água.txt"),
        ("plano a.txt", "Plano A.txt"),
        ("2 vias.txt", "2 Vias.txt"),
    ],
)
def test_title_in_portuguese(name, new):
    assert renamed(name, case="title") == new


def test_lower_keeps_the_extension():
    assert renamed("ÁGUA.TXT", case="lower") == "água.TXT"


@pytest.mark.parametrize(
    ("name", "new"),
    [
        ("Ação útil à pé.txt", "Acao util a pe.txt"),
        (unicodedata.normalize("NFD", "Ação.txt"), "Acao.txt"),
        ("йога が.txt", "йога が.txt"),
    ],
)
def test_accents(name, new):
    assert renamed(name, strip_accents=True) == new


@pytest.mark.parametrize(
    ("name", "spaces", "new"),
    [
        ("a b  c.txt", "-", "a-b-c.txt"),
        ("a - b_ c.txt", "_", "a-b_c.txt"),
        (" a b .txt", "_", "a_b.txt"),
    ],
)
def test_spaces(name, spaces, new):
    assert renamed(name, spaces=spaces) == new


def test_prefix_and_suffix():
    assert renamed("a.tar.gz", prefix="x ", suffix=" y") == "x a y.tar.gz"


def test_numbers_follow_the_natural_order():
    items = [item(name) for name in ("foto10.jpg", "foto2.jpg", "Foto1.jpg")]
    assert apply_rules(items, Rules(number="before")) == {
        FOLDER / "Foto1.jpg": "001 Foto1.jpg",
        FOLDER / "foto2.jpg": "002 foto2.jpg",
        FOLDER / "foto10.jpg": "003 foto10.jpg",
    }
    last = apply_rules(items, Rules(number="after", start=99, digits=2))
    assert last[FOLDER / "foto10.jpg"] == "foto10 101.jpg"


def test_numbers_go_folder_by_folder():
    items = [item("b", folder=FOLDER / "2"), item("a", folder=FOLDER / "10")]
    assert list(apply_rules(items, Rules(number="after")).values()) == ["b 001", "a 002"]


def test_date_is_local():
    moment = datetime(2026, 3, 1, 23, 30)  # sem fuso: a hora deste computador
    modified = int(time.mktime(moment.timetuple())) * 10**9
    (new,) = apply_rules([item("a.txt", modified)], Rules(date="before")).values()
    assert new == "2026-03-01 a.txt"


def test_dates_before_1970_do_not_fail():
    (new,) = apply_rules([item("a.txt", -(10**9) * 86400 * 400)], Rules(date="after")).values()
    assert re.fullmatch(r"a 1968-11-2\d\.txt", new)


def test_everything_together_in_the_documented_order():
    rules = Rules(
        find="vendas",
        replace="COMPRAS à vista",
        case="title",
        strip_accents=True,
        number="before",
        prefix="Ação ",
        suffix=" OK",
        spaces="-",
    )
    (new,) = apply_rules([item("relatório de vendas.PDF")], rules).values()
    assert new == "Ação-001-Relatorio-de-COMPRAS-a-Vista-OK.PDF"


@pytest.mark.parametrize("name", ["apagar.txt", "apagar"])
def test_emptied_name_blocks_the_row(tmp_path, name):
    (tmp_path / name).touch()
    items, _ = plan.collect([tmp_path])
    for rules in (Rules(find="apagar"), Rules(find="apagar", replace=" ", number="after")):
        result = plan.build(items, apply_rules(items, rules))
        assert result.rows[0].status == "bloqueado" and "vazio" in result.rows[0].reason
        assert not result.ready


def test_rules_and_preview_together(tmp_path):
    for name in ("foto2.jpg", "foto10.jpg", "nota.txt"):
        (tmp_path / name).touch()
    items, _ = plan.collect([tmp_path])
    result = plan.build(items, apply_rules(items, Rules(prefix="Viagem ", spaces="_")))
    assert result.ready
    assert [row.new_name for row in result.rows] == [
        "Viagem_foto2.jpg",
        "Viagem_foto10.jpg",
        "Viagem_nota.txt",
    ]
    result = plan.build(items, apply_rules(items, Rules(prefix="a/")))
    assert result.changes == 0
