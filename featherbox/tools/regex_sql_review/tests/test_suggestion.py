import multiprocessing
import threading
import time

import pytest

from .. import suggestion
from ..logic import Review
from ..suggestion import FAILED, PASSED, UNCHECKED, sql_alerts, verify
from ..tester import Examples, RegexCancelled
from .test_tester import BAD, TRAP

EXAMPLES = Examples(("12", "2026"), ("abc", "1"))


@pytest.fixture(autouse=True)
def no_child_left():
    yield
    assert not multiprocessing.active_children()


def regex(new, **options):
    return Review("regex", "ok", suggestion=new, **options)


def test_passes_only_with_every_example():
    good = verify(regex(r"^\d{2,}$"), r"\d+", EXAMPLES, dialect="Python (re)")
    assert good.state == PASSED and good.usable and "4 exemplo(s)" in good.title and not good.lines


def test_failures_are_listed():
    bad = verify(regex(r"^\d{3}|b"), r"\d+", EXAMPLES, dialect="python")
    assert bad.state == FAILED and not bad.usable and "2 de 4" in bad.title
    assert bad.lines == (
        "Deveria casar e não casou: “12”",
        "Não deveria casar e casou “b” em “abc”",
    )


@pytest.mark.parametrize(
    "new,expected",
    [("(", "não é válida"), ("a" * 2_001, "longa demais"), ("a{99999999999}", "grande")],
)
def test_broken_suggestion_is_refused(new, expected):
    result = verify(regex(new), "a", EXAMPLES)
    assert result.state == FAILED and expected in result.title


def test_suggestion_that_hangs_is_refused():
    result = verify(regex(BAD), "a+$", Examples(("a", TRAP)))
    assert result.state == FAILED and "retrocesso" in result.title
    assert result.lines[0] == f"Travou em: “{TRAP}”"


def test_original_that_hangs_does_not_block_the_fix():
    result = verify(regex("a+$"), BAD, Examples(("aaa",), ("b",)), TRAP)
    assert result.state == PASSED and "A original trava" in result.lines[0]


def test_difference_in_the_sample():
    result = verify(regex(r"\d{2,}"), r"\d+", sample="1 22")
    assert result.state == UNCHECKED and result.usable
    assert "A menos (1): “1” (0–1)" in result.lines


@pytest.mark.parametrize(
    "examples,expected",
    [(Examples(), "não há exemplos"), (Examples((), ("x",)), "falta um exemplo que deve casar")],
)
def test_without_enough_examples_it_is_not_approved(examples, expected):
    result = verify(regex("nada disso"), "a", examples)
    assert result.state == UNCHECKED and expected in result.title


def test_only_positive_examples_leave_a_warning():
    assert "aceita demais" in verify(regex(".*"), "a", Examples(("a",))).lines[0]


def test_engine_is_told_when_it_is_not_python():
    assert suggestion.engine_note("Python (re)") == ""
    assert "não com o de Go (RE2)" in suggestion.engine_note("Go (RE2)")
    assert "motor do Python" in suggestion.engine_note("")
    assert "Go (RE2)" in verify(regex("a"), "b", dialect="Go (RE2)").lines[-1]


def test_changed_marker_and_missing_suggestion():
    assert verify(regex("a", broken=True), "a", Examples(("a",))).state == FAILED
    assert "não sugeriu" in verify(regex(""), "a").title


def test_invisible_character_is_told():
    assert "1 caractere(s) invisível" in verify(regex("a\u200b"), "a").lines[0]


def test_cancel_goes_up():
    cancel = threading.Event()
    timer = threading.Timer(0.7, cancel.set)
    timer.start()
    with pytest.raises(RegexCancelled):
        verify(regex(BAD), "a", Examples((TRAP,)), cancel=cancel)
    timer.join()


def test_sql_is_never_approved_nor_run(monkeypatch):
    monkeypatch.setattr(suggestion.tester, "run_process", lambda *_, **__: pytest.fail("executou"))
    for kind in ("sql", ""):
        result = verify(Review(kind, "ok", suggestion="DELETE FROM a"), "x", EXAMPLES, "x")
        assert result.state == UNCHECKED and "DELETE sem WHERE" in result.lines[0]


@pytest.mark.parametrize(
    "text",
    [
        "DELETE FROM a",
        "delete\nfrom a -- where id = 1",
        "DELETE FROM a WHERE id = 1; UPDATE a SET b = 'where'",
        "UPDATE a SET b = (SELECT c FROM d WHERE d.id = 1)",
        "WITH x AS (DELETE FROM a RETURNING *) SELECT * FROM x WHERE id = 1",
        "WITH x AS (SELECT 1 WHERE true) DELETE FROM a",
        "DELETE FROM a /* where",
    ],
)
def test_sql_without_where(text):
    assert len(sql_alerts(text)) == 1


@pytest.mark.parametrize(
    "text",
    [
        "DELETE FROM a WHERE id = 1",
        "UPDATE a SET b = 1 WHERE id IN (SELECT id FROM c)",
        "SELECT * FROM a FOR UPDATE",
        "INSERT INTO a VALUES (1) ON CONFLICT (id) DO UPDATE SET b = 2",
        "INSERT INTO a VALUES (1) ON DUPLICATE KEY UPDATE b = 2",
        "SELECT 'DELETE FROM a'",
        "CREATE TABLE a (b int REFERENCES c ON DELETE CASCADE)",
        ")",
    ],
)
def test_sql_without_alarm(text):
    assert sql_alerts(text) == ()


@pytest.mark.parametrize("piece", ["(", ")", "update ", "delete ", "/*", "'", "delete from a;"])
def test_hostile_sql_is_quick(piece):
    start = time.perf_counter()
    sql_alerts(piece * (40_000 // len(piece)))
    assert time.perf_counter() - start < 2
