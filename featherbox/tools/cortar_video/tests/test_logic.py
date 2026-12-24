"""Leitura dos quadros-chave e plano do corte, sem ffmpeg."""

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


def source(**changes) -> logic.Source:
    values = {"info": info(), "keyframes": (0.0, 5.0, 10.0, 15.0), "copy_problem": ""}
    return logic.Source(**(values | changes))


# -- leitura --
def test_keyframes_count_from_the_start_of_the_file():
    found = logic._source(
        info("a.ts", "mpegts", 1.5), [(1.5, "K__"), (1.7, "___"), (1.6, "___"), (6.5, "K__")]
    )
    assert found.keyframes == (0.0, 5.0)
    assert found.times == pytest.approx((0.0, 0.2, 0.1, 5.0))
    assert found.copy_problem == ""


def test_hidden_packets_are_not_cut_points():
    found = logic._source(info(), [(-2.0, "KD_"), (0.0, "___"), (3.0, "K__"), (3.1, "_D_")])
    assert found.keyframes == (3.0,)
    with pytest.raises(logic.CutError, match="anterior"):  # a imagem do zero depende da escondida
        logic.plan(found, 0, 4)
    assert logic.plan(found, 0, 4, snap="seguinte").start == 3.0


@pytest.mark.parametrize(
    "file, packets, reason",
    [
        (info("a.mp4"), [(None, "K__")], "instante"),
        (info("a.mp4"), [], "instante"),
        (info("a.mp4"), [(0.0, "___")], "quadros-chave"),
        (info("a.avi", "avi"), [(0.0, "K__")], "formato"),
        (info("a.mp4", "matroska,webm"), [(0.0, "K__")], "formato"),
    ],
)
def test_reason_not_to_copy(file, packets, reason):
    found = logic._source(file, packets)
    assert reason in found.copy_problem
    with pytest.raises(logic.CutError, match="corte exato"):
        logic.plan(found, 1, 2)
    assert logic.plan(found, 1, 2, exact=True).start == 1


# -- plano --
def test_the_two_neighbouring_keyframes():
    before = logic.plan(source(), 7, 12)
    after = logic.plan(source(), 7, 12, snap="seguinte")
    assert (before.start, before.earlier, before.later) == (5.0, 5.0, 10.0)
    assert (after.start, after.earlier, after.later) == (10.0, 5.0, 10.0)
    assert "continua no vídeo" in before.notes[0] and "00:00:05,000" in before.notes[0]
    assert "fica de fora" in after.notes[0]


@pytest.mark.parametrize("snap", logic.SNAPS)
@pytest.mark.parametrize("asked", [5.0, 5.0004, 4.9996])  # a tela mostra só milésimos
def test_on_a_keyframe_nothing_moves(snap, asked):
    found = logic.plan(source(), asked, 12, snap=snap)
    assert (found.start, found.notes) == (5.0, ())


def test_no_keyframe_before_the_end():
    with pytest.raises(logic.CutError, match="corte exato"):
        logic.plan(source(), 6, 9, snap="seguinte")


@pytest.mark.parametrize(
    "start, end", [(5, 5), (6, 5), (-1, 5), (20, 21), (1, 21), (float("nan"), 5), (1, float("inf"))]
)
def test_invalid_times(start, end):
    for exact in (False, True):
        with pytest.raises(logic.CutError):
            logic.plan(source(), start, end, exact=exact)


def test_exact_starts_where_asked_and_warns():
    streams = (track(hdr=True), track("subtitle"), track("data"))
    found = logic.plan(source(info=info("a.mp4", "mp4", 0.0, *streams)), 7, 12, exact=True)
    text = " ".join(found.notes)
    assert (found.start, found.end) == (7, 12)
    assert all(word in text for word in ("recodifica", "HDR", "legendas", "GPS"))


def test_end_stops_before_a_frame_that_needs_a_later_one():
    # Ordem do arquivo: o quadro de 0,4 vem antes dos de 0,1 a 0,3, que dependem dele.
    times = (0.0, 0.4, 0.1, 0.2, 0.3, 0.8, 0.5, 0.6, 0.7)
    found = logic.plan(source(keyframes=(0.0,), times=times), 0, 0.65)
    assert found.end == 0.5
    assert "termina em 00:00:00,500" in found.notes[0]
    assert logic._shown_times(source(keyframes=(0.0,), times=times), found) == list(times[:5])


def test_frames_shown_before_the_keyframe_are_not_of_the_cut():
    times = (0.0, 0.1, 0.4, 0.2, 0.3, 0.5)  # GOP aberto: 0,2 e 0,3 vêm depois do quadro-chave
    opened = source(keyframes=(0.0, 0.4), times=times)
    assert logic._shown_times(opened, logic.plan(opened, 0.4, 1)) == [0.4, 0.5]


def test_image_that_begins_after_the_sound():
    late = source(keyframes=(0.02, 5.0), times=(0.02, 5.0))
    assert logic.plan(late, 0, 6).start == 0.0


def test_suggested_name():
    assert logic.suggested_name(source(), logic.plan(source(), 7, 12)) == (
        "a (00-00-05 a 00-00-12).mp4"
    )
    ts = source(info=info("b.ts", "mpegts"))
    assert logic.suggested_name(ts, logic.plan(ts, 7, 12, exact=True)).endswith(".mp4")
