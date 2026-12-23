"""As chaves são geradas na hora e só existem durante os testes."""

import base64
import datetime
import functools
import json
import secrets

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed448, ed25519, rsa, x25519
from jwt.algorithms import ECAlgorithm, OKPAlgorithm, RSAAlgorithm

from ..keys import MAX_KEY, load_key
from ..logic import JwtError
from .test_logic import error_chain

PEM, DER = serialization.Encoding.PEM, serialization.Encoding.DER
SPKI = serialization.PublicFormat.SubjectPublicKeyInfo
PKCS1 = serialization.PublicFormat.PKCS1
PKCS8 = serialization.PrivateFormat.PKCS8
NO_PASSWORD = serialization.NoEncryption()
CURVES = {"P-256": ec.SECP256R1(), "P-384": ec.SECP384R1(), "P-521": ec.SECP521R1()}


@functools.cache
def private(kind):
    if kind in CURVES:
        return ec.generate_private_key(CURVES[kind])
    if kind.startswith("RSA"):
        return rsa.generate_private_key(65537, int(kind[3:] or 2048))
    return {
        "Ed25519": ed25519.Ed25519PrivateKey,
        "Ed448": ed448.Ed448PrivateKey,
        "X25519": x25519.X25519PrivateKey,
    }[kind].generate()


def public_bytes(kind="RSA", encoding=PEM, form=SPKI):
    return private(kind).public_key().public_bytes(encoding, form)


def pem(kind="RSA"):
    return public_bytes(kind).decode()


def private_bytes(kind="RSA", encoding=PEM, protection=NO_PASSWORD):
    return private(kind).private_bytes(encoding, PKCS8, protection)


def jwk(kind="RSA", *, secret=False, **extra):
    key = private(kind) if secret else private(kind).public_key()
    if kind.startswith("RSA"):
        maker = RSAAlgorithm
    else:
        maker = ECAlgorithm if kind in CURVES else OKPAlgorithm
    data = maker.to_jwk(key, as_dict=True)
    data.pop("key_ops", None)
    return data | extra


@functools.cache
def certificate(encoding=PEM):
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "exemplo.invalid")])
    start = datetime.datetime(2020, 1, 1)
    return (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(private("RSA").public_key())
        .serial_number(1)
        .not_valid_before(start)
        .not_valid_after(start + datetime.timedelta(days=1))
        .sign(private("RSA"), hashes.SHA256())
        .public_bytes(encoding)
    )


def load(algorithm, text, *, kid=None, is_base64=False):
    return load_key(algorithm, text, kid=kid, secret_is_base64=is_base64)


def refused(algorithm, text, **options):
    """A mensagem da recusa, depois de conferir que nada da chave foi junto."""
    with pytest.raises(JwtError) as info:
        load(algorithm, text, **options)
    assert [type(error) for error in error_chain(info.value)] == [JwtError]
    message = str(info.value)
    for piece in text.split():
        assert len(piece) < 12 or piece[:12] not in message
    return message


def wrap(data, width=64):
    text = base64.b64encode(data).decode()
    return "\n".join(text[i : i + width] for i in range(0, len(text), width))


def public_material():
    spki, cert = public_bytes(encoding=DER), certificate(DER)
    ssh = (
        private("RSA")
        .public_key()
        .public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH)
    )
    return {
        "PEM": pem(),
        "PEM PKCS#1": public_bytes(form=PKCS1).decode(),
        "PEM sem quebras": pem().replace("\n", ""),
        "PEM com quebras por extenso": pem().replace("\n", "\\n"),
        "PEM em base64": wrap(pem().encode()),
        "PEM sem a primeira linha": pem().split("\n", 1)[1],
        "DER em base64": base64.b64encode(spki).decode(),
        "DER em base64 com quebras": wrap(spki),
        "DER em base64 com quebras por extenso": wrap(spki).replace("\n", "\\n"),
        "DER em base64url": base64.urlsafe_b64encode(spki).decode().rstrip("="),
        "DER em hexadecimal": spki.hex(),
        "DER PKCS#1 em base64": wrap(public_bytes(encoding=DER, form=PKCS1)),
        "certificado": certificate().decode(),
        "certificado DER em base64": wrap(cert),
        "SSH": ssh.decode(),
        "SSH com comentário": ssh.decode() + " fulano@exemplo",
        "SSH só o miolo": ssh.decode().split()[1],
        "JWK": json.dumps(jwk()),
        "JWK cortada": json.dumps(jwk())[:-5],
        "JWKS": json.dumps({"keys": [jwk()]}, indent=2),
        "JWK em base64": wrap(json.dumps(jwk()).encode()),
        "curva elíptica": wrap(public_bytes("P-256", DER)),
        "Ed25519": wrap(public_bytes("Ed25519", DER)),
        "chave privada": private_bytes().decode(),
        "chave privada DER em base64": wrap(private_bytes(encoding=DER)),
        "chave privada com senha": wrap(
            private_bytes("P-256", DER, serialization.BestAvailableEncryption(b"x"))
        ),
    }


