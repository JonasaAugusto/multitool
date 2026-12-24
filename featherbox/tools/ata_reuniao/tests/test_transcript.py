import pytest

from .. import transcript
from ..transcript import TranscriptError, clock, decode, parse

SRT = """1
00:00:01,000 --> 00:00:03,500
Bom dia a todos.

2
00:00:04,000 --> 00:00:06,000
Vamos começar
pela pauta.
"""


def summary(result):
    return [(line.start, line.end, line.text) for line in result.lines]


def squeezed(text):
    return "".join(text.split())


def said(result):
    return squeezed("".join(line.text for line in result.lines))


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (None, "sem horário"),
        (0, "00:00:00"),
        (59.999, "00:00:59"),
        (4325, "01:12:05"),
        (360000, "100:00:00"),
    ],
)
def test_clock(seconds, expected):
    assert clock(seconds) == expected


@pytest.mark.parametrize(
    "text",
    [
        SRT,
        "\ufeff" + SRT,
        SRT.replace("\n", "\r\n"),
        SRT.replace("\n", "\r"),
        SRT.replace(",", "."),
        SRT.replace("00:00:0", "0:00:0"),
        SRT.replace("1\n00", "00").replace("2\n00", "00"),
        SRT.replace("\n\n", "\n"),
        SRT.replace("\n\n", "\n\n\n\n"),
        SRT.replace("Bom dia", "<i>Bom</i> <font color='red'>dia</font>"),
        SRT.replace("Bom dia", r"{\an8}Bom dia"),
        SRT.replace("03,500", "03,500 X1:10 Y1:-5"),
    ],
)
def test_srt_variants_read_the_same(text):
    result = parse(text, "reuniao.srt")
    assert summary(result) == [
        (1.0, 3.5, "Bom dia a todos."),
        (4.0, 6.0, "Vamos começar pela pauta."),
    ]
    assert [line.id for line in result.lines] == [1, 2]
    assert (result.kind, result.source, result.warnings) == ("srt", "reuniao.srt", ())
    assert not any(line.speaker for line in result.lines)


def test_srt_keeps_numbers_and_arrows_that_are_speech():
    text = SRT.replace("pela pauta.", "42\n\n10 --> 20 pessoas\n\nfim")
    assert parse(text).lines[1].text == "Vamos começar 42 10 --> 20 pessoas fim"


def test_srt_without_numbers_keeps_a_number_said_before_the_next_time():
    text = "00:00:01,0 --> 00:00:02,0\nQuantos?\n42\n00:00:03,0 --> 00:00:04,0\nCerto.\n"
    assert [line.text for line in parse(text).lines] == ["Quantos? 42", "Certo."]


def test_srt_text_on_the_time_line_is_not_lost():
    result = parse("1\n00:00:01,000 --> 00:00:02,000 Decisão: pague\nhoje\n")
    assert summary(result) == [(1.0, 2.0, "Decisão: pague hoje")]


def test_srt_broken_time_keeps_the_text_and_says_the_line():
    result = parse(SRT.replace("00:00:04,000", "00:00:0x"), "a.srt")
    assert result.lines[0].start == 1.0
    assert (result.lines[1].start, result.lines[1].end) == (None, None)
    assert result.lines[1].text.endswith("Vamos começar pela pauta.")
    assert len(result.warnings) == 1
    assert "Linha 6" in result.warnings[0]


def test_srt_time_that_does_not_exist_has_no_time():
    result = parse(SRT.replace("00:00:04,000", "00:75:04,000"))
    assert result.lines[1].start is None
    assert result.lines[1].text == "00:75:04,000 --> 00:00:06,000 Vamos começar pela pauta."
    assert "Linha 6" in result.warnings[0]


def test_srt_end_before_start_keeps_the_start():
    result = parse(SRT.replace("00:00:06,000", "00:00:02,000"))
    assert (result.lines[1].start, result.lines[1].end) == (4.0, None)
    assert "Linha 6" in result.warnings[0]


def test_srt_time_going_back_keeps_the_file_order():
    result = parse(SRT.replace("00:00:01,000", "00:00:05,000").replace("03,500", "09,500"))
    assert [line.start for line in result.lines] == [5.0, 4.0]
    assert "Linha 6" in result.warnings[0] and "volta" in result.warnings[0]


def test_srt_overlapping_lines_are_all_kept():
    result = parse(SRT.replace("00:00:03,500", "00:00:05,500"))
    assert [(line.start, line.end) for line in result.lines] == [(1.0, 5.5), (4.0, 6.0)]
    assert result.warnings == ()


def test_srt_text_before_the_first_time_and_empty_cue_are_reported():
    result = parse("Abertura\n\n" + SRT + "\n3\n00:00:07,000 --> 00:00:08,000\n\n")
    assert summary(result)[0] == (None, None, "Abertura")
    assert len(result.lines) == 3
    assert "Linha 1:" in result.warnings[0]
    assert result.warnings[1].endswith("deixados de fora: 1.")


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "cp1252", "utf-16"])
def test_decode_keeps_accents(encoding):
    text = "Decisão: “ação” é já — não"
    assert decode(text.encode(encoding)) == text


