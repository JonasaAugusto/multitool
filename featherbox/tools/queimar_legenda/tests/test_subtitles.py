"""Leitura das legendas e o ASS gerado, sem ffmpeg."""

import codecs

import pytest

from .. import subtitles
from ..subtitles import SubtitleError

PHRASE = "Ação, coração, você: “às vezes” — ü ñ €"
STYLE = {"font": "Noto Sans", "size": 5.5}


@pytest.fixture
def save(tmp_path):
    def write(content, name="legenda.srt", encoding="utf-8"):
        path = tmp_path / name
        path.write_bytes(content if isinstance(content, bytes) else content.encode(encoding))
        return path

    return write


def srt(*texts):
    return "\n\n".join(
        f"{n}\n00:00:{n:02},000 --> 00:00:{n:02},900\n{text}" for n, text in enumerate(texts, 1)
    )


def build(subtitle, width=1920, height=1080, **options):
    return subtitles.write_ass(subtitle, width, height, **STYLE | options)


def spoken(output):
    """O campo de texto de cada fala do ASS gerado."""
    return [line.split(",", 9)[9] for line in output.split("\n") if line.startswith("Dialogue: ")]


@pytest.mark.parametrize(
    "encoding, bom, name",
    [
        ("utf-8", b"", "UTF-8"),
        ("utf-8", codecs.BOM_UTF8, "UTF-8"),
        ("utf-16-le", codecs.BOM_UTF16_LE, "UTF-16"),
        ("utf-16-be", codecs.BOM_UTF16_BE, "UTF-16"),
        ("cp1252", b"", "Windows-1252"),
    ],
)
@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
def test_encodings(save, encoding, bom, name, newline):
    path = save(bom + srt(PHRASE, "fim").replace("\n", newline).encode(encoding))
    subtitle = subtitles.read(path)
    assert subtitle.encoding == name and subtitle.kind == "srt" and not subtitle.notes
    assert subtitle.cues == ((1.0, 1.9), (2.0, 2.9))
    assert spoken(build(subtitle)) == [PHRASE, "fim"]


@pytest.mark.parametrize(
    "text, expected",
    [
        ("{chaves}", r"\{chaves\}"),
        (r"C:\Nova\n", "C:\\\u2060Nova\\\u2060n"),
        (r"{\Usuários}", "\\{\\\u2060Usuários\\}"),
        (r"a\{b", "a\\\u2060\\{b"),
        (r"{\an8}No <i>alto</i>", r"{\an8}No {\i1}alto{\i0}"),
        (r"{\an8\fs90\pos(1,2)}x", r"{\an8}x"),
        (r"{\pos(10,20)}x{\t(\fs90)}", "x"),
        (r"{\fnArial}{\c&HFF&}x", "x"),
        ('<font color="#FF8000">x</font>', r"{\c&H0080FF&}x{\c}"),
        ('<font color="red" face="a">x</font>', r"{\c&H0000FF&}x{\c}"),
        ("<font color='{x}'>x", "x"),
        ("1 < 2 <3 <x>", "1 < 2 <3 <x>"),
        ("uma\nduas", r"uma\Nduas"),
        ("uma\n\ntrês", r"uma\N\Ntrês"),
        ("a\x00b".replace("\x00", "\x01"), "ab"),
        ("[Fonts]\nfontname: x", r"[Fonts]\Nfontname: x"),
    ],
)
def test_srt_text_is_text(save, text, expected):
    assert spoken(build(subtitles.read(save(srt(text, "fim"))))) == [expected, "fim"]


def test_ignored_effects_are_told(save):
    assert "efeitos" in subtitles.read(save(srt(r"{\pos(1,2)}x"))).notes[0]
    assert not subtitles.read(save(srt(r"{\an8}x {\Usuários} {y}"))).notes


def test_numbers_are_text_unless_they_count_the_next_line(save):
    assert spoken(build(subtitles.read(save(srt("42", "10\n9"))))) == ["42", r"10\N9"]