@pytest.mark.parametrize("is_base64", [False, True])
@pytest.mark.parametrize("algorithm", ["HS256", "HS384", "HS512"])
def test_keys_and_certificates_are_never_an_hmac_secret(algorithm, is_base64):
    for name, text in public_material().items():
        for changed in (text, f"  {text}\r\n", text.replace("\n", "\r\n")):
            message = refused(algorithm, changed, is_base64=is_base64)
            assert "não um segredo HMAC" in message, name


def test_symmetric_jwk_is_not_taken_as_the_secret_itself():
    text = json.dumps({"kty": "oct", "k": base64.urlsafe_b64encode(b"x" * 32).decode()})
    refused("HS256", text)
    refused("RS256", text)


def test_ordinary_secrets_are_kept_as_typed():
    for secret in (
        "s" * 64,
        "senha com espaço e acentuação: não é chave, ok?" * 2,
        "MII" + "A" * 61,
    ):
        assert load("HS512", secret) == (secret.encode(), ())
    for _ in range(50):  # segredos aleatórios não são confundidos com chaves
        for secret in (secrets.token_hex(64), secrets.token_urlsafe(64)):
            assert load("HS512", secret) == (secret.encode(), ())
    value, warnings = load("HS256", "s" * 40 + "\n")
    assert value.endswith(b"\n") and "quebra de linha" in warnings[0]


def test_base64_secret():
    raw = b"\xfb\xff" * 32
    for text in (base64.b64encode(raw).decode(), base64.urlsafe_b64encode(raw).decode()):
        for changed in (text, text.rstrip("="), f" {text[:20]}\n{text[20:]}\n"):
            assert load("HS512", changed, is_base64=True) == (raw, ())
    for text in ("não é base64!", "A"):
        assert "não está em base64" in refused("HS256", text, is_base64=True)


@pytest.mark.parametrize(("algorithm", "size"), [("HS256", 32), ("HS384", 48), ("HS512", 64)])
def test_short_secret_is_warned(algorithm, size):
    assert load(algorithm, "x" * size)[1] == ()
    assert "curto demais para uso real" in load(algorithm, "x" * (size - 1))[1][0]


@pytest.mark.parametrize("algorithm", ["HS256", "RS256", "EdDSA"])
def test_empty_and_huge_keys(algorithm):
    for text in ("", " \n"):
        assert "Nenhuma chave" in refused(algorithm, text)
    assert "limite" in refused(algorithm, "A" * (MAX_KEY + 1))


ACCEPTED = [
    ("RS256", "RSA"),
    ("RS512", "RSA"),
    ("PS384", "RSA"),
    ("ES256", "P-256"),
    ("ES384", "P-384"),
    ("ES512", "P-521"),
    ("EdDSA", "Ed25519"),
    ("EdDSA", "Ed448"),
]


@pytest.mark.parametrize(("algorithm", "kind"), ACCEPTED)
def test_public_keys_in_every_format(algorithm, kind):
    one = jwk(kind, kid="a", alg=algorithm, use="sig", key_ops=["verify"])
    for text in (pem(kind), "\ufeff" + pem(kind), json.dumps(jwk(kind)), json.dumps(one)):
        key, warnings = load(algorithm, text)
        assert key.public_bytes(PEM, SPKI) == public_bytes(kind) and warnings == ()


