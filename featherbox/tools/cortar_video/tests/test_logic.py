"""Leitura dos quadros-chave, sem ffmpeg."""

from pathlib import Path

import pytest

from featherbox_kit import media

from .. import logic


def track(kind: str = "video", **changes) -> media.Stream:
    values = {
        **{"index": 0, "kind": kind, "codec": "h264", "start": 0.0, "width": 320, "height": 240},
        **{"rotation": 0, "pix_fmt": "yuv420p", "hdr": False, "attached_pic": False},
        **{"channels": 0, "sample_rate": 0, "language": ""},
    }
    return media.Stream(**(values | changes))


def info(name: str = "a.mp4", container: str = "mov,mp4,m4a", start: float = 0.0, *streams):
    return media.Info(Path(name), container, start, 20.0, 1000, streams or (track(),))


# -- leitura --
def test_keyframes_count_from_the_start_of_the_file():
    found = logic._source(
        info("a.ts", "mpegts", 1.5), [(1.5, "K__"), (1.7, "___"), (1.6, "___"), (6.5, "K__")]
    )
    assert found.keyframes == (0.0, 5.0)
    assert found.times == pytest.approx((0.0, 0.2, 0.1, 5.0))
    assert found.copy_problem == ""


def test_hidden_packets_are_not_keyframes():
    found = logic._source(info(), [(-2.0, "KD_"), (0.0, "___"), (3.0, "K__"), (3.1, "_D_")])
    assert found.keyframes == (3.0,)
