import pytest
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

from .. import vault_format as fmt

MINIMUM = fmt.KdfParams(memory_kib=65_536, iterations=3, lanes=4)
SALT = bytes(range(16))


@pytest.fixture
def no_derivation(monkeypatch):
    def forbidden(**_kwargs):
        raise AssertionError("a derivação não podia ter começado")

    monkeypatch.setattr(fmt, "Argon2id", forbidden)


# -- vetores oficiais ---------------------------------------------------------------
def test_argon2id_official_vector():
    """RFC 9106, seção 5.3."""
    kdf = Argon2id(
        salt=b"\x02" * 16,
        length=32,
        iterations=3,
        lanes=4,
        memory_cost=32,
        ad=b"\x04" * 12,
        secret=b"\x03" * 8,
    )
    assert kdf.derive(b"\x01" * 32).hex() == (
        "0d640df58d78766c08c037a34a8b53c9d01ef0452d75b65eb52520e96b01e659"
    )


def test_chacha20_poly1305_official_vector():
    """RFC 8439, seção 2.8.2."""
    key = bytes(range(0x80, 0xA0))
    nonce = bytes.fromhex("07000000 4041424344454647")
    associated = bytes.fromhex("50515253c0c1c2c3c4c5c6c7")
    plain = (
        b"Ladies and Gentlemen of the class of '99: If I could offer you only one tip for "
        b"the future, sunscreen would be it."
    )
    sealed = bytes.fromhex(
        "d31a8d34648e60db7b86afbc53ef7ec2a4aded51296e08fea9e2b5a736ee62d6"
        "3dbea45e8ca9671282fafb69da92728b1a71de0a9e060b2905d6a5b67ecd3b36"
        "92ddbd7f2d778b8c9803aee328091b58fab324e4fad675945585808b4831d7bc"
        "3ff4def08e4b7a9de576d26586cec64b6116"
        "1ae10b594f09e26a7e902ecbd0600691"  # etiqueta Poly1305
    )
    assert ChaCha20Poly1305(key).encrypt(nonce, plain, associated) == sealed
    assert ChaCha20Poly1305(key).decrypt(nonce, sealed, associated) == plain


# -- derivação ----------------------------------------------------------------------
def test_default_cost():
    assert (fmt.DEFAULT.memory_kib, fmt.DEFAULT.iterations, fmt.DEFAULT.lanes) == (262_144, 3, 4)


def test_derivation_passes_every_parameter():
    params = fmt.KdfParams(memory_kib=65_537, iterations=4, lanes=2)
    expected = Argon2id(salt=SALT, length=32, iterations=4, lanes=2, memory_cost=65_537)
    assert fmt.derive_key("senha fictícia", SALT, params) == expected.derive(
        "senha fictícia".encode()
    )


def test_accents_typed_in_either_form_give_the_same_key():
    composed = fmt.derive_key("cora\u00e7\u00e3o", SALT, MINIMUM)
    assert fmt.derive_key("corac\u0327a\u0303o", SALT, MINIMUM) == composed


@pytest.mark.parametrize(
    "values",
    [
        {"memory_kib": 4 * 1024**3},  # 4 TiB
        {"memory_kib": 1_048_577},
        {"memory_kib": 65_535},
        {"memory_kib": 8},
        {"memory_kib": 65_536.0},
        {"iterations": 0},
        {"iterations": 2},
        {"iterations": 11},
        {"iterations": True},
        {"iterations": "3"},
        {"lanes": 0},
        {"lanes": 17},
        {"lanes": 10_000},
        {"lanes": True},
        {"lanes": None},
    ],
)
def test_cost_outside_the_limits(values):
    with pytest.raises(fmt.VaultDamaged):
        fmt.KdfParams(**values)


def test_cost_at_the_limits():
    fmt.KdfParams(65_536, 3, 1)
    fmt.KdfParams(1_048_576, 10, 16)


@pytest.mark.parametrize("size", [0, 15, 65])
def test_salt_size(no_derivation, size):
    with pytest.raises(fmt.VaultDamaged):
        fmt.derive_key("senha fictícia", bytes(size), MINIMUM)


def test_lack_of_memory_does_not_weaken_the_cost(monkeypatch):
    calls = []

    class Starved:
        def __init__(self, **kwargs):
            calls.append(kwargs["memory_cost"])

        def derive(self, _secret):
            raise MemoryError

    monkeypatch.setattr(fmt, "Argon2id", Starved)
    with pytest.raises(fmt.VaultError, match="256 MiB"):
        fmt.derive_key("senha fictícia", SALT, fmt.DEFAULT)
    assert calls == [262_144]


def test_invalid_text_does_not_leak_through_the_error(no_derivation):
    with pytest.raises(fmt.VaultError) as caught:
        fmt.derive_key("segredo\ud800", SALT, MINIMUM)
    assert "segredo" not in repr(caught.value)
    assert caught.value.__context__ is None  # o UnicodeEncodeError guardaria a senha
