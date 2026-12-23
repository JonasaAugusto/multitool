import ctypes
import sys

import pytest

from ..session import DEFAULT_MINUTES, MINUTES, AutoLock, valid_minutes, windows_locked


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


def unknown():
    return None


# -- prazo --------------------------------------------------------------------------
def test_locks_after_the_time_without_use(clock):
    lock = AutoLock(5, clock=clock, session=unknown)
    assert lock.remaining() == 300 and not lock.should_lock()
    clock.now += 299
    assert lock.remaining() == 1 and not lock.should_lock()
    clock.now += 1
    assert lock.remaining() == 0 and lock.should_lock()


def test_use_restarts_the_time(clock):
    lock = AutoLock(5, clock=clock, session=unknown)
    clock.now += 240
    lock.touch()
    clock.now += 240
    assert not lock.should_lock()
    clock.now += 60
    assert lock.should_lock()


def test_waking_up_after_suspension_locks(clock):
    lock = AutoLock(30, clock=clock, session=unknown)
    clock.now += 8 * 3600
    assert lock.should_lock() and lock.remaining() == 0


def test_shorter_time_applies_at_once(clock):
    lock = AutoLock(30, clock=clock, session=unknown)
    clock.now += 90
    lock.minutes = 1
    assert lock.should_lock()


@pytest.mark.parametrize("answer,locks", [(True, True), (False, False), (None, False)])
def test_locked_windows_session_does_not_wait(clock, answer, locks):
    assert AutoLock(5, clock=clock, session=lambda: answer).should_lock() is locks


@pytest.mark.parametrize("value", [None, 0, 3, -5, 5.0, True, "5", [5], 10**9])
def test_invalid_time_returns_to_the_default(value):
    assert valid_minutes(value) == DEFAULT_MINUTES == 5


def test_offered_times_are_kept():
    assert [valid_minutes(value) for value in MINUTES] == [1, 2, 5, 10, 15, 30]


# -- sessão do Windows --------------------------------------------------------------
class FakeWindows:
    """Imita wtsapi32: devolve um bloco de memória e conta as liberações."""

    def __init__(self, flags=1, level=1, size=232, works=True):
        self.block = ctypes.create_string_buffer(232)
        ctypes.c_uint32.from_buffer(self.block, 0).value = level
        ctypes.c_int32.from_buffer(self.block, 16).value = flags
        self.size, self.works = size, works
        self.queries, self.freed = [], []

    def WTSQuerySessionInformationW(self, server, session, kind, buffer, size):
        self.queries.append((server, session, kind))
        if self.works:
            buffer._obj.value = ctypes.addressof(self.block)
            size._obj.value = self.size
        return int(self.works)

    def WTSFreeMemory(self, buffer):
        self.freed.append(buffer.value)


@pytest.mark.parametrize("flags,expected", [(0, True), (1, False), (-1, None), (7, None)])
def test_session_flags(flags, expected):
    windows = FakeWindows(flags)
    assert windows_locked(windows) is expected
    assert windows.queries == [(None, 0xFFFFFFFF, 25)]
    assert windows.freed == [ctypes.addressof(windows.block)]


@pytest.mark.parametrize("changes", [{"level": 2}, {"size": 16}])
def test_unexpected_answer_is_unknown_and_still_freed(changes):
    windows = FakeWindows(0, **changes)
    assert windows_locked(windows) is None and len(windows.freed) == 1


def test_failed_query_is_unknown():
    windows = FakeWindows(works=False)
    assert windows_locked(windows) is None and windows.freed == []


def test_windows_without_the_function_is_unknown():
    assert windows_locked(object()) is None


@pytest.mark.skipif(sys.platform == "win32", reason="nos outros sistemas")
def test_other_systems_do_not_know():
    assert windows_locked() is None


@pytest.mark.skipif(sys.platform != "win32", reason="consulta o Windows de verdade")
def test_real_query_works_a_thousand_times():
    # A sessão pode estar bloqueada durante o teste; None é o que um servidor sem tela responde.
    answers = {windows_locked() for _ in range(1000)}
    assert answers <= {True, False, None}
