"""Leitura das legendas e o ASS gerado, sem ffmpeg."""

import codecs

import pytest

from .. import subtitles
from ..subtitles import SubtitleError

PHRASE = "Ação, coração, você: “às vezes” — ü ñ €"
STYLE = {"font": "Noto Sans", "size": 5.5}
ASS = """\
[Script Info]
; comentário
Title: qualquer
PlayResX: 640
PlayResY: 360

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, Alignment, Encoding
Style: Default,Arial,20,&H00FFFFFF,2,1
Style: Placa,Georgia,30,&H0000FFFF,8,1

[Fonts]
fontname: mal.ttf
!!!!

[Graphics]
filename: mal.bmp

[Events]
Format: Layer, Start, End, Style, Text
Comment: 0,0:00:01.00,0:00:02.00,Default,não aparece
Dialogue: 0,0:00:03.00,0:00:04.50,Placa,{\\fnGeorgia\\fs40\\fscx90\\an7}Olá, mundo
Dialogue: 1,0:00:01.00,0:00:02.00,Default,Ação, sim
"""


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
    assert subtitles.read(save(ASS, "a.srt")).kind == "ass"
    assert subtitles.read(save(srt("[Events]"), "a.ass")).kind == "srt"


def test_ass_keeps_styles_but_not_embedded_files(save):
    subtitle = subtitles.read(save(ASS, "a.ass"))
    assert subtitle.cues == ((1.0, 2.0), (3.0, 4.5))
    assert "por segurança" in subtitle.notes[0]
    output = build(subtitle)
    assert "Georgia,30," in output and "PlayResY: 360" in output
    assert spoken(output) == [r"{\fnGeorgia\fs40\fscx90\an7}Olá, mundo", "Ação, sim"]
    for forbidden in ("[Fonts]", "[Graphics]", "mal.", "!!!!", "Comment", "Title"):
        assert forbidden not in output


@pytest.mark.parametrize(
    "header", ["[fonts]", " [FONTS]", "[Fonts] x", "\x0b[Fonts]", "\x01[Fonts]", "[Outra]"]
)
def test_disguised_sections(save, header):
    output = build(subtitles.read(save(ASS + f"{header}\nfontname: a.ttf\n#$%&\n", "a.ass")))
    assert "a.ttf" not in output and "#$%&" not in output
    sections = [line for line in output.split("\n") if line.lstrip().startswith("[")]
    assert sections == ["[Script Info]", "[V4+ Styles]", "[Events]"]


def test_ass_with_my_style(save):
    output = build(subtitles.read(save(ASS, "a.ass")), keep_original=False, position="topo")
    styles = [line for line in output.split("\n") if line.startswith("Style: ")]
    assert styles == [
        "Style: Default,Noto Sans,19.80,&H00FFFFFF,8,1",
        "Style: Placa,Noto Sans,19.80,&H0000FFFF,8,1",
    ]
    assert spoken(output)[0] == r"{\fscx90\an7}Olá, mundo"


def test_ssa_alignment(save):
    text = ASS.replace("V4+", "V4").replace("Layer", "Marked").replace(": 1,0:", ": Marked=0,0:")
    output = build(subtitles.read(save(text, "a.ssa")), keep_original=False, position="topo")
    assert "[V4 Styles]" in output and "Placa,Noto Sans,19.80,&H0000FFFF,6," in output
    assert "Dialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,Ação, sim" in output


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
        ("[Events]\n" + "Dialogue: 0,0:0:1.0,0:0:2.0,,,,,,,x\n" * 20_001, "a.ass", "20.000"),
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


# -- palavra mais larga que a imagem --
SQUARE = {"width": 100, "height": 100, "size": 10}  # cabem 8,8 letras de largura 1


def fitted(save, *texts, width=1.0):
    subtitle = subtitles.read(save(srt(*texts)))
    letters = subtitles.wide_letters(subtitle, **SQUARE)
    return letters, spoken(build(subtitle, **SQUARE, widths=dict.fromkeys(letters, width)))


def test_only_the_line_with_the_wide_word_gets_smaller(save):
    letters, lines = fitted(save, "curta e outra", "é {<i>abcdefgh</i>")
    assert letters == set("{abcdefgh")
    assert lines == ["curta e outra", "{\\fs9.78}é \\{{\\i1}abcdefgh{\\i0}"]


def test_a_huge_word_is_broken_without_losing_letters(save):
    word = "0123456789" * 4
    _, [line] = fitted(save, f"veja {word}\nfim")
    assert line.startswith("{\\fs7.00}veja 012345678901\\N2345")
    assert line.replace("\\N", "") == f"{{\\fs7.00}}veja {word}fim"


def test_loose_accents_stay_with_the_letter(save):
    _, [line] = fitted(save, "e\u0301" * 30)
    assert "\\N" in line and "\\N\u0301" not in line


def test_what_fits_is_not_changed(save):
    letters, lines = fitted(save, "abcdefghijkl", width=0.5)
    assert letters and lines == ["abcdefghijkl"]
    assert not subtitles.wide_letters(subtitles.read(save(ASS, "a.ass")), **SQUARE)


def test_words_to_measure_in_ass():
    head = (
        "[Script Info]\nPlayResX: 100\nPlayResY: 100\n[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, ScaleX\nStyle: Default,Arial,10,100\n"
        "Style: Larga,Georgia,20,200\n[Events]\nFormat: Start, End, Style, Text\n"
    )

    def words(text, style="Default"):
        line = f"Dialogue: 0:00:01.00,0:00:02.00,{style},{text}\n"
        return subtitles.long_words(head + line, 100, 100)

    assert words("dez letras") == words("0123456789") == words("01234\\N56789 0") == []
    assert words("a 01234567890, b") == [[("Arial", "01234567890,", 10.0)]]
    assert words("012", "Larga") == [[("Georgia", "012", 2.5)]]
    assert words("012", "Outra") == []  # estilo que não existe: vale o padrão
    assert words("{\\fnX\\fs50\\fsp9}012 {\\fs}012") == [[("X", "012", 2.0)]]
    assert words("{\\p1}m 0 0 l 0123456789012") == []
    assert subtitles.too_wide("ab", {"a": 1.0, "b": 0.5}, 1.4)
    assert not subtitles.too_wide("ab\u0301", {"a": 1.0, "b": 0.5}, 1.6)
