import base64
import json
import re
import time

import pytest

from .. import logic
from ..logic import JwtError, decode


def b64(data):
    if not isinstance(data, bytes):
        data = (data if isinstance(data, str) else json.dumps(data)).encode()
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def make(payload, header='{"alg":"HS256"}', signature=b"assinatura-falsa"):
    return f"{b64(header)}.{b64(payload)}.{b64(signature)}"


def error_chain(error):
    """O erro e todos os que vieram antes dele, mesmo escondidos por ``from None``."""
    while error is not None:
        yield error
        error = error.__cause__ or error.__context__


def fails(token):
    with pytest.raises(JwtError) as info:
        decode(token)
    assert [type(error) for error in error_chain(info.value)] == [JwtError]
    message = str(info.value)
    assert not re.search("v[áa]lid", message, re.IGNORECASE)
    for part in re.split(r"[.\s]", token):
        assert len(part) < 4 or part[:200] not in message + repr(info.value)
    return message


@pytest.mark.parametrize(
    "wrap",
    [
        "{}",
        "Bearer {}",
        "bearer  {}\n",
        "Authorization: Bearer {}",
        '"{}"',
        "'Bearer {}'",
        "\ufeff{}",
    ],
)
def test_reads_what_people_usually_paste(wrap):
    decoded = decode(wrap.format(make({"sub": "fulano", "nome": "João"})))
    assert decoded.header == {"alg": "HS256"} and decoded.declared_algorithm == "HS256"
    assert decoded.payload == {"sub": "fulano", "nome": "João"} and decoded.payload_is_json
    assert decoded.payload_text == '{\n  "sub": "fulano",\n  "nome": "João"\n}'
    assert decoded.warnings == (logic.UNVERIFIED,)


def test_line_breaks_inside_the_token():
    token = make({"sub": "fulano"})
    assert decode("\r\n ".join(re.findall(".{1,10}", token))).payload == {"sub": "fulano"}


def test_reading_never_looks_like_checking():
    decoded = decode(make({"sub": "fulano"}))
    assert "não conferida" in decoded.warnings[0]
    assert not hasattr(decoded, "status")
    assert "não conferida" in repr(decoded)
    texts = [decoded.header_text, decoded.payload_text, repr(decoded), *decoded.warnings]
    assert not re.search("v[áa]lid", " ".join(texts), re.IGNORECASE)


def test_repr_has_nothing_from_the_token():
    token = make({"sub": "fulano-secreto"}, {"alg": "HS256", "kid": "chave-secreta"})
    parts = logic._split(token)
    shown = repr(decode(token)) + repr(parts) + repr(parts.header)
    assert not any(text in shown for text in ("fulano", "chave-secreta", *token.split(".")))


@pytest.mark.parametrize("count", [1, 2, 4, 6])
def test_wrong_number_of_parts(count):
    assert f"aqui há {count}" in fails(".".join([b64({"alg": "HS256"})] * count))


def test_encrypted_token_is_explained():
    assert "cifrado (JWE)" in fails(".".join([b64({"alg": "dir", "enc": "A256GCM"})] * 5))


@pytest.mark.parametrize("token", ["", "  \n", '""', "Bearer "])
def test_nothing_to_read(token):
    assert decode_error(token)


def decode_error(token):
    with pytest.raises(JwtError) as info:
        decode(token)
    return str(info.value)


@pytest.mark.parametrize(
    ("index", "name"), [(0, "O cabeçalho"), (1, "O conteúdo"), (2, "A assinatura")]
)
def test_error_says_which_part_and_where(index, name):
    for bad in "+/*é\x00":
        parts = make({"sub": "fulano"}).split(".")
        parts[index] = parts[index][:4] + bad + parts[index][5:]
        message = fails(".".join(parts))
        assert message.startswith(name) and "posição 5" in message
    for ending in ("A", "QQ===", "QQ=", "QR", "="):  # cortado, preenchimento errado e bits sobrando
        parts[index] = ending
        assert decode_error(".".join(parts)).startswith(name)


def test_padding_is_accepted_with_a_warning():
    parts = make({"a": 1}, signature=b"1234").split(".")
    token = ".".join(part + "=" * (-len(part) % 4) for part in parts)
    assert "=" in token
    decoded = decode(token)
    assert decoded.payload == {"a": 1} and any('"="' in text for text in decoded.warnings)


@pytest.mark.parametrize("header", ["[]", '"x"', "nada", '{"alg":NaN}', b"\xff", b"", "[" * 5000])
def test_header_must_be_an_object(header):
    assert "cabeçalho não é um objeto" in fails(make({}, header))


@pytest.mark.parametrize(
    "payload", ["texto solto", b"\xff\x00\x1b[2J", "", '{"a":Infinity}', "[" * 5000]
)
def test_payload_that_is_not_json_is_shown_as_text(payload):
    decoded = decode(make(payload))
    assert not decoded.payload_is_json and isinstance(decoded.payload, str)
    assert any("não é um JSON" in text for text in decoded.warnings)
    assert "\x1b" not in decoded.payload_text and "\x00" not in decoded.payload_text


@pytest.mark.parametrize("payload", ["[1]", '"texto"', "7", "null"])
def test_payload_that_is_not_an_object(payload):
    decoded = decode(make(payload))
    assert decoded.payload == json.loads(payload) and decoded.payload_is_json
    assert any("não é um objeto" in text for text in decoded.warnings)


def test_numbers_and_repeated_keys_are_shown_as_written():
    big = "9" * 5000
    text = f'{{"a":12345678901234567890.123456789012345678901,"a":{big},"b":[],"c":{{}},"d":1E400}}'
    shown = decode(make(text)).payload_text
    assert "12345678901234567890.123456789012345678901" in shown and big in shown
    assert shown.count('"a": ') == 2 and '"b": []' in shown and '"c": {}' in shown
    assert "1E400" in shown


def test_invisible_characters_are_shown_escaped():
    payload = json.dumps({"a": "x\u202ey\x1b[0m\x9b\u2028\U000e0041\x7f"}, ensure_ascii=False)
    shown = decode(make(payload.replace("}", r',"b":"\ud800"}'))).payload_text
    assert r"x\u202ey\u001b[0m\u009b\u2028\udb40\udc41\u007f" in shown and r"\ud800" in shown
    assert json.loads(shown)["a"] == "x\u202ey\x1b[0m\x9b\u2028\U000e0041\x7f"
    shown.encode()  # sem substitutos soltos, que não podem ser gravados


def test_size_limit():
    assert "256 KB" in fails("A" * (logic.MAX_TOKEN + 1))
    big = make({"a": "x" * 150_000})
    assert len(big) < logic.MAX_TOKEN and len(decode(big).payload["a"]) == 150_000


@pytest.mark.parametrize(
    "payload",
    [
        '"' + '\\"' * 95_000,
        "[" * 90 + "1," * 90_000 + "1" + "]" * 90,
        "[" * 190_000,
        "[],{}" * 38_000,
        "\u202e" * 60_000,
    ],
)
def test_hostile_content_is_read_in_reasonable_time(payload):
    start = time.perf_counter()
    decoded = decode(make(payload))
    assert time.perf_counter() - start < 5
    assert len(decoded.payload_text) < 8_000_000


def test_unencoded_payload():
    decoded = decode(f"{b64({'alg': 'HS256', 'b64': False, 'crit': ['b64']})}.$texto.{b64(b'x')}")
    assert decoded.payload == "$texto"
