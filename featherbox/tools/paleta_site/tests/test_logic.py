import time

import pytest

from .. import logic


@pytest.mark.parametrize(
    "text,expected",
    [
        ("#FFF", "#ffffff"),
        ("#11223344", "#11223344"),
        ("#00000000", None),
        ("#12345", None),
        ("rgb(255, 0, 0)", "#ff0000"),
        ("rgba(100%, 0%, 0%, 0.5)", "#ff000080"),
        ("hsl(120deg, 100%, 25%)", "#008000"),
        ("hsl(0.5turn 100% 50%)", "#00ffff"),
        ("oklch(1 0 0)", "#ffffff"),
        ("oklch(62.8% 0.25768 29.23)", "#ff0000"),
        ("oklab(0 0 0)", "#000000"),
        ("rgb(var(--x) 0 0)", None),
        ("rgb(1e999 0 0)", None),
        ("rebeccapurple", "#663399"),
        ("nada", None),
    ],
)
def test_parse_color(text, expected):
    assert logic.parse_color(text) == expected


def test_hostile_input_is_fast_and_exports_stay_clean():
    hostile = [
        "/*" * 100_000,
        "a{color:" + "url(" * 100_000 + "}",
        "a{x:" + "var(--a," * 20_000 + "}",
        ":root{--a: var(--b) var(--b) var(--b);--b: var(--a) var(--a) var(--a)}a{color:var(--a)}",
        "a{font:" + "1px " * 50_000 + "}",
        "a{color: red !" + " " * 100_000 + "x}",
        "'" * 100_000,
        # Sem o ")" final: sozinhos, estes dois passavam de meio minuto.
        "a{color:url(" + " " * 40_000 + "x}",
        "".join(f"a{i}{{color:var(--a,{'x' * 3980}}}" for i in range(100)),
    ]
    started = time.monotonic()
    for css in hostile:
        logic.analyze([css])
    assert time.monotonic() - started < 20
    result = logic.analyze(['a{font-family:"x\\";} body{display:none} */ <img>", serif}'])
    exported = logic.to_css(result).decode()
    assert "<" not in exported and exported.count("{") == 1 and exported.count("}") == 1


@pytest.mark.parametrize(
    "css",
    [
        "a{color:url(" + " " * 120_000 + "x}",
        "".join(f"a{i}{{color:var(--a,{'x' * 3980}}}" for i in range(500)),
    ],
    ids=["url", "var"],
)
def test_unclosed_values_are_read_in_one_pass(css):
    """Sem o ")" final. Cada um levava mais de um minuto; agora, milésimos de segundo."""
    started = time.monotonic()
    logic.analyze([css])
    assert time.monotonic() - started < 30


def test_charset():
    assert logic.decode("ação".encode("cp1252"), "windows-1252") == "ação"
    assert logic.decode(b'<meta charset="latin-1">\xe7', "").endswith("ç")
    assert logic.decode(b"abc", "rot13") == "abc"


def test_analyze_html_reads_the_page_without_its_external_sheets():
    result = logic.analyze_html(
        """<title>Loja</title><meta name="theme-color" content="navy">
        <link rel="stylesheet" href="/estilo.css">
        <link rel="stylesheet" href="//fonts.googleapis.com/css2?family=Inter:wght@400">
        <style>@import "outra.css"; a{color:#123456}</style><p style="color:red">x</p>"""
    )
    assert {color.value for color in result.colors} == {"#123456", "#ff0000"}
    assert [(font.name, font.google) for font in result.fonts] == [("Inter", True)]
    assert result.title == "Loja" and result.theme_color == "#000080"
    assert result.stylesheets == 0 and result.warnings == [
        "Folhas de estilo externas que não foram lidas: 3."
    ]
    assert logic.analyze_html("<style>a{color:red}</style>").warnings == []


def test_text_has_no_control_characters_from_the_page():
    result = logic.analyze(["a{color:red;font-family:'F\x9b31m\u202e'} :root{--c:#654321}"])
    result.title = "Loja\x1b]0;x\x07"
    text = logic.to_text(result)
    assert all(c == "\n" or c.isprintable() for c in text) and text.startswith("Loja ")
    assert "#ff0000       1  texto 1" in text and "--c  #654321" in text
    assert logic.to_text(logic.Palette()).startswith("Cores (0)\n")
