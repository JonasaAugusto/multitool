import random
import time

import pytest

from .. import protect
from . import quality_cases

SECRET = "ghp_" + "a1B2c3D4e5" * 4
FENCE = "```python\nfila = 1  # conta os itens\n```"

TECHNICAL = [
    "```python\nx = 1\n\nprint(x)\n```",
    "~~~\nqualquer coisa\n~~~",
    "`git push`",
    "``a ` b``",
    "https://exemplo.com/a_(b)?q=1&r=2#topo",
    "www.exemplo.com/pagina",
    "api.exemplo.com.br/v1",
    "ana@exemplo.com",
    r"C:\Users\ana\notas.txt",
    r"C:\Program Files\App\app.exe",
    r"\\servidor\pasta",
    "/etc/nginx/nginx.conf",
    "./rodar.sh",
    "~/.ssh/config",
    "src/app/main.py",
    "config.yaml",
    "{nome}",
    "${VAR}",
    "$HOME",
    "%APPDATA%",
    "%s",
    "%(total)d",
    "{{ x }}",
    "{% if a %}",
    "--opcao",
    "--saida=arq.txt",
    "snake_case",
    "TEMPO_MAXIMO",
    "camelCase",
    "getUserById()",
    "NullPointerException",
    "os.getcwd()",
    "<b>",
    '<a href="x" title="y">',
    "</div>",
    "&nbsp;",
    "<!-- nota -->",
    "<code>abrir fila</code>",
]
PLAIN = [
    "e/ou",
    "24/7",
    "iPhone",
    "km/h",
    "macOS",
    "100%",
    "R$ 10",
    "guarda-chuva",
    "1.5",
    "_ênfase_",
]


def covered(text, **options):
    return [text[span.start : span.end] for span in protect.technical_spans(text, **options)]


@pytest.mark.parametrize("item", TECHNICAL)
def test_technical_snippet_never_leaves_and_comes_back(item):
    text = f"Antes {item} depois" if "\n" not in item else f"Antes\n{item}\ndepois"
    assert covered(text) == [item]
    [part] = protect.split(text, 1000)
    assert item not in part.text and part.text.startswith("Antes") and part.text.endswith("depois")
    review = part.review(part.text)
    assert review.text == text and not review.warnings


@pytest.mark.parametrize("item", PLAIN)
def test_common_text_is_not_protected(item):
    assert covered(f"Use {item} aqui, {item}.") == []


def test_punctuation_and_markdown_stay_outside():
    text = "Veja (https://a.com/x), **https://b.com** e [o guia](../docs/guia.md). Rode ./x.sh."
    assert covered(text) == ["https://a.com/x", "https://b.com", "../docs/guia.md", "./x.sh"]


def test_unclosed_fence_goes_to_the_end():
    text = "Oi\n\n```\nabrir a fila\n\nmais"
    assert covered(text) == [text[4:]]


def lost(text, change, **options):
    [part] = protect.split(text, 1000, **options)
    marks = protect.MARK.findall(part.text)
    return part, part.review(change(part.text, marks))


def test_missing_snippet_is_named():
    _, review = lost("Rode `git push` e `ls`.", lambda text, marks: text.replace(marks[0], ""))
    assert review.warnings == ("Não voltou na tradução: “`git push`”.",)
    assert review.text == "Rode  e `ls`."


def test_missing_secret_is_named_only_by_kind():
    _, review = lost(f"Use {SECRET} aqui.", lambda text, marks: "Use aqui.")
    assert "mascarado (token)" in review.warnings[0] and SECRET not in review.warnings[0]


def test_repeated_snippet_warns():
    _, review = lost("Rode `ls` aqui.", lambda text, marks: f"{text} {marks[0]}")
    assert review.warnings == ("Aparece mais vezes que no original: “`ls`”.",)


@pytest.mark.parametrize(
    "wrong", ["[[CODIGO-abcd-9]]", "[[LINK-{nonce}-7]]", "CODIGO-{nonce}-1", "[[codigo-{nonce}-1]]"]
)
def test_invented_marker_is_removed(wrong):
    def change(text, marks):
        return f"{text} {wrong.format(nonce=marks[0].split('-')[1])}"

    _, review = lost("Rode `ls` aqui.", change)
    assert review.text == "Rode `ls` aqui. " and "retirado" in review.warnings[0]


CODE = """Antes.

```python
#!/usr/bin/env python
# noqa: E501
url = "http://x # isto não é comentário"
def soma(a, b):  # soma os dois valores de `a_b`
    return a + b
```

Depois."""


def test_only_comments_are_shown():
    [part] = protect.split(CODE, 5000, comments=True)
    visible = protect.MARK.sub("|", part.text)
    assert visible == "Antes.\n\n|soma os dois valores de ||\n\nDepois."
    assert part.review(part.text).text == CODE
    reply = part.text.replace("soma os dois valores de", "adds both values of")
    review = part.review(reply)
    assert review.code_intact and not review.warnings
    assert review.text == CODE.replace("soma os dois valores de", "adds both values of")


@pytest.mark.parametrize(
    "language,code,shown",
    [
        ("js", 'f("// não"); // um\n/* dois\n * três */ x()', ["um", "dois", "três"]),
        ("sql", "SELECT '-- não' -- um\nFROM t /* dois */", ["um", "dois"]),
        ("sql", r"SELECT 'C:\' , '-- não'", []),
        ("css", "a { color: #fff } /* um */\n# não", ["um"]),
        ("", "# um\nx = 1 # não\n// dois\n--opcao\n-- três\n#include", ["um", "dois", "três"]),
        ("sh", "echo '# não' # um\n#!/bin/sh", ["um"]),
        ("c", "#include <a.h>\nint x; // um", ["um"]),
        ("js", 'x.test(/["]/) // " não', []),
    ],
)
def test_comment_styles(language, code, shown):
    [part] = protect.split(f"```{language}\n{code}\n```", 5000, comments=True)
    assert [piece for piece in protect.MARK.split(part.text) if piece.strip()] == shown


