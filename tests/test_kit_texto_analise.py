"""Divisão em blocos, diff e detector de segredos. Os segredos daqui são fictícios."""

from __future__ import annotations

import logging
import random
import time

import pytest

from featherbox_kit.chunks import split_text
from featherbox_kit.sensitive import Finding, find_sensitive, secret_spans
from featherbox_kit.textdiff import MAX_CHARS, MAX_LINES, Edit, TextTooLargeError, apply, diff

ADVERSE_SIZE = 200_000


def adverse(piece: str) -> str:
    return (piece * (ADVERSE_SIZE // len(piece) + 1))[:ADVERSE_SIZE]


# -- blocos --------------------------------------------------------------------
CODE = "```python\ndef f():\n\n    return 1. \n```\n"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "x" * 500,
        "👩‍👩‍👧 olá 👍🏽 e\u0301" * 20,
        "linha\r\n\r\noutra. Frase!\r\n" * 20,
        "antes\n\n" + CODE * 6 + "\n\ndepois",
        "~~~\nsem fim\n\n" * 9,
        "\n" * 50 + " \t" * 50 + "\r\r",
    ],
)
@pytest.mark.parametrize("limit", [1, 2, 7, 45, 100, 10_000])
def test_split_keeps_every_character(text, limit):
    chunks = split_text(text, limit)
    assert "".join(chunks) == text
    assert all(0 < len(chunk) <= limit for chunk in chunks)


def test_split_keeps_every_character_of_random_texts():
    rng = random.Random(5)
    pieces = ["a", "é", "🎉", " ", ". ", "\n", "\n\n", "\r\n", "```\n", "~~~~", "\u200d", "palavra"]
    for _ in range(300):
        text = "".join(rng.choices(pieces, k=rng.randrange(60)))
        limit = rng.randrange(1, 40)
        chunks = split_text(text, limit)
        assert "".join(chunks) == text
        assert all(0 < len(chunk) <= limit for chunk in chunks)


@pytest.mark.parametrize(
    "text,limit,expected",
    [
        ("um\ndois\n\ntrês\nquatro", 14, ["um\ndois\n\n", "três\nquatro"]),
        ("um dois. três\nquatro cinco", 20, ["um dois. três\n", "quatro cinco"]),
        ("Um dois. Três quatro", 15, ["Um dois. ", "Três quatro"]),
        ("um dois três", 9, ["um dois ", "três"]),
        ("abcdef", 4, ["abcd", "ef"]),
        ("cabe", 4, ["cabe"]),
    ],
)
def test_split_prefers_the_best_boundary(text, limit, expected):
    assert split_text(text, limit) == expected


def test_code_block_that_fits_is_never_split():
    text = "Explicação curta.\n" + CODE + "Fim. " * 10
    for limit in range(len(CODE), len(text)):
        assert any(CODE in chunk for chunk in split_text(text, limit)), limit


def test_code_block_larger_than_the_limit_is_split_by_line():
    code = "```\n" + "linha de código\n" * 10 + "```\n"
    chunks = split_text(code, 40)
    assert "".join(chunks) == code and all(chunk.endswith("\n") for chunk in chunks)


def test_hard_cut_keeps_emoji_and_crlf_together():
    family = "👩‍👩‍👧"
    assert split_text("abc" + family, 6) == ["abc", family]
    assert split_text("abc\r\n", 4) == ["abc", "\r\n"]


def test_split_rejects_invalid_limit():
    with pytest.raises(ValueError):
        split_text("x", 0)


@pytest.mark.parametrize("piece", ["x", ".", " ", "\n", "`", "```\n", "a\u0301", "\u200d", '."'])
def test_split_is_fast_with_adverse_text(piece):
    text = adverse(piece)
    begin = time.perf_counter()
    assert "".join(split_text(text, 1000)) == text
    assert time.perf_counter() - begin < 1


# -- diff ----------------------------------------------------------------------
@pytest.mark.parametrize(
    "before,after",
    [
        ("", ""),
        ("", "novo\n"),
        ("antigo\n", ""),
        ("Nos vamos a reunião.\r\n", "Nós vamos à reunião.\n"),
        ("a\n\nb 🎉 c\n", "a\nb 👍🏽 c d"),
        ("cafe\u0301 _x_ \ud800", "café _y_"),
        ("um dois três", "quatro cinco\nseis"),
    ],
)
def test_diff_goes_both_ways(before, after):
    edits = diff(before, after)
    assert apply(before, edits) == after and apply(before, []) == before
    assert all(before[e.start : e.end] == e.before != e.after for e in edits)


def test_diff_goes_both_ways_with_random_texts():
    rng = random.Random(7)
    pieces = ["a", "b", "casa", " ", " ", "\n", "\r\n", ".", "1,5", "🎉", "\u2028"]
    for _ in range(300):
        before, after = ("".join(rng.choices(pieces, k=rng.randrange(40))) for _ in range(2))
        edits = diff(before, after)
        assert apply(before, edits) == after and apply(before, []) == before
        # Qualquer subconjunto é aplicável, em qualquer ordem.
        some = [edit for edit in edits if rng.random() < 0.5]
        assert apply(before, some[::-1]) == apply(before, some)


