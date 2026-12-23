"""Conferência da assinatura e ataques conhecidos. As chaves são geradas na hora."""

import builtins
import hashlib
import hmac
import io
import json
import logging
import re
import socket
import time

import pytest
from jwt.api_jws import PyJWS

from .. import logic
from ..logic import JwtError, Status, decode, verify
from .test_keys import (
    DER,
    certificate,
    jwk,
    pem,
    private,
    private_bytes,
    public_bytes,
    public_material,
)
from .test_logic import b64, error_chain, make

SECRET = "segredo-ficticio-" * 4
KINDS = {"RS": "RSA", "PS": "RSA", "ES256": "P-256", "ES384": "P-384", "ES512": "P-521"}
CLAIMS = {"sub": "fulano", "admin": False}


def kind_of(algorithm):
    return KINDS.get(algorithm) or KINDS.get(algorithm[:2]) or "Ed25519"


def sign(algorithm, claims=CLAIMS, *, key=None, **headers):
    if key is None:
        key = SECRET if algorithm.startswith("HS") else private(kind_of(algorithm))
    return PyJWS().encode(json.dumps(claims).encode(), key, algorithm, headers)


def key_for(algorithm):
    return SECRET if algorithm.startswith("HS") else pem(kind_of(algorithm))


def hs256(header, claims, secret):
    """Token HS256 montado à mão: a biblioteca se recusa a assinar com uma chave pública."""
    text = f"{b64(header)}.{b64(claims)}"
    return f"{text}.{b64(hmac.digest(secret, text.encode(), hashlib.sha256))}"


def refused(token, algorithm, key, **options):
    with pytest.raises(JwtError) as info:
        verify(token, algorithm, key, **options)
    assert [type(error) for error in error_chain(info.value)] == [JwtError]
    message = str(info.value)
    assert not any(part and part in message for part in (*token.split("."), key))
    return message


@pytest.mark.parametrize("algorithm", logic.ALGORITHMS)
def test_right_key_wrong_key_and_changed_token(algorithm):
    token, key = sign(algorithm), key_for(algorithm)
    result = verify(token, algorithm, key)
    assert result.status is Status.VALID and result.warnings == ()
    assert result.message == (
        "Assinatura válida para esta chave. Isso não confirma prazo, emissor nem permissões."
    )
    header, payload, signature = token.split(".")
    changed = b64(CLAIMS | {"admin": True})
    other = sign(algorithm, {"sub": "outro"}).split(".")[2]
    for forged in (
        f"{header}.{changed}.{signature}",
        f"{header}.{payload}.{other}",
        f"{header}.{payload}.{b64(b'curta')}",
        f"{b64({'alg': algorithm, 'x': 1})}.{payload}.{signature}",
    ):
        result = verify(forged, algorithm, key)
        assert result.status is Status.INVALID and "Não confie" in result.message


def test_other_key_is_invalid():
    assert verify(sign("HS256"), "HS256", SECRET + "x").status is Status.INVALID
    assert verify(sign("RS256"), "RS256", pem("RSA3072")).status is Status.INVALID
    assert verify(sign("RS256"), "RS256", json.dumps(jwk("RSA3072"))).status is Status.INVALID
    assert verify(sign("EdDSA", key=private("Ed448")), "EdDSA", pem("Ed25519")).status is (
        Status.INVALID
    )


def test_every_way_of_giving_the_key():
    token = sign("RS256", kid="b")
    keys = {"keys": [jwk("RSA3072", kid="a"), jwk("RSA", kid="b")]}
    for text in (json.dumps(jwk("RSA")), json.dumps(keys), certificate().decode()):
        assert verify(token, "RS256", text).status is Status.VALID
    assert "Escolha a chave certa" in refused(sign("RS256", kid="c"), "RS256", json.dumps(keys))
    raw = b"\x00\xff" * 32
    secret = b64(raw)
    token = sign("HS256", key=raw)
    assert verify(token, "HS256", secret, secret_is_base64=True).status is Status.VALID
    assert verify(token, "HS256", secret).status is Status.INVALID


