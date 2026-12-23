import base64
import json
import re
import time
from datetime import UTC, datetime, timedelta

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


NOW = datetime(2026, 12, 23, 12, tzinfo=UTC)
SECONDS = int(NOW.timestamp())
DAY = 86400


def at(**claims):
    return decode(make(claims), now=NOW)


@pytest.mark.parametrize(
    ("claims", "state"),
    [
        ({}, "sem prazo"),
        ({"nbf": SECONDS}, "sem prazo"),
        ({"exp": SECONDS + 1}, "dentro do prazo"),
        ({"exp": SECONDS + 0.5}, "dentro do prazo"),
        ({"exp": SECONDS}, "expirado"),
        ({"exp": SECONDS - 1}, "expirado"),
        ({"exp": 0}, "expirado"),
        ({"nbf": SECONDS + 1}, "ainda não vale"),
        ({"nbf": SECONDS + 1, "exp": SECONDS + 9}, "ainda não vale"),
        ({"nbf": SECONDS + 9, "exp": SECONDS - 9}, "expirado"),
    ],
)
def test_time_state(claims, state):
    assert at(**claims).time_state == state


@pytest.mark.parametrize(
    ("claims", "relation"),
    [
        ({"exp": SECONDS}, "expirou agora"),
        ({"exp": SECONDS - 1}, "expirou há 1 segundo"),
        ({"exp": SECONDS - 3 * DAY - 7}, "expirou há 3 dias"),
        ({"exp": SECONDS + 3600}, "expira em 1 hora"),
        ({"exp": SECONDS + 0.5}, "expira em menos de 1 segundo"),
        ({"nbf": SECONDS + 120}, "começa a valer em 2 minutos"),
        ({"nbf": SECONDS - 90 * DAY}, "começou a valer há 3 meses"),
        ({"iat": SECONDS - 800 * DAY}, "emitido há 2 anos"),
        ({"auth_time": SECONDS - 45 * DAY}, "login feito há 45 dias"),
    ],
)
def test_relative_dates(claims, relation):
    (date,) = at(**claims).dates
    assert date.relation == relation and [date.name] == list(claims)


def test_utc_and_local_time():
    (date,) = at(exp=SECONDS).dates
    assert date.utc == "23/12/2026 12:00:00 UTC"
    local = datetime.strptime(date.local, "%d/%m/%Y %H:%M:%S (UTC%z)")
    assert local == NOW


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        (str(SECONDS), "não é um número"),
        (None, "não é um número"),
        (True, "não é um número"),
        ([SECONDS], "não é um número"),
        (-1, "é negativo"),
        (SECONDS * 1000, "milissegundos"),
        (10**30, "grande demais"),
    ],
)
@pytest.mark.parametrize("name", ["exp", "nbf"])
def test_absurd_dates_become_warnings(name, value, reason):
    decoded = at(**{name: value})
    assert decoded.dates == () and decoded.time_state == "prazo ilegível"
    assert any(name in text and reason in text for text in decoded.warnings)
    # se o outro campo já resolve a questão, ele vale
    assert at(nbf=value, exp=SECONDS - 1).time_state == "expirado"


@pytest.mark.parametrize("number", ["1e400", "-1e400", "9" * 5000, "1e15"])
def test_dates_beyond_what_python_converts(number):
    decoded = decode(make(f'{{"exp":{number}}}'), now=NOW)
    assert decoded.dates == () and decoded.time_state == "prazo ilegível"


def test_far_future_is_shown_and_warned():
    decoded = at(exp=99_999_999_999)  # ano 5138: além do que o Windows converte para hora local
    assert "/5138 " in decoded.dates[0].utc and decoded.dates[0].local
    assert decoded.time_state == "dentro do prazo"
    assert any("10 anos" in text for text in decoded.warnings)


def test_contradictory_dates_are_warned():
    assert any("no futuro" in text for text in at(iat=SECONDS + 60).warnings)
    assert any("antes de começar" in text for text in at(nbf=SECONDS, exp=SECONDS).warnings)


def test_current_time_is_the_default():
    soon = int((datetime.now(UTC) + timedelta(hours=1)).timestamp())
    assert decode(make({"exp": soon})).time_state == "dentro do prazo"
    assert decode(make({"exp": soon - 7200})).time_state == "expirado"


def warned(token, text):
    return any(text in warning for warning in decode(token).warnings)


@pytest.mark.parametrize("name", ["none", "None", "nOnE", " NONE "])
@pytest.mark.parametrize("signature", [b"", b"falsa"])
def test_none_means_there_is_no_signature(name, signature):
    decoded = decode(make({}, {"alg": name}, signature))
    assert any("não tem assinatura" in text for text in decoded.warnings)
    assert decoded.declared_algorithm == name


@pytest.mark.parametrize("header", ["{}", '{"alg":1}', '{"alg":null}', '{"alg":""}'])
def test_missing_algorithm_is_warned(header):
    assert decode(make({}, header)).declared_algorithm == ""
    assert warned(make({}, header), "não declara um algoritmo")


def test_empty_signature_is_warned():
    assert warned(make({}, signature=b""), "assinatura está vazia")
    assert not warned(make({}), "assinatura está vazia")


def test_repeated_keys_are_warned():
    assert warned(make({}, '{"alg":"none","alg":"HS256"}'), "repetida no cabeçalho")
    for payload in ('{"sub":"a","sub":"b"}', '{"x":[{"sub":"a","s\\u0075b":"a"}]}'):
        assert warned(make(payload), "repetida no conteúdo")
    assert not warned(make('{"a":{"b":1},"b":1}'), "repetida")


@pytest.mark.parametrize("name", ["jku", "x5u", "jwk", "x5c"])
def test_key_from_the_header_is_never_used(name):
    token = make({}, {"alg": "RS256", name: "https://exemplo.invalid/chave"})
    assert warned(token, f"({name}). Isso nunca é usado nem buscado")
    decoded = decode(token)
    assert not re.search("v[áa]lid", " ".join(decoded.warnings), re.IGNORECASE)