@pytest.mark.parametrize("algorithm", ["RS256", "PS256", "ES256", "ES384", "ES512", "EdDSA"])
@pytest.mark.parametrize("kind", ["RSA", *CURVES, "Ed25519", "X25519"])
def test_key_of_another_type_or_curve_is_refused(algorithm, kind):
    if (algorithm, kind) in ACCEPTED or (algorithm, kind) == ("PS256", "RSA"):
        return
    assert f"não serve para {algorithm}" in refused(algorithm, pem(kind))
    if kind != "X25519":
        assert f"não serve para {algorithm}" in refused(algorithm, json.dumps(jwk(kind)))


@pytest.mark.parametrize("kind", ["RSA", "P-256", "Ed25519"])
def test_private_key_is_refused_with_advice(kind):
    algorithm = {"RSA": "RS256", "P-256": "ES256", "Ed25519": "EdDSA"}[kind]
    protected = serialization.BestAvailableEncryption(b"x")
    for text in (
        private_bytes(kind).decode(),
        private_bytes(kind, protection=protected).decode(),
        wrap(private_bytes(kind, DER)),
        wrap(private_bytes(kind, DER, protected)),
        json.dumps(jwk(kind, secret=True)),
        json.dumps({"keys": [jwk(kind), jwk(kind, secret=True)]}),
        pem(kind) + private_bytes(kind).decode(),
    ):
        assert "Não a cole em lugar nenhum" in refused(algorithm, text)


def test_weak_rsa_key_is_warned():
    assert "1024 bits" in load("RS256", pem("RSA1024"))[1][0]
    assert "1024 bits" in load("PS256", json.dumps(jwk("RSA1024")))[1][0]


def test_certificate_gives_the_key_and_says_what_was_not_checked():
    text = certificate().decode()  # vencido desde 2020
    key, (warning,) = load("RS256", text)
    assert key.public_bytes(PEM, SPKI) == public_bytes()
    assert "não foram conferidas" in warning
    assert "só o primeiro" in load("RS256", text + text)[1][1]
    assert "certificado está cortado" in refused("RS256", text[:200])


def test_jwks_uses_the_key_with_the_same_kid():
    entries = [jwk("RSA", kid="a"), jwk("RSA3072", kid="b"), "lixo", jwk("P-256", kid="c")]
    text = json.dumps({"keys": entries})
    assert load("RS256", text, kid="b")[0].key_size == 3072
    assert load("RS256", text, kid="a")[0].key_size == 2048
    assert "nenhuma chave tem o kid" in refused("RS256", text, kid="outra")
    assert "não traz kid" in refused("RS256", text)
    assert "não serve para RS256" in refused("RS256", text, kid="c")
    double = json.dumps({"keys": [jwk(kid="a"), jwk("RSA3072", kid="a")]})
    assert "mais de uma" in refused("RS256", double, kid="a")
    single = json.dumps({"keys": [jwk(kid="a")]})
    assert load("RS256", single)[0].key_size == 2048
    assert "nenhuma chave tem o kid" in refused("RS256", single, kid="b")


def test_single_jwk_with_another_kid_is_warned():
    assert "kid" in load("RS256", json.dumps(jwk(kid="a")), kid="b")[1][0]


@pytest.mark.parametrize(
    "text",
    [
        "{",
        "[]",
        "{}",
        '{"keys":[]}',
        '{"keys":{}}',
        '{"keys":[1]}',
        '{"kty":"RSA"}',
        '{"kty":["RSA"]}',
        '{"kty":"RSA","kty":"RSA"}',
        '{"kty":"RSA","n":"AQAB","e":"AA"}',
        '{"kty":"RSA","n":1,"e":[]}',
        "[" * 100_000,
        "-----BEGIN PUBLIC KEY-----\nAAAA\n-----END PUBLIC KEY-----",
        "-----BEGIN PUBLIC KEY-----",
        "um texto qualquer que não é chave",
        "https://exemplo.invalid/jwks.json",
        "C:\\chaves\\publica.pem",
    ],
)
def test_broken_keys_give_a_clear_message(text):
    assert refused("RS256", text)


@pytest.mark.parametrize("extra", [{"alg": "RS512"}, {"use": "enc"}, {"key_ops": ["encrypt"]}])
def test_jwk_meant_for_something_else_is_refused(extra):
    assert "A JWK declara" in refused("RS256", json.dumps(jwk(**extra)))