@pytest.mark.parametrize("name", ["none", "None", "nOnE", "NONE", " none"])
@pytest.mark.parametrize("signature", [b"", b"falsa"])
@pytest.mark.parametrize("algorithm", ["HS256", "RS256", "ES256", "EdDSA"])
def test_none_is_never_verified(name, signature, algorithm):
    token = make(CLAIMS, {"alg": name}, signature)
    result = verify(token, algorithm, key_for(algorithm))
    assert result.status is Status.NOT_VERIFIED and "não tem assinatura" in result.message


@pytest.mark.parametrize("choice", ["none", "None", "", "hs256", "RS256 ", "ES256K", "HS256,RS256"])
def test_algorithm_must_be_one_of_the_list(choice):
    for token in (make(CLAIMS, {"alg": choice}, b""), sign("HS256")):
        with pytest.raises(JwtError, match="Escolha um destes"):
            verify(token, choice, SECRET)


@pytest.mark.parametrize("chosen", logic.ALGORITHMS)
def test_the_token_never_chooses_the_algorithm(chosen, monkeypatch):
    monkeypatch.setattr(logic, "_check_signature", lambda *args: pytest.fail("não devia conferir"))
    for declared in logic.ALGORITHMS:
        if declared != chosen:
            result = verify(sign(declared), chosen, key_for(chosen))
            assert result.status is Status.NOT_VERIFIED
            assert f"declara {declared}, e você escolheu {chosen}" in result.message


def test_the_library_receives_only_the_chosen_algorithm(monkeypatch):
    calls = []
    monkeypatch.setattr(PyJWS, "decode_complete", lambda *args, **options: calls.append(options))
    verify(sign("PS256"), "PS256", pem())
    assert calls == [{"algorithms": ["PS256"]}]


def test_without_a_key_nothing_is_checked():
    for key in ("", "  \n"):
        result = verify(sign("HS256"), "HS256", key)
        assert result.status is Status.NOT_VERIFIED
        assert result.message == "Assinatura não conferida: nenhuma chave foi informada."


@pytest.mark.parametrize(
    ("header", "reason"),
    [
        ('{"alg":"none","alg":"HS256"}', "repetida"),
        ('{"alg":"HS256","kid":"a","kid":"b"}', "repetida"),
        ({}, "não declara"),
        ({"alg": ["HS256"]}, "não declara"),
        ({"alg": "HS256", "b64": False, "crit": ["b64"]}, "b64"),
        ({"alg": "HS256", "b64": 0}, "b64"),
        ({"alg": "HS256", "crit": ["exp"], "exp": 1}, "crit"),
        ({"alg": "HS256", "crit": []}, "crit"),
        ({"alg": "HS256", "crit": ["b64"]}, "não foi possível usar"),
        ({"alg": "HS256", "kid": 7}, "kid"),
        ({"alg": "<b>x</b>\x1b[2J"}, "um nome fora do padrão"),
    ],
)
def test_strange_headers_are_not_verified(header, reason):
    result = verify(hs256(header, CLAIMS, SECRET.encode()), "HS256", SECRET)
    assert result.status is Status.NOT_VERIFIED and reason in result.message
    assert "\x1b" not in result.message


def test_empty_signature_is_not_verified():
    result = verify(make(CLAIMS, signature=b""), "HS256", SECRET)
    assert result.status is Status.NOT_VERIFIED and "vazia" in result.message


def test_signature_and_expiry_are_separate():
    now = int(time.time())
    for claims, state in (({"exp": now - 9}, "expirado"), ({"nbf": now + 99}, "ainda não vale")):
        token = sign("HS256", claims)
        assert verify(token, "HS256", SECRET).status is Status.VALID
        assert decode(token).time_state == state


def test_payload_that_is_not_an_object_can_be_verified():
    token = PyJWS().encode(b"texto solto", SECRET, "HS256")
    assert verify(token, "HS256", SECRET).status is Status.VALID


def test_weak_keys_are_warned(recwarn):
    tokens = hs256({"alg": "HS256"}, CLAIMS, b"123"), sign("RS256", key=private("RSA1024"))
    recwarn.clear()  # a biblioteca avisa ao assinar; ao conferir, o aviso é só o nosso
    short = verify(tokens[0], "HS256", "123")
    assert short.status is Status.VALID and "curto demais" in short.warnings[0]
    weak = verify(tokens[1], "RS256", pem("RSA1024"))
    assert weak.status is Status.VALID and "1024 bits" in weak.warnings[0]
    assert not recwarn.list