def test_overlapped_unsorted_and_backwards_times(save):
    text = (
        "1\n00:00:05,000 --> 00:00:08,000\nb\n\n2\n0:00:01,5 --> 00:00:06,000 X1:10\na\n\n"
        "3\n00:00:09,000 --> 00:00:08,000\nerrada\n\n4\n01:00:00,000 --> 01:00:00,999\nc"
    )
    subtitle = subtitles.read(save(text))
    assert subtitle.cues == ((1.5, 6.0), (5.0, 8.0), (3600.0, 3600.999))
    assert "ignoradas: 1" in subtitle.notes[0] and "Posição" in subtitle.notes[1]
    output = build(subtitle)
    assert spoken(output) == ["b", "a", "c"]
    assert "Dialogue: 0,1:00:00.00,1:00:01.00," in output


def test_vtt(save):
    text = (
        "WEBVTT - título\n\nSTYLE\n::cue { color: red }\n\nNOTE nada\n\nnome\n"
        "00:01.000 --> 00:02.000 line:0\n<v Ana>Oi &amp; {tchau} &#10;<c.x>C:\\N</c> <b>já</b>"
        "<00:01.500>\n\noutro nome\n00:01:03.000 --> 00:01:04.000\n&lt;i&gt; é texto\n"
    )
    subtitle = subtitles.read(save(text, "a.vtt"))
    assert subtitle.kind == "vtt" and subtitle.cues == ((1.0, 2.0), (63.0, 64.0))
    assert "quem fala" in subtitle.notes[0]
    assert spoken(build(subtitle)) == [
        "Oi & \\{tchau\\} \\NC:\\\u2060N {\\b1}já{\\b0}",
        "<i> é texto",
    ]


def test_content_decides_the_kind(save):
    assert subtitles.read(save("WEBVTT\n\n00:01.000 --> 00:02.000\nx", "a.srt")).kind == "vtt"


@pytest.mark.parametrize(
    "width, height, points", [(1920, 1080, "59.40"), (1080, 1920, "59.40"), (640, 360, "19.80")]
)
def test_size_follows_the_smaller_side(save, width, height, points):
    output = build(subtitles.read(save(srt("x"))), width, height)
    assert f"PlayResX: {width}\nPlayResY: {height}\n" in output
    assert f"Style: Default,Noto Sans,{points}," in output


@pytest.mark.parametrize(
    "options, reason",
    [
        ({"font": "Arial,99"}, "fonte"),
        ({"font": "Arial\n[Fonts]"}, "fonte"),
        ({"font": "Arial\u2028x"}, "fonte"),
        ({"font": "{Arial"}, "fonte"),
        ({"font": "a" * 65}, "64"),
        ({"font": " "}, "64"),
        ({"size": 1.9}, "tamanho"),
        ({"size": 15.1}, "tamanho"),
        ({"size": float("nan")}, "tamanho"),
        ({"position": "meio"}, "posição"),
    ],
)
def test_bad_style(save, options, reason):
    with pytest.raises(SubtitleError, match=reason):
        build(subtitles.read(save(srt("x"))), **options)


@pytest.mark.parametrize(
    "content, name, reason",
    [
        (b"", "a.srt", "nenhuma fala"),
        ("só um texto", "a.srt", "nenhuma fala"),
        (srt("x"), "a.txt", "Escolha uma legenda"),
        (b"1\n00:00:01,000 --> 00:00:02,000\n\x81\x8d", "a.srt", "UTF-8"),
        ("a\0b", "a.srt", "UTF-8"),
        (codecs.BOM_UTF16_LE + b"a", "a.srt", "UTF-8"),
        (b"a" * 5_000_001, "a.srt", "5 MB"),
        ("00:00:01,000 --> 00:00:02,000\nx\n" * 20_001, "a.srt", "20.000"),
    ],
)
def test_refused(save, content, name, reason):
    with pytest.raises(SubtitleError, match=reason):
        subtitles.read(save(content, name))


def test_missing_file_and_folder(tmp_path):
    with pytest.raises(SubtitleError, match="não foi encontrada"):
        subtitles.read(tmp_path / "a.srt")
    (tmp_path / "b.srt").mkdir()
    with pytest.raises(SubtitleError, match="ler a legenda"):
        subtitles.read(tmp_path / "b.srt")
