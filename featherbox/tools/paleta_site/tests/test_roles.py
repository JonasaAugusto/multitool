import json
import random
import time

import pytest

from .. import logic, roles

EXAMPLE = "body{color:#111;background:#fff} a{color:#06c} .btn{background:#06c;color:#fff}"


def found(*css, inline=()):
    palette = logic.analyze(css, inline)
    assert tuple(role.name for role in palette.roles) == roles.ROLES
    return {role.name: role for role in palette.roles}


def summary(role):
    return role.color, role.reason, role.sure


def test_page_elements_links_and_buttons():
    got = found(EXAMPLE + " .x{background:#eee}")
    assert summary(got["fundo"]) == ("#ffffff", "fundo de body", True)
    assert summary(got["texto"]) == ("#111111", "cor de body", True)
    assert summary(got["destaque"]) == ("#0066cc", "links e botões", True)


def test_page_variable_is_resolved():
    got = found(":root{--bg:#fafafa;--ink:#222} body{background:var(--bg);color:var(--ink)}")
    assert summary(got["fundo"]) == ("#fafafa", "fundo de body", True)
    assert summary(got["texto"]) == ("#222222", "cor de body", True)


@pytest.mark.parametrize("dark_first", [False, True])
def test_dark_theme_does_not_replace_the_default(dark_first):
    dark = "@media (prefers-color-scheme: dark){:root{--bg:#000} body{color:#eee}}"
    parts = [":root{--bg:#fff} body{background:var(--bg);color:#111}", dark]
    got = found("".join(reversed(parts) if dark_first else parts))
    assert got["fundo"].color == "#ffffff" and got["texto"].color == "#111111"
    assert got["fundo"].sure and got["texto"].sure


@pytest.mark.parametrize(
    "css",
    [
        "@media (prefers-color-scheme: dark){body{background:#000;color:#eee}}",
        "body.dark{background:#000;color:#eee}",
        ".dark{body{background:#000;color:#eee}}",
        ".dark{--bg:#000;--text:#eee} body{background:var(--bg);color:var(--text)}",
        "@media print{html{background:#fff;color:#000}}",
        "@keyframes k{body{background:#fff;color:#000}}",
        "body{background:linear-gradient(#fff,#000)}",
        ":not(.a, body, .b) p{background:#fff;color:#000}",
    ],
)
def test_conditional_or_ambiguous_rules_are_not_evidence(css):
    got = found(css)
    assert got["fundo"].color == "" and got["texto"].color == ""


def test_missing_text_color_is_never_assumed():
    got = found("body{background:#fff} a{color:#06c} a:link{color:#06c}")
    assert summary(got["texto"]) == ("", "sem indício suficiente no CSS", False)
    assert all(role.color == "" for role in logic.analyze([""]).roles)


def test_count_only_suggests_a_clear_leader():
    got = found(".a{background:#eee} .b{background:#eee} .c{background:#123}")
    assert summary(got["fundo"]) == ("#eeeeee", "fundo mais usado", False)
    assert found(".a{background:#eee}")["fundo"].color == ""  # um uso só
    tied = ".a,.b{background:#eee} .c{background:#eee} .d{background:#ddd} .e{background:#ddd}"
    assert found(tied)["fundo"].color == ""
    spread = "".join(f".c{i}{{background:#0000{i:02x}}}" for i in range(16, 26))
    assert found(spread + ".x{background:#eee} .y{background:#eee}")["fundo"].color == ""


def test_role_named_variables():
    css = ":root{--bs-body-bg:#fff;--bs-body-color:#212529;--primary:#0d6efd;--btn-bg:#f00}"
    got = found(css)
    assert summary(got["fundo"]) == ("#ffffff", "variável --bs-body-bg", False)
    assert summary(got["texto"]) == ("#212529", "variável --bs-body-color", False)
    assert summary(got["destaque"]) == ("#0d6efd", "variável --primary", False)
    assert found(css + ".btn{background:var(--primary)}")["destaque"].sure


def test_accent_needs_color_and_difference():
    assert found("body{color:#06c} a{color:#06c} .btn{background:#333}")["destaque"].color == ""
    got = found("input{accent-color:#c2185b}")["destaque"]
    assert summary(got) == ("#c2185b", "accent-color", True)
    assert not found("a{color:#06c} .btn{background:#f60}")["destaque"].sure


def test_strength_and_conflicts():
    got = found("body{background:#111!important} body{background:#fff}")["fundo"]
    assert summary(got) == ("#111111", "fundo de body", True)
    got = found("body{background:#fff}", "body{background:#eee}")["fundo"]
    assert summary(got) == ("#eeeeee", "fundo de body", False)
    page = (
        '<style>body{background:#fff}</style><body style="background:#123456"><p style="color:red">'
    )
    palette = logic.analyze_html(page)
    assert summary(palette.roles[0]) == ("#123456", "fundo de body", True)
    assert palette.roles[1].color == ""


def test_json_has_the_roles():
    data = json.loads(logic.to_json(logic.analyze([EXAMPLE])))
    assert data["roles"][0] == {
        "name": "fundo",
        "color": "#ffffff",
        "reason": "fundo de body",
        "sure": True,
    }


def test_random_css_only_yields_page_colors(monkeypatch):
    monkeypatch.setattr(logic, "MAX_COLORS", 6)
    rng = random.Random(7)
    selectors = ["body", "html", ":root", "a", ".btn", "button", ".x", "body, a", ".dark"]
    names = ["background", "color", "accent-color", "border", "--bg", "--text", "--accent"]
    wrappers = ["{}", "@media (prefers-color-scheme: dark){{{}}}", "@layer base{{{}}}", ".y{{{}}}"]

    def value():
        color = f"#{rng.randrange(16**3):03x}"
        opacity = f"rgb(9 {rng.randrange(256)} 9 / var(--text))"
        return rng.choice([color, color, "var(--bg)", "var(--accent, red)", opacity, "none", ".5"])

    for _ in range(100):
        css = "".join(
            rng.choice(wrappers).format(
                f"{rng.choice(selectors)}{{{rng.choice(names)}:{value()};{rng.choice(names)}:{value()}}}"
            )
            for _ in range(rng.randrange(1, 40))
        )
        palette = logic.analyze([css])
        colors = {color.value for color in palette.colors}
        assert all(role.color in colors for role in palette.roles if role.color), css


def test_hostile_selectors_do_not_stall():
    rules = "".join(f".c{i}{{background:#{i:06x};color:#eee}}" for i in range(10_000))
    long = "".join(f"{'a,(' * 66}{i}{{background:#fff;color:#111}}" for i in range(3_000))
    deep = "body{" * 100_000 + "background:#fff;" * 20_000
    commas = "," * 500_000 + "{color:red}"
    started = time.monotonic()
    for css in (rules, long, deep, commas):
        found(css)
    assert time.monotonic() - started < 20
    assert roles.kinds("b," * 99 + "a" + "bbr") == frozenset()
