"""Tela dentro do app, só com tokens e chaves fictícios. A área de transferência não é usada."""

import json
import logging
import re
import time
from types import SimpleNamespace

import pytest
from loguru import logger
from PySide6.QtWidgets import QAbstractButton, QComboBox, QLabel, QLineEdit, QPlainTextEdit, QWidget

from .. import logic, ui
from .test_keys import jwk, pem
from .test_logic import make
from .test_verify import SECRET, hs256, sign

UNVERIFIED = "Decodificado. A assinatura não foi verificada."
VALID = "Assinatura válida para esta chave"


@pytest.fixture
def ctx(tool_context):
    return tool_context("leitor_jwt")


@pytest.fixture
def page(qtbot, ctx):
    page = ctx.app.registry.page_class("leitor_jwt")(ctx)
    qtbot.addWidget(page)
    return page


def choose(page, algorithm):
    page.algorithm.setCurrentIndex(page.algorithm.findData(algorithm))


def fill(page, token, algorithm="", key=""):
    page.token.setPlainText(token)
    page.read()
    choose(page, algorithm)
    if algorithm.startswith("HS"):
        page.secret.setText(key)
    elif algorithm:
        page.public_key.setPlainText(key)


def state(page):
    """Título e cor do estado, que são os mesmos nos dois cartões."""
    assert page.state.text() == page.result.text()
    assert page.state.property("level") == page.result.property("level")
    assert not page.state.isHidden() and not page.result.isHidden()
    return page.state.text(), page.state.property("level")


def everything(page):
    """Todo texto da tela, também o de dicas e nomes de acessibilidade."""
    texts = []
    for widget in (page, *page.findChildren(QWidget)):
        texts += [widget.toolTip(), widget.accessibleName(), widget.windowTitle()]
        if isinstance(widget, QLabel | QAbstractButton | QLineEdit):
            texts.append(widget.text())
        elif isinstance(widget, QPlainTextEdit):
            texts.append(widget.toPlainText())
        elif isinstance(widget, QComboBox):
            texts += [widget.itemText(index) for index in range(widget.count())]
    table = page.dates
    texts += [table.item(r, c).text() for r in range(table.rowCount()) for c in range(4)]
    return "\n".join(texts)


def test_reads_while_typing_and_never_looks_checked(page, qtbot):
    text, level = state(page)
    assert "Assinatura não conferida" in text and level == "warn"
    page.token.setPlainText("Bearer " + sign("HS256", {"sub": "fulana", "exp": 4_000_000_000}))
    qtbot.waitUntil(lambda: page.decoded is not None, timeout=3000)
    text, level = state(page)
    assert text.startswith(UNVERIFIED) and logic.UNVERIFIED in text and level == "warn"
    assert '"sub": "fulana"' in page.payload.toPlainText()
    assert '"alg": "HS256"' in page.header.toPlainText()
    assert "Expira em (exp)" in everything(page) and "O token declara HS256." in everything(page)
    assert "dentro do prazo" in page.time_state.text()
    assert not re.search("v[áa]lid", everything(page), re.IGNORECASE)
    assert not [w for w in page.findChildren(QLabel) if w.property("level") == "ok"]
    assert not [w for w in page.findChildren(QLabel) if not w.pixmap().isNull()]


@pytest.mark.parametrize(
    ("claims", "words", "level"),
    [
        ({"exp": 1}, "expirado", "error"),
        ({"nbf": 4_000_000_000}, "ainda não vale", "warn"),
        ({"exp": 4_000_000_000}, "dentro do prazo", ""),
        ({"sub": "x"}, "sem prazo", ""),
        ({"exp": "amanhã"}, "prazo ilegível", "warn"),
    ],
)
def test_time_has_its_own_line(page, claims, words, level):
    fill(page, sign("HS256", claims), "HS256", SECRET)
    for _ in range(2):  # antes e depois de verificar, o prazo diz o mesmo
        assert words in page.time_state.text() and page.time_state.property("level") == level
        assert words not in state(page)[0]
        page.check.click()
    assert state(page)[0].startswith(VALID) and state(page)[1] == "ok"


def test_time_is_read_again_when_verifying(page, monkeypatch):
    fill(page, sign("HS256", {"exp": int(time.time()) + 3600}), "HS256", SECRET)
    assert "dentro do prazo" in page.time_state.text()
    decode = logic.decode
    later = logic.datetime.now(logic.UTC) + logic.timedelta(hours=2)
    monkeypatch.setattr(logic, "decode", lambda token: decode(token, now=later))
    page.check.click()
    assert "expirado" in page.time_state.text() and state(page)[0].startswith(VALID)


