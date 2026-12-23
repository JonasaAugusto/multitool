import pytest

from .. import logic


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (0, "0 bytes"),
        (1, "1 byte"),
        (1023, "1023 bytes"),
        (1024, "1,0 KB"),
        (1024**2 - 1, "1,0 MB"),
        (3 * 1024**3 // 2, "1,5 GB"),
        (5000 * 1024**5, "5000,0 PB"),
    ],
)
def test_format_size(value, text):
    assert logic.format_size(value) == text


def test_visible_marks_control_and_direction_characters():
    assert logic.visible("foto\u202egpj.exe") == "foto<U+202E>gpj.exe"
    assert logic.visible("a\x1b[2J\nb\ud800") == "a<U+001B>[2J<U+000A>b<U+D800>"
    assert logic.visible("Férias, praia 👨\u200d👩.png") == "Férias, praia 👨\u200d👩.png"
