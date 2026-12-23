import base64
import copy
import json

import pytest
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

from .. import vault_format as fmt

MINIMUM = fmt.KdfParams(memory_kib=65_536, iterations=3, lanes=4)
SALT = bytes(range(16))
PASSWORD = "senha-mestra fictícia"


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


# -- cabeçalho ----------------------------------------------------------------------
@pytest.fixture(scope="module")
def vault():
    """(cabeçalho, chave) de um cofre pronto; uma derivação só para todos os testes."""
    return fmt.new_header(PASSWORD, MINIMUM)


def _flip(encoded, index=0):
    data = bytearray(base64.b64decode(encoded))
    data[index] ^= 1
    return base64.b64encode(data).decode()


def _changed(header, path, value):
    header = copy.deepcopy(header)
    *parents, last = path
    place = header
    for name in parents:
        place = place[name]
    place[last] = value(place[last]) if callable(value) else value
    return header


def test_header_round_trip(vault):
    header, key = vault
    stored = json.loads(json.dumps(header))
    assert fmt.open_header(stored, PASSWORD) == key and len(key) == 32
    assert header["versao"] == 1 and header["formato"] == "featherbox-cofre"
    assert header["kdf"] | {"sal": ""} == {
        "nome": "argon2id",
        "memoria_kib": 65_536,
        "iteracoes": 3,
        "vias": 4,
        "sal": "",
    }
    assert bytes(key) not in base64.b64decode(header["chave"]["dados"])


def test_header_layout_is_the_documented_one(vault):
    """Abre o cabeçalho sem usar o código do cofre: o formato não pode mudar por descuido."""
    header, key = vault
    kdf = header["kdf"]
    derived = Argon2id(
        salt=base64.b64decode(kdf["sal"]), length=32, iterations=3, lanes=4, memory_cost=65_536
    ).derive(PASSWORD.encode())
    associated = (
        f'["featherbox-cofre",1,"{header["id"]}","argon2id",65536,3,4,"{kdf["sal"]}"]'
    ).encode()
    nonce, sealed = (base64.b64decode(header["chave"][name]) for name in ("nonce", "dados"))
    assert ChaCha20Poly1305(derived).decrypt(nonce, sealed, associated) == key


@pytest.mark.parametrize(
    "password", ["", "senha-mestra ficticia", PASSWORD + " ", PASSWORD.upper()]
)
def test_wrong_password(vault, password):
    with pytest.raises(fmt.WrongPassword, match="Senha-mestra incorreta ou cofre danificado"):
        fmt.open_header(vault[0], password)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("id",), "0" * 32),
        (("kdf", "memoria_kib"), 65_537),
        (("kdf", "iteracoes"), 4),
        (("kdf", "vias"), 3),
        (("kdf", "sal"), _flip),
        (("chave", "nonce"), _flip),
        (("chave", "dados"), _flip),
        (("chave", "dados"), lambda value: _flip(value, 47)),  # etiqueta
    ],
)
def test_well_formed_change_fails_authentication(vault, path, value):
    with pytest.raises(fmt.WrongPassword):
        fmt.open_header(_changed(vault[0], path, value), PASSWORD)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("formato",), "featherbox-cofrf"),
        (("versao",), 0),
        (("versao",), True),
        (("versao",), 1.0),
        (("versao",), "1"),
        (("id",), "A" * 32),
        (("id",), "0" * 31),
        (("id",), "0" * 32 + "\n"),
        (("id",), None),
        (("kdf",), None),
        (("kdf", "nome"), "argon2i"),
        (("kdf", "memoria_kib"), 4 * 1024**3),
        (("kdf", "memoria_kib"), 8),
        (("kdf", "memoria_kib"), "65536"),
        (("kdf", "iteracoes"), 0),
        (("kdf", "vias"), 10_000),
        (("kdf", "vias"), True),
        (("kdf", "sal"), base64.b64encode(bytes(15)).decode()),
        (("kdf", "sal"), base64.b64encode(bytes(65)).decode()),
        (("kdf", "sal"), lambda value: value + "\n"),
        (("kdf", "sal"), lambda value: value.rstrip("=")),
        (("kdf", "sal"), "ção="),
        (("kdf", "sal"), ["AAAA"]),
        (("chave",), []),
        (("chave", "nonce"), base64.b64encode(bytes(11)).decode()),
        (("chave", "dados"), base64.b64encode(bytes(47)).decode()),
        (("chave", "dados"), ""),
        (("extra",), 1),
        (("kdf", "extra"), 1),
        (("chave", "extra"), 1),
    ],
)
def test_malformed_header_is_refused_before_deriving(vault, no_derivation, path, value):
    header = copy.deepcopy(vault[0])
    if path[-1] == "extra":
        place = header if len(path) == 1 else header[path[0]]
        place["extra"] = value
    else:
        header = _changed(header, path, value)
    with pytest.raises(fmt.VaultDamaged):
        fmt.open_header(header, PASSWORD)


