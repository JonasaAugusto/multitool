import pytest

from .. import logic


def test_png_and_svg():
    assert logic.generate("https://example.com").startswith(b"\x89PNG")
    assert b"<svg" in logic.generate("olá", fmt="svg")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"text": "   "},
        {"text": "x" * 8000},
        {"text": "x", "fmt": "gif"},
        {"text": "x", "dark": "preto"},
        {"text": "x", "dark": "#ffffff"},
    ],
)
def test_invalid_input(kwargs):
    with pytest.raises(logic.QrError):
        logic.generate(**kwargs)
