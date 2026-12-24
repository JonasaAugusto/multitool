import time

import pytest

from .. import notes
from ..logic import InputError

CODE = "```python\n" + "print(1)\n" * 80 + "```\n"
README = f"""<!-- gerado -->
<p align="center"><img src="logo.png" width="90"></p>

# Caixa de ferramentas

[![build](https://img.shields.io/b.svg)](https://ci.exemplo.com) ![cobertura][cov]

Reúne **dez** <b>ferramentas</b> num app. Veja o [site](https://exemplo.com).

{CODE}
Instale com `pip install <nome>`:

```sh
pip install caixa
```

Usa List<String> e a < b.

[cov]: https://img.shields.io/c.svg
"""


def test_readme_keeps_the_text_and_tells_what_left():
    result = notes.clean(README)
    assert result.text == (
        "# Caixa de ferramentas\n\n"
        "Reúne **dez** ferramentas num app. Veja o [site](https://exemplo.com).\n\n"
        "Instale com `pip install <nome>`:\n\n```sh\npip install caixa\n```\n\n"
        "Usa List<String> e a < b.\n"
    )
    assert result.removed == (
        "3 imagens ou selos",
        "5 marcas de HTML",
        "1 endereço de referência",
        "1 bloco de código (80 linhas)",
    )
    assert notes.tidy(README) == result.text


@pytest.mark.parametrize(
    "text", ["Só texto.\n\n\n\nFim", "```\n" + "x\n" * 80, "a <!-- b", "", "1 < 2"]
)
def test_nothing_to_remove_changes_nothing(text):
    assert notes.clean(text) == notes.Cleaned(text, ())


def test_script_and_style_leave_with_their_content():
    assert notes.tidy("a<script>x()</script>b<STYLE>p{}</STYLE >c") == "abc\n"


@pytest.mark.parametrize(
    "piece", ["<!--", "<script", "![", "![](", "[", "`", "```\n", "<a ", "[]:", "\n ", "~~~a\n"]
)
def test_hostile_text_is_fast(piece):
    start = time.perf_counter()
    notes.clean(piece * (notes.MAX_BYTES // len(piece)))
    assert time.perf_counter() - start < 3


@pytest.mark.parametrize(
    "data",
    [
        "ação “x”\r\nfim".encode(),
        "ação “x”\rfim".encode("cp1252"),
        b"\xef\xbb\xbf" + "ação “x”\nfim".encode(),
    ],
)
def test_encodings(data):
    assert notes.read("Notas.TXT", data) == "ação “x”\nfim"


@pytest.mark.parametrize(
    "name,data,expected",
    [
        ("a.docx", b"x", ".md ou .txt"),
        ("a.md", b"x" * (notes.MAX_BYTES + 1), "200 KB"),
        ("a.md", b"PK\0\0", "não é um texto"),
        ("a.txt", b"a\x81\xff", "não é um texto"),
    ],
)
def test_read_rejects(name, data, expected):
    with pytest.raises(InputError, match=expected):
        notes.read(name, data)


def test_only_markdown_is_cleaned():
    assert notes.open_notes("a.txt", b"use <b>").text == "use <b>"
    assert notes.open_notes("README", b"use <b>x</b>").removed == ("2 marcas de HTML",)
