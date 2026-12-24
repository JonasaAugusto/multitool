"""O winsound é trocado: nenhum teste toca som."""

import sys
from pathlib import Path
from types import SimpleNamespace

from .. import player


def test_plays_without_waiting_and_stops(monkeypatch):
    calls = []
    fake = SimpleNamespace(
        SND_FILENAME=1, SND_ASYNC=2, SND_NODEFAULT=4, PlaySound=lambda *call: calls.append(call)
    )
    monkeypatch.setitem(sys.modules, "winsound", fake)
    player.play(Path("a.wav"))
    player.stop()
    assert calls == [("a.wav", 7), (None, 0)]


def test_only_where_windows_plays(monkeypatch):
    monkeypatch.setattr(player.importlib.util, "find_spec", lambda _name: None)
    assert not player.available()
