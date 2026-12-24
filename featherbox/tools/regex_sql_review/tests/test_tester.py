"""Regex testada em processos de verdade."""

import ctypes
import multiprocessing
import sys
import threading
import time

import pytest

from .. import tester
from ..tester import Examples, RegexCancelled, RegexError, RegexTimeout, try_regex

BAD = "(a+)+$"
TRAP = "a" * 40 + "b"


def alive(pid):
    """O processo ainda roda? Pergunta ao Windows, não ao multiprocessing."""
    if sys.platform != "win32":
        return any(child.pid == pid for child in multiprocessing.active_children())
    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        return False
    try:
        return kernel.WaitForSingleObject(ctypes.c_void_p(handle), 0) == 0x102  # WAIT_TIMEOUT
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))


@pytest.fixture
def pids(monkeypatch):
    """Os processos abertos no teste, anotados assim que avisam que começaram."""
    seen = []
    original = tester.run_process

    def run(target, task, *, on_message, **options):
        def noted(kind, value):
            seen.extend(
                child.pid
                for child in multiprocessing.active_children()
                if child.pid not in seen and alive(child.pid)
            )
            on_message(kind, value)

        return original(target, task, on_message=noted, **options)

    monkeypatch.setattr(tester, "run_process", run)
    return seen


@pytest.fixture(autouse=True)
def no_child_left():
    yield
    assert not multiprocessing.active_children()


@pytest.fixture
def no_process(monkeypatch):
    monkeypatch.setattr(tester, "run_process", lambda *_, **__: pytest.fail("abriu processo"))


def test_catastrophic_regex_is_killed(pids):
    start = time.monotonic()
    with pytest.raises(RegexTimeout, match="passou de 2 segundos.*retrocesso catastrófico"):
        try_regex(BAD, TRAP)
    assert time.monotonic() - start < 5
    assert len(pids) == 1 and not alive(pids[0])


def test_second_limit_does_not_depend_on_the_warning(monkeypatch):
    monkeypatch.setattr(tester, "START_SECONDS", 1.5)
    start = time.monotonic()
    with pytest.raises(RegexTimeout):
        try_regex(BAD, TRAP, seconds=60)
    assert time.monotonic() - start < 5


def test_positions_groups_and_names():
    result = try_regex(r"(\d+)-(?P<ano>\d{4})", "nota 12-2025, 7-2026")
    first, second = result.matches
    assert (first.start, first.end, first.text) == (5, 12, "12-2025")
    assert first.groups == ("12", "2025") and first.names == {"ano": "2025"}
    assert second.text == "7-2026" and not result.more and 0 <= result.seconds < 1


def test_group_that_did_not_take_part():
    assert try_regex("(a)|(b)", "b").matches[0].groups == (None, "b")


def test_empty_match_does_not_loop():
    result = try_regex("a*", "baa")
    assert [(m.start, m.end) for m in result.matches] == [(0, 0), (1, 3), (3, 3)]


@pytest.mark.parametrize(
    "pattern,expected",
    [
        ("(", "posição 1: falta fechar um parêntese"),
        ("ab[c", "posição 3: falta fechar um colchete"),
        ("*a", "não há o que repetir"),
        (r"(?<=a+)b", "tamanho fixo"),
        ("(?<ano>a)", "não aceita"),
        ("a{99999999999}", "grande ou aninhada demais"),
    ],
)
def test_invalid_regex_in_portuguese(pattern, expected):
    with pytest.raises(RegexError) as caught:
        try_regex(pattern, "abc")
    assert expected in str(caught.value) and not isinstance(caught.value, RegexTimeout)


@pytest.mark.parametrize(
    "flag,pattern,sample",
    [("i", "abc", "ABC"), ("m", "^b$", "a\nb\nc"), ("s", "a.b", "a\nb"), ("x", "a b # fim", "ab")],
)
def test_options(flag, pattern, sample):
    assert not try_regex(pattern, sample).matches
    assert len(try_regex(pattern, sample, (flag,)).matches) == 1


def test_limits_of_the_answer():
    result = try_regex("a", "a" * 501)
    assert len(result.matches) == 500 and result.more
    assert not try_regex("a", "a" * 500).more
    long = try_regex("(b+)", "b" * 1000).matches[0]
    assert (long.end, len(long.text), len(long.groups[0])) == (1000, 200, 200)


@pytest.mark.parametrize(
    "pattern,sample,flags",
    [
        ("", "a", ()),
        ("a" * (tester.MAX_PATTERN + 1), "a", ()),
        ("a", "a" * (tester.MAX_SAMPLE + 1), ()),
        ("a", "a", ("z",)),
    ],
)
def test_refused_without_a_process(no_process, pattern, sample, flags):
    with pytest.raises(RegexError):
        try_regex(pattern, sample, flags)


def test_cancel_ends_at_once(pids):
    cancel = threading.Event()
    stopped = []

    def stop():
        while not pids:
            time.sleep(0.01)
        time.sleep(0.2)
        stopped.append(time.monotonic())
        cancel.set()

    thread = threading.Thread(target=stop)
    thread.start()
    with pytest.raises(RegexCancelled):
        try_regex(BAD, TRAP, cancel=cancel, seconds=30)
    assert time.monotonic() - stopped[0] < 1
    thread.join()
    assert not alive(pids[0])


def test_timeout_leaves_the_event_of_the_caller_alone():
    cancel = threading.Event()
    with pytest.raises(RegexTimeout):
        try_regex(BAD, TRAP, cancel=cancel, seconds=0.3)
    assert not cancel.is_set()


def test_examples_say_which_failed():
    examples = tester.read_examples("12\n\nabc\r\n 7 ", "x\n99")
    assert examples == Examples(("12", "abc", " 7 "), ("x", "99"))
    result = tester.check(r"\d+", examples, "1 e 2")
    assert [str(failure) for failure in result.failures] == [
        "Deveria casar e não casou: “abc”",
        "Não deveria casar e casou “99” em “99”",
    ]
    assert len(result.sample.matches) == 2


def test_example_that_hangs_is_pointed_out():
    with pytest.raises(RegexTimeout) as caught:
        tester.check(BAD, Examples(("a", "aa", TRAP, "aaa")))
    assert caught.value.index == 2


def test_each_example_has_its_own_time():
    examples = Examples(tuple(f"texto {number}" for number in range(tester.MAX_EXAMPLES)))
    start = time.monotonic()
    assert not tester.check("texto", examples).failures
    assert time.monotonic() - start > tester.SECONDS  # só as pausas já passam do limite de um


def test_too_many_examples():
    with pytest.raises(RegexError, match="demais"):
        tester.read_examples("a\n" * 60, "b\n" * 60)


def test_compare():
    text = tester.compare(r"\d+", r"\d{2,}", "1 22 333")
    assert text == "A menos (1): “1” (0–1)"
    text = tester.compare("b", "[bc]", "abc")
    assert text == "A mais (1): “c” (2–3)"
    assert tester.compare("a", "[a]", "aba") == "Casa os mesmos trechos que a original."
    assert "Nem a original" in tester.compare("x", "y", "aba")
    assert "grupos capturados mudaram" in tester.compare("(a)b", "a(b)", "ab")
    assert "e mais 3" in tester.compare("x", "a", "a" * 8)


def test_hidden_characters_are_shown_as_codes():
    assert tester.visible("a\n\u202eb\x1b") == "a\\n\\u202eb\\u001b"
    assert tester.shorten("a" * 100).endswith("…") and len(tester.shorten("a" * 100)) == 60