def test_malformed_and_huge_tokens_are_refused():
    header, payload, signature = sign("HS256").split(".")
    for token in (
        "",
        header,
        f"{header}.{payload}",
        f"{header}.{payload}.{signature}.x",
        f"{header}.{payload}.{signature}!",
        f"{header}.{payload}.{'A' * logic.MAX_TOKEN}",
        f"{b64('[' * 5000)}.{payload}.{signature}",
    ):
        assert refused(token, "HS256", SECRET)


@pytest.mark.parametrize("name", ["kid", "jku", "x5u"])
@pytest.mark.parametrize(
    "value",
    [
        "https://exemplo.invalid/jwks.json",
        "file:///C:/Windows/win.ini",
        "../../../etc/passwd",
        "NUL",
    ],
)
def test_header_never_opens_network_or_file(name, value, monkeypatch):
    verify(sign("RS256"), "RS256", pem())  # as bibliotecas são carregadas antes do bloqueio
    token = sign("RS256", **{name: value})

    def blocked(*args, **options):
        raise AssertionError("o cabeçalho do token não pode abrir nada")

    for owner, attribute in (
        (builtins, "open"),
        (io, "open"),
        (socket, "socket"),
        (socket, "getaddrinfo"),
        (socket, "create_connection"),
    ):
        monkeypatch.setattr(owner, attribute, blocked)
    results = [decode(token), verify(token, "RS256", pem())]
    message = refused(token, "RS256", json.dumps({"keys": [jwk(kid="a"), jwk(kid="b")]}))
    monkeypatch.undo()
    assert results[1].status is Status.VALID and value not in message


def test_key_inside_the_header_is_ignored():
    attacker = private("RSA3072")
    chain = ["".join(certificate().decode().splitlines()[1:-1])]
    token = sign("RS256", key=attacker, jwk=jwk("RSA3072"), x5c=chain)
    assert verify(token, "RS256", pem()).status is Status.INVALID
    assert verify(token, "RS256", "").status is Status.NOT_VERIFIED


def test_nothing_secret_in_logs_or_repr(caplog, capfd):
    caplog.set_level(logging.DEBUG)
    token = sign("HS256", {"sub": "fulano-secreto"}, kid="kid-secreto")
    shown = ""
    for key in (SECRET, "outra-chave-secreta"):
        shown += repr(verify(token, "HS256", key)) + repr(decode(token))
    refused(token, "HS256", private_bytes("RSA").decode())
    shown += caplog.text + "".join(capfd.readouterr())
    for text in (*token.split("."), SECRET, "secreto", "secreta"):
        assert text not in shown
    assert re.search("nao_verificada|valida", shown)


def test_public_key_as_hmac_secret_attack():
    """Troca de RS256 por HS256: o atacante assina com o texto da chave pública, que todos têm."""
    for name, text in public_material().items():
        for secret in {text.encode(), text.strip().encode(), (text.strip() + "\n").encode()}:
            forged = hs256({"alg": "HS256"}, CLAIMS | {"admin": True}, secret)
            result = verify(forged, "RS256", pem())
            assert result.status is Status.NOT_VERIFIED, name
            assert "declara HS256, e você escolheu RS256" in result.message
            assert "forjar tokens" in refused(forged, "HS256", secret.decode()), name


def test_public_key_decoded_from_base64_as_hmac_secret_attack():
    der = public_bytes("RSA", DER)
    forged = hs256({"alg": "HS256"}, CLAIMS | {"admin": True}, der)
    message = refused(forged, "HS256", b64(der), secret_is_base64=True)
    assert "forjar tokens" in message
    assert "forjar tokens" in refused(forged, "HS256", b64(pem().encode()), secret_is_base64=True)


def test_forged_token_with_the_rsa_label_is_invalid():
    forged = hs256({"alg": "RS256"}, CLAIMS | {"admin": True}, pem().encode())
    assert verify(forged, "RS256", pem()).status is Status.INVALID