def test_one_broken_byte_does_not_garble_the_other_accents():
    text = decode("ação é decisão ".encode() + b"\xff" + SRT.encode())
    assert text.startswith("ação é decisão \ufffd")
    assert "ilegíveis" in parse(text).warnings[0]


@pytest.mark.parametrize(
    "data", [b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR", b"\x01\x02\x03\x81\x8d", b"MZ\0"]
)
def test_binary_is_refused(data):
    with pytest.raises(TranscriptError, match="não parece ser texto"):
        parse(decode(data))


@pytest.mark.parametrize("text", ["", "  \n\n", "\ufeff"])
def test_empty_is_refused(text):
    with pytest.raises(TranscriptError, match="vazia"):
        parse(text)


def test_size_limits(monkeypatch):
    with pytest.raises(TranscriptError, match="5.000.000"):
        parse("a" * (transcript.MAX_CHARS + 1))
    with pytest.raises(TranscriptError, match="grande demais"):
        decode(b"a" * (transcript.MAX_BYTES + 1))
    monkeypatch.setattr(transcript, "MAX_LINES", 1)
    with pytest.raises(TranscriptError, match="falas demais"):
        parse(SRT)


def test_many_warnings_are_summed_up():
    block = "00:00:01,000 --> 00:00:00,500\noi\n\n"
    warnings = parse(block * 50).warnings
    assert len(warnings) == transcript.MAX_WARNINGS + 1
    assert warnings[-1].endswith(": 30.")


def test_long_meeting_keeps_every_line():
    blocks = [
        f"{i}\n{clock(i * 2)},000 --> {clock(i * 2 + 2)},000\nfala {i}\n" for i in range(1, 5401)
    ]
    result = parse("\n".join(blocks))
    assert said(result) == "".join(f"fala{i}" for i in range(1, 5401))
    assert result.lines[-1].start == 10800.0


VTT = """WEBVTT - Reunião
Kind: captions
Language: pt-BR

STYLE
::cue(.a) { color: red; }

NOTE
Isto é um comentário
de duas linhas

abertura-1
00:01.000 --> 00:03.500 align:start position:0%
<v Ana Souza>Bom <c.classe>dia</c> &amp; <i>boas</i>-vindas</v>

00:00:04.000 --> 00:00:06.000
<v.alto Bruno>Se 3 < 5 e a -> b,
<00:00:05.000>tudo&nbsp;certo.

NOTE outro

00:00:07.000 --> 00:00:08.000
Alguém falou.
"""


def test_vtt_reads_times_text_and_marked_people():
    result = parse(VTT, "reuniao.vtt")
    assert summary(result) == [
        (1.0, 3.5, "Bom dia & boas-vindas"),
        (4.0, 6.0, "Se 3 < 5 e a -> b, tudo certo."),
        (7.0, 8.0, "Alguém falou."),
    ]
    assert [line.speaker for line in result.lines] == ["Ana Souza", "Bruno", ""]
    assert (result.kind, result.speakers) == ("vtt", ("Ana Souza", "Bruno"))
    assert result.speakers_confirmed is True
    assert result.warnings == ("Comentários do arquivo (NOTE) deixados de fora: 2.",)


@pytest.mark.parametrize("change", [("\n", "\r\n"), ("WEBVTT", "\ufeffWEBVTT")])
def test_vtt_with_bom_or_crlf(change):
    assert parse(VTT.replace(*change)).lines == parse(VTT).lines


def test_vtt_without_marks_has_nobody():
    result = parse("WEBVTT\n\n00:01.000 --> 00:02.000\nAna: oi\n")
    assert result.lines[0].text == "Ana: oi"
    assert result.lines[0].speaker == ""
    assert result.speakers_confirmed is False


def test_vtt_two_people_in_one_cue_and_text_after_the_mark():
    result = parse("WEBVTT\n\n00:01.000 --> 00:02.000\nantes <v Ana>oi</v> meio <v Bia [RH]>olá\n")
    assert [(line.speaker, line.text) for line in result.lines] == [
        ("", "antes"),
        ("Ana", "oi"),
        ("", "meio"),
        ("Bia (RH)", "olá"),
    ]
    assert {line.start for line in result.lines} == {1.0}


def test_vtt_text_in_odd_places_is_kept_or_reported():
    result = parse(
        "WEBVTT\nDecisão: pague\n\nPrimeira parte\n00:01.000 --> 00:02.000\noi\n\nSTYLE\nlivre\n"
    )
    assert [line.text for line in result.lines] == ["Decisão: pague", "oi STYLE livre"]
    assert any("Linha 4" in warning for warning in result.warnings)


def test_vtt_escaped_marks_are_speech():
    result = parse("WEBVTT\n\n00:01.000 --> 00:02.000\n&lt;v Ana&gt;oi & tchau &naoexiste;\n")
    assert result.lines[0].text == "<v Ana>oi & tchau &naoexiste;"
    assert result.lines[0].speaker == ""


def test_vtt_broken_time_keeps_the_text():
    result = parse("WEBVTT\n\n00:01.0a --> 00:02.000\noi\n\n00:03.000 --> 00:04.000\ntchau\n")
    assert [line.start for line in result.lines] == [None, 3.0]
    assert result.lines[0].text.endswith("oi")
    assert "Linha 3" in result.warnings[0]


@pytest.mark.parametrize("piece", ["<v ", "<v.a", "<c.", "&a", "{\\", "0:", "1 ", "-->"])
def test_hostile_long_line_is_read_in_one_pass(piece):
    head = "WEBVTT\n\n00:01.000 --> 00:02.000\n"
    text = piece * (1_000_000 // len(piece))
    assert said(parse(head + text)) == squeezed(text)


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        ("[00:12:03] Ana: oi", (723.0, None, "Ana: oi")),
        ("(12:03) Ana: oi", (723.0, None, "Ana: oi")),
        ("[75:10] oi", (4510.0, None, "oi")),
        ("[1:02:03.5] oi", (3723.5, None, "oi")),
        ("00:12:03 - Ana: oi", (723.0, None, "Ana: oi")),
        ("00:12:03 oi", (723.0, None, "oi")),
        ("[00:12:03] - Ana: oi", (723.0, None, "Ana: oi")),
        ("[00:01.000 --> 00:05.000]  oi", (1.0, 5.0, "oi")),
        ("[00:00:01 - 00:00:05] oi", (1.0, 5.0, "oi")),
        ("[sem horário] oi", (None, None, "oi")),
        ("14:30 - almoço", (None, None, "14:30 - almoço")),
        ("a --> b", (None, None, "a --> b")),
        ("Decisão: pague", (None, None, "Decisão: pague")),
        ("[risos] oi", (None, None, "[risos] oi")),
        ("- item", (None, None, "- item")),
    ],
)
def test_txt_line(row, expected):
    result = parse(row + "\n", "ata.txt")
    assert summary(result) == [expected]
    assert (result.kind, result.warnings) == ("txt", ())
    assert result.lines[0].speaker == ""