@pytest.mark.parametrize("header", [None, [], "texto", {}, {"formato": "featherbox-cofre"}])
def test_header_of_another_kind(no_derivation, header):
    with pytest.raises(fmt.VaultDamaged):
        fmt.open_header(header, PASSWORD)


def test_each_missing_field_is_refused(vault, no_derivation):
    header = vault[0]
    for name in header:
        with pytest.raises(fmt.VaultDamaged):
            fmt.open_header({k: v for k, v in header.items() if k != name}, PASSWORD)
    for group in ("kdf", "chave"):
        for name in header[group]:
            partial = {k: v for k, v in header[group].items() if k != name}
            with pytest.raises(fmt.VaultDamaged):
                fmt.open_header(header | {group: partial}, PASSWORD)


def test_base64_with_leftover_bits_is_refused(no_derivation, vault):
    """ "AA==" e "AB==" decodificam igual; só a primeira escrita vale."""
    salt = base64.b64encode(bytes(16)).decode()
    assert salt.endswith("A==")
    with pytest.raises(fmt.VaultDamaged):
        fmt.open_header(_changed(vault[0], ("kdf", "sal"), salt[:-3] + "B=="), PASSWORD)


def test_newer_version_asks_for_an_update(vault, no_derivation):
    with pytest.raises(fmt.VaultError, match="Atualize o programa"):
        fmt.open_header(vault[0] | {"versao": 2, "novidade": 1}, PASSWORD)


def test_rewrap_keeps_the_vault_and_changes_the_password(vault):
    header, key = vault
    changed = fmt.rewrap(header, key, "outra senha fictícia", MINIMUM)
    assert changed["id"] == header["id"]
    assert changed["kdf"]["sal"] != header["kdf"]["sal"]
    assert changed["chave"]["nonce"] != header["chave"]["nonce"]
    assert fmt.same_key(fmt.open_header(changed, "outra senha fictícia"), key)
    with pytest.raises(fmt.WrongPassword):
        fmt.open_header(changed, PASSWORD)


def test_two_vaults_share_nothing(vault):
    header, key = fmt.new_header(PASSWORD, MINIMUM)
    assert header["id"] != vault[0]["id"] and key != vault[1]
    assert header["kdf"]["sal"] != vault[0]["kdf"]["sal"]


# -- registros ----------------------------------------------------------------------
KEY = bytes(range(32))
VAULT_ID, ITEM_ID = "a" * 32, "b" * 32
CONTENT = {"title": "Banco fictício", "password": "segredo-de-teste"}


def test_record_round_trip():
    record = fmt.seal(KEY, VAULT_ID, ITEM_ID, CONTENT)
    assert record.keys() == {"v", "n", "c"} and record["v"] == 1
    assert fmt.open_record(KEY, VAULT_ID, ITEM_ID, json.loads(json.dumps(record))) == CONTENT


def test_record_layout_is_the_documented_one():
    record = fmt.seal(KEY, VAULT_ID, ITEM_ID, CONTENT)
    plain = ChaCha20Poly1305(KEY).decrypt(
        base64.b64decode(record["n"]),
        base64.b64decode(record["c"]),
        f'["featherbox-cofre",1,"{VAULT_ID}","{ITEM_ID}"]'.encode(),
    )
    assert len(plain) == 256 and plain.rstrip(b" ").endswith(b"}")
    assert json.loads(plain) == CONTENT


