"""Avisos, estilo e apoio do ffmpeg, sem executar nada."""

import pytest

from featherbox_kit import media

from .. import logic, subtitles

TOOLS = media.Tools("ffmpeg", "ffprobe")
HEAD = "[Parsed_subtitles_2 @ 0000028953d39540] "


def notes(*lines):
    return logic._font_notes("\n".join(HEAD + line for line in lines))


@pytest.mark.parametrize(
    "asked, used",
    [
        ("Noto Sans", "NotoSans-Regular"),
        ("Times New Roman", "TimesNewRomanPSMT"),
        ("MS Gothic", "MS-Gothic"),
        ("arial", "ArialMT"),
    ],
)
def test_the_right_font_is_not_told(asked, used):
    assert notes(f"fontselect: ({asked}, 400, 0) -> {used}, 0, {used}") == ()


def test_swapped_font_is_told_once():
    found = notes(
        "fontselect: (Inexistente, 400, 0) -> ArialMT, 0, ArialMT",
        "fontselect: (Inexistente, 700, 0) -> Arial-BoldMT, 0, Arial-BoldMT",
    )
    assert found == (
        "A fonte “Inexistente” não foi encontrada; no lugar dela, foi usada “ArialMT”.",
    )


def test_missing_letters_are_told():
    found = notes(
        "fontselect: (Noto Sans, 400, 0) -> NotoSans-Regular, 0, NotoSans-Regular",
        "Glyph 0x6F22 not found, selecting one more font for (Noto Sans, 400, 0)",
        "fontselect: (Noto Sans, 400, 0) -> YuGothicUI-Semibold, 2, YuGothicUI-Semibold",
        "Glyph 0x5B57 not found, selecting one more font for (Noto Sans, 400, 0)",
        "failed to find any fallback with glyph 0x5B57 for font: (Noto Sans, 400, 0)",
    )
    assert len(found) == 2 and "YuGothicUI-Semibold" in found[0] and "字" in found[1]


def test_without_ffmpeg_or_libass(monkeypatch):
    monkeypatch.setattr(media, "has_filter", lambda *_: False)
    with pytest.raises(logic.BurnError, match="libass") as error:
        logic.check_support(TOOLS)
    assert media.INSTALL_FFMPEG in str(error.value)

    def missing():
        raise media.MediaError(f"Instale com: {media.INSTALL_FFMPEG}")

    monkeypatch.setattr(media, "find_tools", missing)
    with pytest.raises(logic.BurnError, match="winget"):
        logic.check_support()


def test_the_filter_is_constant():
    assert logic._BURN == "subtitles=filename=legenda.ass:fontsdir=fontes"


def test_defaults_are_valid():
    style = logic.Style()
    subtitles.check_style(style.font, style.size, style.position)
    assert logic._FONT_FILE.is_file() and logic._FONT_FILE.with_name("OFL.txt").is_file()


@pytest.mark.parametrize("seconds", [-1, float("nan"), float("inf")])
def test_bad_instant(tmp_path, seconds):
    subtitle = subtitles.Subtitle("", "srt", "UTF-8", (), ())
    with pytest.raises(logic.BurnError, match="instante"):
        logic.preview(tmp_path / "a.mp4", subtitle, logic.Style(), seconds, tmp_path, tools=TOOLS)