def test_txt_without_time_has_one_line_per_row():
    result = parse("Primeira fala\n\nDecisão: pague\r\nTerceira")
    assert summary(result) == [
        (None, None, "Primeira fala"),
        (None, None, "Decisão: pague"),
        (None, None, "Terceira"),
    ]


def test_txt_time_alone_belongs_to_the_next_line():
    result = parse("00:00:05\nAna: oi\nsem marca\n[00:00:09]\n[00:00:10] fim\n00:00:20\n")
    assert summary(result) == [
        (5.0, None, "Ana: oi"),
        (None, None, "sem marca"),
        (10.0, None, "fim"),
    ]
    assert result.warnings == ("Horários sem nenhum texto, deixados de fora: 2.",)


@pytest.mark.parametrize(
    "row", ["[00:99:03] oi", "(12:7x) oi", "00:12:99 - oi", "[1:2:3:4] oi", "[00:99:03 | Ana] oi"]
)
def test_txt_broken_time_keeps_the_whole_row(row):
    result = parse("abertura\n" + row)
    assert summary(result)[1] == (None, None, row)
    assert "Linha 2" in result.warnings[0]


def test_txt_time_going_back_keeps_the_order():
    result = parse("[00:00:09] a\n[00:00:03] b\n[00:00:04] c")
    assert [line.start for line in result.lines] == [9.0, 3.0, 4.0]
    assert len(result.warnings) == 1 and "Linha 2" in result.warnings[0]


def test_txt_with_the_person_inside_the_mark():
    result = parse("[00:00:09 | Ana Souza] oi\n[00:00:10] Bia: olá")
    assert [(line.speaker, line.text) for line in result.lines] == [
        ("Ana Souza", "oi"),
        ("", "Bia: olá"),
    ]
    assert result.speakers == ("Ana Souza",)


def test_format_comes_from_the_content():
    assert parse(SRT, "nota.txt").kind == "srt"
    assert parse(VTT, "nota.txt").kind == "vtt"
    assert parse("oi", "a.srt").kind == "srt"
    assert said(parse("oi\n\ntudo bem", "a.srt")) == "oitudobem"


def test_every_character_said_survives_in_the_three_formats():
    speech = ["Olá, tudo bem?", "Decisão: pague R$ 10 --> hoje", "42", "“fim” (de) [verdade] ção!"]
    times = [(f"00:00:0{i}", f"00:00:0{i + 1}") for i in range(1, 5)]
    pairs = list(zip(times, speech, strict=True))
    files = [
        "\n".join(f"[{start}] {text}" for (start, _), text in pairs),
        "\n".join(f"{i}\n{a},000 --> {b},000\n{t}\n" for i, ((a, b), t) in enumerate(pairs, 1)),
        "WEBVTT\n\n" + "\n".join(f"{a}.000 --> {b}.000\n{t}\n" for (a, b), t in pairs),
    ]
    for content in files:
        assert said(parse(content)) == squeezed("".join(speech))