@pytest.mark.parametrize(
    "change",
    [
        lambda text, marks: text.replace("conta os itens", "counts\nitems"),
        lambda text, marks: text.replace(marks[0], ""),
        lambda text, marks: text.replace(marks[1], f"x = 2{marks[1]}").replace(
            "conta os itens", ""
        ),
        lambda text, marks: marks[1] + "counts" + marks[0],
        lambda text, marks: text + marks[1],
        lambda text, marks: text.replace("conta os itens", "\n"),
    ],
)
def test_changed_code_is_noticed(change):
    _, review = lost(FENCE, change, comments=True)
    if "x = 2" in review.masked:  # continua dentro do comentário, então não é código
        assert review.code_intact
    else:
        assert not review.code_intact


def test_check_comments():
    marks = ["[[BLOCO-a1b2-1]]", "[[BLOCO-a1b2-2]]"]
    text = "{}conta{}".format(*marks)
    assert protect.check_comments(text, "{}count{}".format(*marks))
    for wrong in ("{0}{1}", "{0}a\nb{1}", "{1}a{0}", "{0}a*/ b{1}", "{0}a"):
        assert not protect.check_comments(text, wrong.format(*marks))


def test_code_block_cut_between_parts_is_still_checked():
    code = "\n".join(f"passo({i})  # explica o passo número {i} desta lista" for i in range(60))
    text = f"Início.\n\n```python\n{code}\n```\n\nFim."
    parts = protect.split(text, 400, comments=True)
    assert len(parts) > 3 and "".join(part.source for part in parts) == text
    for part in parts:
        assert part.review(part.text).code_intact
        assert "passo(" not in part.text
    broken = parts[1].text.replace("explica", "explains\n", 1)
    assert not parts[1].review(broken).code_intact


def test_round_trip_of_random_texts():
    source = random.Random(612)
    words = ["a fila", "ação", "é", "😀", "\n\n", "\r\n", "\u200b", "10,5", SECRET, "# título\n"]
    for _ in range(200):
        chosen = source.choices(words + TECHNICAL + PLAIN + [f"\n{FENCE}\n"], k=25)
        text = " ".join(chosen)
        for comments in (False, True):
            parts = protect.split(text, source.choice([60, 200, 5000]), comments=comments)
            assert "".join(part.source for part in parts) == text
            back = [p.lead + p.review(p.text).text + p.trail for p in parts]
            assert "".join(back) == text
            assert all(p.review(p.text).code_intact for p in parts)
            assert not any(p.review(p.text).warnings for p in parts)


@pytest.mark.parametrize(
    "piece",
    ["`", "<!--", "<code>", "a", "aB", "a_", "/a", "C:\\a b ", "```\n", "[](", "{{", "--a", "#"],
)
@pytest.mark.parametrize("comments", [False, True])
def test_hostile_text_does_not_hang(piece, comments):
    text = (piece * 100_000)[:100_000]
    started = time.perf_counter()
    protect.technical_spans(text, comments=comments)
    assert time.perf_counter() - started < 5


def test_numbers():
    assert protect.number_changes("de 10 a 1.000, 5 %", "10 to 1.000, 5%") == ((), ())
    assert protect.number_changes("1.000 e -5", "1,000 and 5") == (("1.000", "-5"), ("1,000", "5"))
    assert protect.number_changes("[[LINK-a1b2-1]] 3", "3") == ((), ())


def test_secret_inside_code_with_comments():
    text = f'```python\ntoken = "{SECRET}"  # chave do serviço\nx = 1  # valor inicial\n```'
    [part] = protect.split(text, 5000, comments=True)
    assert SECRET not in part.text and "chave do serviço" in part.text
    assert part.review(part.text).code_intact and part.review(part.text).text == text
    marks = protect.MARK.findall(part.text)
    moved = part.text.replace(marks[0], "", 1) + marks[0]
    assert not part.review(moved).code_intact


def loose(text):
    found = protect.loose_code(text, protect.technical_spans(text))
    return [text[span.start : span.end] for span in found]


def test_loose_code_lines():
    # Primeira medida: 39 das 40 linhas de código e nenhuma das 40 de texto comum.
    assert sum(bool(protect.loose_code(line, [])) for line in quality_cases.CODE) >= 39
    assert [line for line in quality_cases.PROSE if loose(line)] == []


def test_loose_code_ignores_what_is_already_protected():
    text = "x = 1\n\n```\ny = 2\n```\n\nUse `z = 3` aqui.\n  w = 4\n"
    assert loose(text) == ["x = 1", "w = 4"]
    assert loose("https://a.com/x({") == []


def test_loose_lines_are_protected_together():
    text = "Rode isto:\n\nx = 1\n  y = soma(x)\n\nE pronto."
    spans = protect.technical_spans(text)
    [part] = protect.split(text, 1000, lines=protect.loose_code(text, spans))
    assert len(protect.MARK.findall(part.text)) == 1 and "soma" not in part.text
    assert part.review(part.text).text == text


@pytest.mark.parametrize("piece", ["a = ", "x(", ") ", "} {", "import a,", "a.", "[w."])
def test_hostile_lines_do_not_hang(piece):
    text = ((piece * 500)[:499] + "\n") * 200
    started = time.perf_counter()
    protect.loose_code(text, [])
    assert time.perf_counter() - started < 5
