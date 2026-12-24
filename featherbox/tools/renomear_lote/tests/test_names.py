import pytest

from .. import names


@pytest.mark.parametrize(
    ("name", "parts"),
    [
        ("foto.jpg", ("foto", ".jpg")),
        ("a.tar.gz", ("a", ".tar.gz")),
        ("A.TAR.ZST", ("A", ".TAR.ZST")),
        (".tar.gz", (".tar", ".gz")),
        ("a.b.gz", ("a.b", ".gz")),
        (".gitignore", (".gitignore", "")),
        (".config.json", (".config", ".json")),
        ("LEIAME", ("LEIAME", "")),
        ("fim.", ("fim.", "")),
        ("..", ("..", "")),
        ("", ("", "")),
        ("1. Introdução", ("1. Introdução", "")),
    ],
)
def test_split_name(name, parts):
    assert names.split_name(name) == parts


@pytest.mark.parametrize(
    ("name", "device"),
    [
        ("CON", "CON"),
        ("con.txt", "CON"),
        ("NUL.tar.gz", "NUL"),
        ("AUX .txt", "AUX"),
        ("COM1.txt", "COM1"),
        ("COM¹.txt", "COM¹"),
        ("LPT9", "LPT9"),
        ("LPT9.a", "LPT9"),
        ("CONIN$", "CONIN$"),
        ("conout$.log", "CONOUT$"),
    ],
)
def test_reserved_names_are_refused_even_when_windows_accepts_them(name, device):
    assert names.problem(name).startswith(device)


@pytest.mark.parametrize(
    "name",
    [
        "console.txt",
        "com10.txt",
        "com.txt",
        "relatório de CON.txt",
        ".gitignore",
        "foto (1).jpg",
        "100% pronto, ok; [v2] {a} #1 & 'b'.txt",
        "日本語.txt",
        "família 👨\u200d👩\u200d👧.jpg",
        "amo ❤\ufe0f\u200d🔥.png",
    ],
)
def test_ordinary_names_are_accepted(name):
    assert names.problem(name) == ""


@pytest.mark.parametrize("character", '<>:"/\\|?*')
def test_forbidden_characters_are_named(character):
    assert character in names.problem(f"a{character}b.txt")


@pytest.mark.parametrize(
    ("name", "reason"),
    [
        ("", "vazio"),
        ("   ", "vazio"),
        (".", "pasta"),
        ("..", "pasta"),
        ("fim.", "termina com ponto"),
        ("fim...", "termina com ponto"),
        ("fim ", "termina com espaço"),
        ("fim\u00a0", "termina com espaço"),
        (" a.txt", "começa com espaço"),
        ("a\nb.txt", "controle"),
        ("a\x00b", "controle"),
        ("a\x7fb", "controle"),
        ("a\ud800b", "inválido"),
    ],
)
def test_other_refusals(name, reason):
    assert reason in names.problem(name)


@pytest.mark.parametrize(
    "character",
    "\u202e\u202d\u200b\u200e\u200f\u2066\u2069\ufeff\u00ad\u2060\u2028\u3164\u200c\u200d",
)
def test_invisible_characters_are_refused_and_shown(character):
    name = f"a{character}gpj.exe"
    assert "caractere invisível" in names.problem(name)
    assert names.visible(name) == f"a[U+{ord(character):04X}]gpj.exe"


def test_visible_keeps_ordinary_names():
    assert names.visible("ação 👨\u200d👩.txt") == "ação 👨\u200d👩.txt"


def test_natural_order():
    shuffled = ["foto10", "Foto2", "foto1", "10", "9", "a"]
    ordered = ["9", "10", "a", "foto1", "Foto2", "foto10"]
    assert sorted(shuffled, key=names.natural_key) == ordered