@pytest.mark.parametrize(
    "place",
    [
        (bytes(32), VAULT_ID, ITEM_ID),
        (KEY, "c" * 32, ITEM_ID),
        (KEY, VAULT_ID, "c" * 32),
        (KEY, ITEM_ID, VAULT_ID),
    ],
    ids=["outra chave", "outro cofre", "outro item", "ids trocados"],
)
def test_record_out_of_place_is_refused(place):
    record = fmt.seal(KEY, VAULT_ID, ITEM_ID, CONTENT)
    with pytest.raises(fmt.VaultDamaged):
        fmt.open_record(*place, record)


def test_every_changed_bit_is_refused():
    record = fmt.seal(KEY, VAULT_ID, ITEM_ID, CONTENT)
    for field in ("n", "c"):
        for index in range(len(base64.b64decode(record[field]))):
            with pytest.raises(fmt.VaultDamaged):
                fmt.open_record(
                    KEY, VAULT_ID, ITEM_ID, record | {field: _flip(record[field], index)}
                )


@pytest.mark.parametrize(
    "change",
    [
        {"v": 0},
        {"v": True},
        {"v": None},
        {"n": ""},
        {"n": base64.b64encode(bytes(8)).decode()},
        {"n": 1},
        {"c": ""},
        {"c": base64.b64encode(bytes(15)).decode()},
        {"c": "não é base64"},
        {"extra": 1},
    ],
)
def test_malformed_record_is_refused(change):
    record = fmt.seal(KEY, VAULT_ID, ITEM_ID, CONTENT) | change
    with pytest.raises(fmt.VaultDamaged):
        fmt.open_record(KEY, VAULT_ID, ITEM_ID, record)


@pytest.mark.parametrize("record", [None, [], "texto", {}, {"v": 1}])
def test_record_of_another_kind(record):
    with pytest.raises(fmt.VaultDamaged):
        fmt.open_record(KEY, VAULT_ID, ITEM_ID, record)


def test_record_of_a_newer_version():
    with pytest.raises(fmt.VaultError, match="Atualize o programa"):
        fmt.open_record(KEY, VAULT_ID, ITEM_ID, {"v": 2, "outro": 1})


def test_nonces_never_repeat():
    records = [fmt.seal(KEY, VAULT_ID, ITEM_ID, CONTENT) for _ in range(5000)]
    assert len({record["n"] for record in records}) == len(records)
    assert len({record["c"] for record in records}) == len(records)


def test_size_does_not_reveal_the_password_length():
    short, long = (
        fmt.seal(KEY, VAULT_ID, ITEM_ID, {"title": "a", "password": "x" * size}) for size in (3, 60)
    )
    assert len(short["c"]) == len(long["c"])


def test_authentic_record_with_unexpected_content_does_not_leak():
    associated = f'["featherbox-cofre",1,"{VAULT_ID}","{ITEM_ID}"]'.encode()
    for plain in (b'{"segredo": ', b'["segredo"]', b"\xff segredo"):
        sealed = ChaCha20Poly1305(KEY).encrypt(bytes(12), plain, associated)
        record = {
            "v": 1,
            "n": base64.b64encode(bytes(12)).decode(),
            "c": base64.b64encode(sealed).decode(),
        }
        with pytest.raises(fmt.VaultDamaged) as caught:
            fmt.open_record(KEY, VAULT_ID, ITEM_ID, record)
        assert "segredo" not in str(caught.value)
        assert caught.value.__context__ is None  # o JSONDecodeError guarda o texto inteiro


def test_invalid_text_in_a_record_does_not_leak():
    with pytest.raises(fmt.VaultError) as caught:
        fmt.seal(KEY, VAULT_ID, ITEM_ID, {"password": "segredo\ud800"})
    assert "segredo" not in str(caught.value) and caught.value.__context__ is None
