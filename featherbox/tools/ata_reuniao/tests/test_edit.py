import random

import pytest

from .. import transcript
from ..transcript import Line, TranscriptError, from_editable, from_segments, parse, to_editable

WORDS = ["olá", "ação", "[risos]", "(12:03)", "-->", "14:30", "|", "]", "<v Ana>", "- item", "42"]


def meeting():
    return from_segments(
        [
            (1.25, 2.5, " Bom dia."),
            (3.5, 5.0, "Vamos a pauta."),
            (3.75, 6.0, "Certo."),
            (9, 10, "Fim."),
        ]
    )


def content(result):
    return [(transcript.clock(line.start), line.speaker, line.text) for line in result.lines]


def test_segments_become_numbered_lines_without_people():
    result = from_segments([(0.0, 1.0, " Ana:  oi "), (1.0, 2.0, "  "), (2.0, 3.0, "fim")])
    assert result.lines == (Line(1, 0.0, 1.0, "Ana: oi"), Line(2, 2.0, 3.0, "fim"))
    assert (result.kind, result.speakers, result.speakers_confirmed) == ("audio", (), False)
    assert "deixados de fora: 1" in result.warnings[0]


def test_segments_with_impossible_times_keep_the_text():
    result = from_segments(
        [(float("nan"), 1.0, "a"), (-1.0, 1.0, "b"), (5.0, 1.0, "c"), (6.0, float("inf"), "d")]
    )
    assert [(line.start, line.end) for line in result.lines] == [
        (None, None),
        (None, None),
        (5.0, None),
        (6.0, None),
    ]


def test_editable_format():
    text = to_editable(parse("WEBVTT\n\n01:02:03.500 --> 01:02:04.000\n<v Ana>oi\n"))
    assert text == "[01:02:03 | Ana] oi"
    assert to_editable(parse("oi")) == "[sem horário] oi"


@pytest.mark.parametrize("seed", range(200))
def test_round_trip_is_identical(seed):
    rng = random.Random(seed)
    lines = []
    for number in range(1, rng.randint(1, 40) + 1):
        start = None if rng.random() < 0.2 else rng.randrange(0, 11_000_000) / 1000
        end = None if start is None or rng.random() < 0.3 else start + rng.random() * 9
        text = " ".join(rng.choices(WORDS, k=rng.randint(1, 6)))
        lines.append(Line(number, start, end, text, rng.choice(["", "", "Ana Souza", "Bia (RH)"])))
    people = tuple(dict.fromkeys(line.speaker for line in lines if line.speaker))
    before = transcript.Transcript(tuple(lines), "x.vtt", "vtt", people, bool(people))
    text = to_editable(before)
    alone = from_editable(text)
    assert content(alone) == content(before)
    assert to_editable(alone) == text
    after = from_editable(text, before)
    assert after.lines == before.lines
    assert (after.source, after.kind) == (before.source, before.kind)
    assert (after.speakers, after.speakers_confirmed) == (people, bool(people))


def test_deleting_fixing_and_adding_keeps_the_other_times():
    before = meeting()
    copy = before.lines
    rows = to_editable(before).split("\n")
    rows[1] = rows[1].replace("a pauta", "à pauta")
    del rows[0]
    rows.insert(2, "linha nova")
    after = from_editable("\r\n".join(rows) + "\n\n", before)
    assert after.lines == (
        Line(1, 3.5, 5.0, "Vamos à pauta."),
        Line(2, 3.75, 6.0, "Certo."),
        Line(3, None, None, "linha nova"),
        Line(4, 9.0, 10.0, "Fim."),
    )
    assert after.warnings == ()
    assert before.lines == copy == meeting().lines


def test_joining_two_lines_keeps_the_first_time():
    before = meeting()
    text = to_editable(before).replace("\n[00:00:03] Certo.", " Certo.")
    after = from_editable(text, before)
    assert [(line.start, line.text) for line in after.lines] == [
        (1.25, "Bom dia."),
        (3.5, "Vamos a pauta. Certo."),
        (9.0, "Fim."),
    ]


def test_time_typed_by_the_user_is_accepted():
    after = from_editable("[12:03] um\n[1:00:00 | Ana] dois\n[SEM HORÁRIO] três", meeting())
    assert content(after) == [
        ("00:12:03", "", "um"),
        ("01:00:00", "Ana", "dois"),
        ("sem horário", "", "três"),
    ]


@pytest.mark.parametrize("row", ["[00:99:00] oi", "[00:0x:00] oi"])
def test_broken_mark_stays_in_the_text(row):
    after = from_editable(row, meeting())
    assert [(line.start, line.text) for line in after.lines] == [(None, row)]
    assert "Linha 1" in after.warnings[0]


def test_empty_text_has_no_lines_and_huge_text_is_refused():
    assert from_editable("").lines == ()
    assert to_editable(from_segments([])) == ""
    with pytest.raises(TranscriptError, match="grande demais"):
        from_editable("a" * (transcript.MAX_CHARS + 1))


def test_many_lines_in_the_same_second():
    before = from_segments([(1.0, 1.5, f"fala {number}") for number in range(20_000)])
    changed = to_editable(before).replace("fala", "voz")
    assert [line.end for line in from_editable(changed, before).lines] == [1.5] * 20_000