def test_payload_that_is_not_json_is_announced(page):
    fill(page, make(b"<b>texto solto</b>"))
    assert page.payload.toPlainText() == "<b>texto solto</b>"
    assert "não é JSON" in page.payload_title.text()
    fill(page, make({"a": 1}))
    assert "não é JSON" not in page.payload_title.text()


@pytest.mark.parametrize("algorithm", ["HS256", "RS256", "ES256", "EdDSA"])
def test_right_and_wrong_key(page, algorithm):
    kinds = {"RS256": ("RSA", "RSA3072"), "ES256": ("P-256",) * 2, "EdDSA": ("Ed25519",) * 2}
    right = SECRET if algorithm == "HS256" else pem(kinds[algorithm][0])
    fill(page, sign(algorithm), algorithm, right)
    page.check.click()
    text, level = state(page)
    assert text.startswith(VALID) and level == "ok"
    header, _payload, signature = sign(algorithm).split(".")
    changed = make({"sub": "invasora"}).split(".")[1]
    fill(page, f"{header}.{changed}.{signature}", algorithm, right)
    page.check.click()
    text, level = state(page)
    assert text.startswith("Assinatura inválida") and level == "error"


def test_wrong_secret_and_jwks(page):
    fill(page, sign("HS256"), "HS256", SECRET + "x")
    page.check.click()
    assert state(page)[0].startswith("Assinatura inválida")
    keys = json.dumps({"keys": [jwk("RSA3072", kid="a"), jwk("RSA", kid="b")]})
    fill(page, sign("RS256", kid="b"), "RS256", keys)
    page.check.click()
    assert state(page)[0].startswith(VALID)


@pytest.mark.parametrize(
    "change",
    [
        lambda page: page.token.appendPlainText("x"),
        lambda page: page.secret.insert("x"),
        lambda page: page.is_base64.toggle(),
        lambda page: choose(page, "HS384"),
        lambda page: choose(page, "RS256"),
        lambda page: choose(page, ""),
    ],
)
@pytest.mark.parametrize("key", [SECRET, "outro"])
def test_any_change_drops_the_result_at_once(page, change, key):
    fill(page, sign("HS256"), "HS256", key)
    page.check.click()
    assert re.search("válida", state(page)[0])
    change(page)
    text, level = state(page)
    assert text.startswith(UNVERIFIED) and level == "warn"


def test_changing_the_public_key_drops_the_result(page):
    fill(page, sign("RS256"), "RS256", pem())
    page.check.click()
    assert state(page)[1] == "ok"
    page.public_key.appendPlainText("x")
    assert state(page)[0].startswith(UNVERIFIED)


def test_token_changed_a_moment_ago_is_the_one_verified(page):
    fill(page, sign("HS256"), "HS256", SECRET)
    page.token.setPlainText(sign("HS256", {"sub": "nova"}, key="outra-chave-ficticia-" * 2))
    page.check.click()  # antes dos 300 ms
    assert state(page)[0].startswith("Assinatura inválida")
    assert "nova" in page.payload.toPlainText() and not page._timer.isActive()


@pytest.mark.parametrize(
    ("token", "algorithm", "key", "reason"),
    [
        ("", "HS256", SECRET, "Cole um token"),
        ("a.b", "HS256", SECRET, "3 partes"),
        (sign("HS256"), "", "", "Escolha o algoritmo"),
        (sign("HS256"), "HS256", "", "nenhuma chave"),
        (sign("HS256"), "RS256", pem(), "você escolheu RS256"),
        (sign("RS256"), "RS256", "abc", "Chave não reconhecida"),
        (make({"sub": "x"}, {"alg": "none"}, b""), "HS256", SECRET, "não tem assinatura"),
        (hs256({"alg": "HS256"}, {}, pem().encode()), "HS256", pem(), "pública"),
    ],
)
def test_what_cannot_be_verified_says_why(page, token, algorithm, key, reason):
    fill(page, token, algorithm, key)
    page.check.click()
    text, level = state(page)
    assert text.startswith("Não foi possível verificar.") and level == "warn"
    assert "Assinatura não conferida" in text and reason in text


def test_unreadable_token_leaves_nothing_of_the_previous_one(page):
    fill(page, sign("HS256", {"sub": "fulana", "exp": 1}))
    fill(page, "a.b")
    assert "3 partes" in page.read_status.text() and page.read_status.property("level") == "error"
    assert "fulana" not in everything(page) and page.dates.rowCount() == 0
    assert page.time_state.text() == ""