def test_diff_by_word_and_by_line():
    before = "igual\nNos pagamos 1.250,00 reais\nsai\n"
    after = "igual\nNós pagamos 1.350,00 reais\nsai\nentra\n"
    assert diff(before, after) == [
        Edit("replace", "Nos", "Nós", 6, 9),
        Edit("replace", "1.250,00", "1.350,00", 18, 26),
        Edit("insert", "", "entra\n", 37, 37),
    ]


def test_apply_only_the_accepted_edits():
    before = "Nos vamos a praia"
    first, second = diff(before, "Nós vamos à praia")
    assert apply(before, [first]) == "Nós vamos a praia"
    assert apply(before, [second]) == "Nos vamos à praia"


def test_apply_refuses_edits_from_another_text():
    edits = diff("um dois", "um três")
    with pytest.raises(ValueError, match="não correspondem"):
        apply("outro texto", edits)
    with pytest.raises(ValueError, match="não correspondem"):
        apply("um dois", edits * 2)


def test_huge_line_is_compared_whole():
    before = "a " * 11_000
    (edit,) = diff(before, before + "b")
    assert (edit.before, edit.after) == (before, before + "b")


def test_diff_of_long_texts_is_fast():
    words = [f"palavra{n % 997}" for n in range(9_000)]
    before, after = " ".join(words[:4_500]), " ".join(words[4_400:8_900])
    begin = time.perf_counter()
    assert apply(before, diff(before, after)) == after
    assert time.perf_counter() - begin < 5


@pytest.mark.parametrize("huge", ["a" * (MAX_CHARS + 1), "a\n" * (MAX_LINES + 1)])
def test_diff_refuses_texts_over_the_limit(huge):
    for texts in ((huge, "a"), ("a", huge)):
        with pytest.raises(TextTooLargeError, match="100.000 caracteres e 5.000 linhas"):
            diff(*texts)


@pytest.mark.parametrize("text", ["a" * MAX_CHARS, "a\n" * MAX_LINES])
def test_diff_accepts_texts_at_the_limit(text):
    after = text[:-2] + "b\n"
    assert apply(text, diff(text, after)) == after


# -- segredos ------------------------------------------------------------------
# Montados em pedaços: nenhum texto do repositório pode parecer uma chave real.
FAKE = "Ficticio0" * 4
JWT = ".".join(("ey" + "J" + FAKE, "ey" + "J" + FAKE, FAKE))
SECRETS = [
    ("chave privada", "-----BEGIN " + "RSA PRIVATE" + " KEY-----"),
    ("chave privada", "-----BEGIN " + "PRIVATE" + " KEY-----"),
    ("chave privada", "-----BEGIN " + "PGP PRIVATE" + " KEY BLOCK-----"),
    ("token JWT", JWT),
    ("chave de API", "sk" + "-" + FAKE),
    ("chave de API", "sk" + "-proj-" + FAKE),
    ("chave da AWS", "AK" + "IA" + "FICTICIO" * 2),
    ("token do GitHub", "gh" + "p_" + FAKE),
    ("token do GitHub", "github" + "_pat_" + FAKE),
]


@pytest.mark.parametrize("kind,secret", SECRETS)
def test_finds_known_formats(kind, secret):
    (found,) = find_sensitive(f"primeira linha\r\n🎉 x {secret} fim")
    assert (found.kind, found.line, found.column) == (kind, 2, 5)
    assert secret not in repr(found) and FAKE not in repr(found)


@pytest.mark.parametrize(
    "before,value,after",
    [
        ("senha=", "abc123", ""),
        ("Senha: ", "abc123", " ok"),
        ("DB_PASSWORD=", "segredinho", "\n"),
        ('{"password": "', "duas palavras", '"}'),
        ('{\\"password\\": \\"', "abc123\\", '"}'),
        ("api_key = '", "abcdef", "'"),
        ('senha = "', "d'água", '"'),
        ('senha = "', "longa " * 60, '"'),
        ("AWS_SECRET_ACCESS_KEY=", FAKE, ""),
        ("https://x.test/?token=", FAKE, "&a=1"),
        ("senha='", "senha", "'"),
        ("password='", "pass", "'"),
        ("postgres://ana:", "p4ss:w", "@db.test/x"),
        ("redis://:", "abcd", "@localhost"),
        ("Authorization: Bearer ", FAKE, ""),
    ],
)
def test_finds_the_value_and_never_shows_it(before, value, after, caplog):
    caplog.set_level(logging.DEBUG)
    (found,) = find_sensitive(before + value + after)
    assert (found.line, found.column) == (1, len(before) + 1)
    assert value not in found.masked and value not in caplog.text