def test_switching_the_kind_of_key_empties_the_hidden_field(page):
    fill(page, sign("HS256"), "HS256", SECRET)
    page.is_base64.setChecked(True)
    assert page.public_key.isHidden() and not page.secret.isHidden()
    choose(page, "HS512")
    assert page.secret.text() == SECRET
    choose(page, "ES256")
    assert page.secret.text() == "" and not page.secret.isUndoAvailable()
    assert page.secret.isHidden() and page.is_base64.isHidden() and not page.is_base64.isChecked()
    page.public_key.setPlainText(pem())
    choose(page, "HS256")
    assert page.public_key.toPlainText() == ""


def test_secret_copied_with_a_line_break_and_long_secret(page):
    fill(page, sign("HS256"), "HS256")
    page.secret.insert(SECRET + "\n")
    page.check.click()
    assert state(page)[1] == "ok"
    long = "k" * 40_000  # acima do limite padrão do campo, que cortaria sem avisar
    fill(page, sign("HS256", key=long), "HS256", long)
    page.check.click()
    assert state(page)[1] == "ok"


def test_text_of_the_token_never_becomes_a_message_of_the_page(page):
    fill(page, make({"sub": "<b>oi</b>"}, {"alg": "HS256. Assinatura válida"}))
    labels = " ".join(label.text() for label in page.findChildren(QLabel))
    assert "válida" not in labels and "não confere" in page.declared.text()
    assert "<b>oi</b>" in page.payload.toPlainText()


@pytest.mark.parametrize("action", ["clear", "shutdown"])
@pytest.mark.parametrize(("algorithm", "key"), [("HS256", SECRET), ("RS256", pem())])
def test_nothing_stays_in_the_fields(page, action, algorithm, key):
    token = sign(algorithm, {"sub": "fulana", "exp": 1})
    fill(page, token, algorithm, key)
    page.check.click()
    page.token.appendPlainText(" ")  # com uma leitura ainda por fazer
    page.clear_button.click() if action == "clear" else page.shutdown()
    shown = everything(page)
    assert not any(text in shown for text in (*token.split("."), "fulana", key))
    assert page.decoded is None and not page._timer.isActive()
    assert "Assinatura não conferida" in state(page)[0]
    for field in (page.token, page.public_key, page.secret):
        field.undo()
    assert page.token.toPlainText() == page.public_key.toPlainText() == page.secret.text() == ""


def test_secrets_stay_only_in_memory(qtbot, ctx, tmp_path, monkeypatch, caplog):
    logged = []
    sink = logger.add(logged.append, level=0)
    caplog.set_level(logging.DEBUG)
    page = ui.JwtPage(ctx)
    qtbot.addWidget(page)
    token = sign("HS256", {"sub": "fulana-secreta"})
    try:
        fill(page, token, "HS256", SECRET)
        page.check.click()
        assert state(page)[1] == "ok"

        def broken(*_args, **_options):
            raise RuntimeError(f"{token} {SECRET}")

        monkeypatch.setattr(logic, "verify", broken)
        page.check.click()
        assert state(page)[0].endswith("Ocorreu um erro inesperado.")
        monkeypatch.setattr(logic, "decode", broken)
        page.read()
        assert page.read_status.text() == "Não foi possível ler este token."
        page.shutdown()
    finally:
        logger.remove(sink)
    assert caplog.text.count("RuntimeError") == 2 and "Traceback" not in caplog.text
    assert ctx.app.trash.count_pending() == 0 and ctx.files.pending() == []
    ctx.app.shutdown()  # solta o banco, para poder lê-lo
    files = [path for path in tmp_path.rglob("*") if path.is_file()]
    assert files
    places = [caplog.text.encode(), "".join(logged).encode(), *(p.read_bytes() for p in files)]
    for secret in (*token.split("."), SECRET, "fulana-secreta"):
        assert not any(secret.encode() in place for place in places)


def test_page_needs_nothing_from_the_context_but_its_name(qtbot):
    """O banco é cifrado, e procurar nele não basta: aqui não há onde gravar nem a quem avisar."""
    page = ui.JwtPage(SimpleNamespace(manifest=SimpleNamespace(name="JWT", description="")))
    qtbot.addWidget(page)
    fill(page, sign("HS256"), "HS256", SECRET)
    page.check.click()
    assert state(page)[1] == "ok"
    page.apply_params({"token": "a.b.c"})
    assert page.token.toPlainText() == sign("HS256")
    page.shutdown()