@pytest.mark.parametrize(
    "text",
    [
        "",
        "commit 3f786850e387550fdab836ed7e6dc881de23001b",
        "id: 123e4567-e89b-12d3-a456-426614174000",
        "Esqueci a senha e o token expirou.",
        "A senha: obrigatória para entrar",
        "Digite sua senha = ",
        "senha=${SENHA} password=$DB_PASSWORD token=<seu-token> pwd=****",
        "password=None, token=true",
        "password=password",
        "senha = getpass.getpass() ; token = config.token ; secret = os.environ['X']",
        "https://user:${SENHA}@x.test e https://x.test:8080/a@b",
        "class sk-loading-spinner-container",
        "max_tokens=4096",
    ],
)
def test_does_not_accuse_common_text(text):
    assert find_sensitive(text) == []


def test_same_secret_is_reported_once_with_the_specific_kind():
    assert find_sensitive("api_key=" + "sk" + "-" + FAKE) == [
        Finding("chave de API", 1, 9, "sk-***")
    ]


def test_findings_follow_the_text_order():
    text = f"senha=abc123\n{JWT}\n\n  token: '{FAKE}'"
    assert [(f.kind, f.line) for f in find_sensitive(text)] == [
        ("senha ou token", 1),
        ("token JWT", 2),
        ("senha ou token", 4),
    ]


@pytest.mark.parametrize(
    "piece",
    [
        "a",
        "-",
        " ",
        "\n",
        "eyJ",
        "-eyJaaaaaa",
        "eyJaaaaa.",
        "sk-",
        "sk-a ",
        "AKIA",
        "ghp_",
        "github_pat_",
        "://",
        "://a:",
        ":",
        "-----BEGIN ",
        "A PRIVATE KEY",
        "senha",
        "senha=",
        "senha ",
        'senha="',
        "senha=abc123 ",
        "secret_",
        "bearer ",
        "bearer\t-",
    ],
)
def test_detector_is_fast_with_adverse_text(piece):
    for text in (adverse(piece), "senha=" + adverse(piece), "eyJ" + adverse(piece) + "@"):
        begin = time.perf_counter()
        find_sensitive(text)
        assert time.perf_counter() - begin < 1


# -- posições para mascarar ----------------------------------------------------
BEGIN, END = ("-----" + word + " RSA PRIVATE" + " KEY-----" for word in ("BEGIN", "END"))
BODY = "\n".join([FAKE] * 3)


def hidden(text: str) -> list[str]:
    return [text[start:end] for start, end, _ in secret_spans(text)]


@pytest.mark.parametrize("kind,secret", SECRETS)
def test_spans_cover_the_known_formats(kind, secret):
    text = f"🎉 x {secret} fim"
    assert secret_spans(text) == [(4, 4 + len(secret), kind)]


@pytest.mark.parametrize(
    "before,secret,after",
    [
        ("chave:\n", f"{BEGIN}\n{BODY}\n{END}", "\nfim"),
        ('{"k": "', f"{BEGIN}\\n{FAKE}\\n{END}", '\\n"}'),
        ("", f"{BEGIN}\nDEK-Info: x\n\n{BODY}\nQUJD", ""),  # cortada antes do fim
        ("", f"{BEGIN}\n{BODY}", "\n\nOutro assunto."),
        ("Segue o resto:\n", f"{BODY}\n{END}", "\nfim"),  # cortada no começo
        ("senha=", "a1" * 300, " fim"),
        ('senha = "', "a1" * 300, '" fim'),
        ('senha = "', r"ab\"cd12", '"; x'),
        ('{\\"password\\": \\"', "abc123\\", '"}'),
        ("s\u200benha=", "abc123", " fim"),
        ("senha=", "abc\u200b123", " fim"),
        ("mapa ", "AI" + "za" + FAKE, " fim"),
        ("pago ", "sk" + "_live_" + FAKE, " fim"),
        ("robô ", "123456789:" + "AA" + FAKE, " fim"),
        ("Authorization: Basic ", "dXN1YXJpbzpzZW5oYQ==", "\n"),
    ],
)
def test_the_whole_secret_is_covered(before, secret, after):
    assert hidden(before + secret + after) == [secret]


def test_same_value_is_covered_wherever_it_appears():
    text = "senha=abc123\nEntre com abc123, não com xabc1234."
    assert hidden(text) == ["abc123", "abc123"]


def test_extra_formats_do_not_change_the_public_warning():
    assert find_sensitive("AI" + "za" + FAKE) == []
    assert find_sensitive("s\u200benha=abc123") == []


@pytest.mark.parametrize(
    "text",
    ["", "senha=${SENHA}", "token = config.token", "👩\u200d👧 é", "Basic", '{"key": "nome"}'],
)
def test_common_text_has_no_spans(text):
    assert secret_spans(text) == []


@pytest.mark.parametrize(
    "piece",
    ["a", "senha=", 'senha="\\', "senha=abc123 ", BEGIN, END, "aaaa\n", "aaaa\n" + END, "\u200b"],
)
def test_spans_are_fast_with_adverse_text(piece):
    for text in (adverse(piece)[:100_000], BEGIN + adverse(piece)[:100_000]):
        begin = time.perf_counter()
        secret_spans(text)
        assert time.perf_counter() - begin < 2
