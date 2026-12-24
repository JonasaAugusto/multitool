"""Formato e assinatura do latest.json. As chaves nascem no teste e só existem na memória."""

from __future__ import annotations

import base64
import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from conftest import FakeProtector
from featherbox.core import update_manifest, update_source
from featherbox.core.update_manifest import UpdateError, parse_version, signed_bytes, verify
from scripts import assinar

ROOT = Path(__file__).resolve().parents[1]
MAIN, SPARE, OTHER = (Ed25519PrivateKey.generate() for _ in range(3))
KEYS = (assinar.public_text(MAIN), assinar.public_text(SPARE))


def manifest(**package) -> dict:
    return {
        "format": 1,
        "version": "0.3.0",
        "notes": "Correções e ações novas.",
        "pub_date": "2026-12-26T12:00:00Z",
        "platforms": {
            "windows-x86_64": {
                "url": update_manifest.installer_url("0.3.0"),
                "size": 1000,
                "sha256": "a" * 64,
                "installed_size": 5000,
                **package,
            }
        },
    }


def sign(data: dict, key: Ed25519PrivateKey = MAIN) -> dict:
    signature = base64.b64encode(key.sign(signed_bytes(data))).decode()
    return {**data, "signature": signature}


def dump(data: dict, **options) -> bytes:
    return json.dumps(data, **options).encode()


@pytest.mark.parametrize("key", [MAIN, SPARE])
def test_both_keys_are_accepted(key):
    release = verify(dump(sign(manifest(), key)), KEYS)
    assert (release.version, release.size, release.installed_size) == ("0.3.0", 1000, 5000)


def test_unknown_key_or_no_key_is_refused():
    with pytest.raises(UpdateError, match="assinatura"):
        verify(dump(sign(manifest(), OTHER)), KEYS)
    with pytest.raises(UpdateError, match="assinatura"):
        verify(dump(sign(manifest())), ())


def test_order_and_spaces_do_not_matter():
    data = sign(manifest())
    backwards = dict(reversed(data.items()))
    assert verify(dump(backwards, indent=4), KEYS) == verify(
        dump(data, ensure_ascii=False, separators=(",", ":")), KEYS
    )


def _places(data: dict, path=()):
    for name, value in data.items():
        if isinstance(value, dict):
            yield from _places(value, (*path, name))
        else:
            yield (*path, name)


@pytest.mark.parametrize("path", [p for p in _places(manifest())], ids="-".join)
def test_any_changed_field_breaks_the_signature(path):
    data = sign(manifest())
    changed = copy.deepcopy(data)
    place = changed
    for name in path[:-1]:
        place = place[name]
    value = place[path[-1]]
    place[path[-1]] = value + 1 if isinstance(value, int) else value[:-1] + chr(ord(value[-1]) ^ 1)
    with pytest.raises(UpdateError, match="assinatura"):
        verify(dump(changed), KEYS)
    with pytest.raises(UpdateError, match="assinatura"):
        verify(dump({**data, "extra": "x"}), KEYS)


@pytest.mark.parametrize("signature", [None, "", "AAAA", "não é base64", 5, {"a": 1}])
def test_missing_or_short_signature(signature):
    data = manifest()
    if signature is not None:
        data["signature"] = signature
    with pytest.raises(UpdateError, match="assinatura"):
        verify(dump(data), KEYS)


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"[]",
        b"5",
        b"\xff\xfe",
        b"{" * 5000,
        b'{"a":' * 5000,
        b'{"a": 1, "a": 1}',
        b'{"a": 1.5}',
        b'{"a": 1e3}',
        b'{"a": NaN}',
        b'{"a": true}',
        b'{"a": null}',
        b'{"a": [1]}',
        b'{"a": ' + b"9" * 5000 + b"}",
    ],
)
def test_strange_json_is_refused(raw):
    with pytest.raises(UpdateError, match="formato"):
        verify(raw, KEYS)


def test_repeated_name_is_refused_even_when_signed():
    raw = dump(sign(manifest())).replace(b'{"format": 1,', b'{"format": 1, "format": 1,', 1)
    with pytest.raises(UpdateError, match="formato"):
        verify(raw, KEYS)


def test_lone_surrogate_is_refused():
    with pytest.raises(UpdateError):
        verify(b'{"notes": "\\ud800", "signature": "AAAA"}', KEYS)


def test_huge_manifest_is_refused():
    raw = dump(sign(manifest()))
    limit = update_manifest.MAX_MANIFEST
    assert verify(raw + b" " * (limit - len(raw)), KEYS)
    with pytest.raises(UpdateError, match="grande"):
        verify(raw + b" " * (limit - len(raw) + 1), KEYS)


@pytest.mark.parametrize(
    "package",
    [
        {"url": update_manifest.installer_url("0.3.1")},
        {"url": update_manifest.installer_url("0.3.0").replace("multitool", "outro")},
        {"url": update_manifest.installer_url("0.3.0").replace("https", "http")},
        {"url": update_manifest.installer_url("0.3.0") + "?x=1"},
        {"sha256": "a" * 63},
        {"sha256": "A" * 64},
        {"sha256": "a" * 64 + "\n"},
        {"sha256": 5},
        {"size": 0},
        {"size": -1},
        {"size": "1000"},
        {"size": 1024**3 + 1},
        {"installed_size": 0},
        {"installed_size": 10 * 1024**3 + 1},
    ],
)
def test_signed_but_wrong_package(package):
    with pytest.raises(UpdateError):
        verify(dump(sign(manifest(**package))), KEYS)


@pytest.mark.parametrize(
    "change",
    [{"format": 2}, {"notes": 5}, {"platforms": {}}, {"platforms": "x"}, {"version": 3}],
)
def test_signed_but_wrong_top(change):
    with pytest.raises(UpdateError):
        verify(dump(sign({**manifest(), **change})), KEYS)


@pytest.mark.parametrize(
    "text",
    ["", "1", "1.2", "1.2.3.4", "v1.2.3", "1.2.3-beta", "01.2.3", "1.2.3\n", " 1.2.3", "1.2.٣"],
)
def test_bad_versions(text):
    with pytest.raises(UpdateError):
        parse_version(text)


def test_versions_compare_as_numbers():
    assert parse_version("0.10.0") > parse_version("0.9.9")


def test_summary_is_the_same_as_the_model():
    assert update_manifest.summary("") == ""
    notes = (
        "## Novidades\n\n- Várias contas\n- Sincronizar\n\nBaixe WhatsApp-Lite-Setup.exe abaixo."
    )
    assert update_manifest.summary(notes) == "Novidades\nVárias contas\nSincronizar"
    assert update_manifest.summary("a\nb\nc\nd\ne\nf") == "a\nb\nc\nd"
    long = update_manifest.summary("x" * 1000)
    assert len(long) == 280 and long.endswith("…")


def test_product_addresses():
    base = "https://github.com/JonasaAugusto/multitool/releases/"
    assert update_source.SCHEME == "https"
    assert update_source.HOSTS == ("github.com", "*.githubusercontent.com")
    assert update_source.LATEST_URL == base + "latest/download/latest.json"
    assert update_manifest.installer_url("0.3.0") == base + "download/v0.3.0/Featherbox-Setup.exe"
    assert all(len(base64.b64decode(key, validate=True)) == 32 for key in update_source.PUBLIC_KEYS)
    # Trocar uma destas deixa sem atualização quem já instalou: veja docs/PUBLICAR.md.
    assert update_source.PUBLIC_KEYS == (
        "JvrctiIUNwOHvrQL2krF9k1onf2AGDzf6nq3HI4LI9M=",
        "c1hg4j/0nifhuDEnek0YnwdGcZ/xeHbcnsk+qbRaeN8=",
    )
    source = Path(update_source.__file__).read_text("utf-8")
    assert "import os" not in source and "environ" not in source and "open(" not in source


def test_release_job_needs_only_cryptography():
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]); import scripts.assinar;"
        "print([m for m in ('PySide6','httpx','loguru','pydantic','duckdb') if m in sys.modules])"
    )
    result = subprocess.run(
        [sys.executable, "-c", code, str(ROOT)], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == "[]"


# -- script --------------------------------------------------------------------
@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(assinar, "_protector", FakeProtector)
    monkeypatch.delenv(assinar.VARIABLE, raising=False)
    return tmp_path / "chaves"


def _private(folder: Path) -> list[str]:
    found = []
    for name in assinar.NAMES:
        raw = assinar.load_key(folder, name).private_bytes_raw()
        found += [raw.hex(), base64.b64encode(raw).decode()]
    return found


def test_generate_shows_only_public_keys_and_never_overwrites(folder, capsys):
    assert assinar.main(["gerar", "--pasta", str(folder)]) == 0
    shown = capsys.readouterr()
    for name in assinar.NAMES:
        assert assinar.public_text(assinar.load_key(folder, name)) in shown.out
    assert not any(secret in shown.out + shown.err for secret in _private(folder))
    before = {file.name: file.read_bytes() for file in folder.iterdir()}
    assert assinar.main(["gerar", "--pasta", str(folder)]) == 1
    assert {file.name: file.read_bytes() for file in folder.iterdir()} == before


def test_generate_refuses_git_and_onedrive(tmp_path, folder, monkeypatch):
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    (tmp_path / "OneDrive - Casa").mkdir()
    (tmp_path / "nuvem").mkdir()
    monkeypatch.setenv("ONEDRIVE", str(tmp_path / "nuvem"))
    for place in ("repo/sub", "OneDrive - Casa/x", "nuvem/x"):
        with pytest.raises(assinar.SignError):
            assinar.create_keys(tmp_path / place)
        assert not (tmp_path / place).exists()


def test_github_receives_the_key_by_standard_input(folder, monkeypatch, capsys):
    calls = []

    def run(command, **options):
        calls.append((command, options["input"]))
        return subprocess.CompletedProcess(command, len(calls) - 1, b"", b"")

    monkeypatch.setattr(assinar.subprocess, "run", run)
    arguments = ["gerar", "--pasta", str(folder), "--enviar-github"]
    assert assinar.main(arguments) == 0
    assert assinar.main(arguments) == 1  # o gh falhou; as chaves continuam as mesmas
    first, second = calls
    main_key = assinar.load_key(folder, "principal").private_bytes_raw()
    assert first == second and base64.b64decode(first[1]) == main_key
    assert "--env" in first[0] and not set(_private(folder)) & set(first[0])
    shown = capsys.readouterr()
    assert not any(secret in shown.out + shown.err for secret in _private(folder))


def test_copy_is_encrypted_with_the_password(folder, tmp_path, monkeypatch):
    assinar.create_keys(folder)
    target = tmp_path / "copia.pem"
    answers = iter(["senha comprida", "outra senha", "curta", "curta", *["senha comprida"] * 4])
    monkeypatch.setattr(assinar.getpass, "getpass", lambda _prompt: next(answers))
    arguments = ["copia", "--pasta", str(folder), "--saida", str(target)]
    assert assinar.main(arguments) == 1  # senhas diferentes
    assert assinar.main(arguments) == 1  # senha curta
    assert not target.exists()
    assert assinar.main(arguments) == 0
    mark = b"-----BEGIN"
    blocks = [mark + block for block in target.read_bytes().split(mark)[1:]]
    opened = [serialization.load_pem_private_key(b, b"senha comprida") for b in blocks]
    expected = [assinar.public_text(assinar.load_key(folder, n)) for n in assinar.NAMES]
    assert [assinar.public_text(key) for key in opened] == expected
    with pytest.raises(ValueError):
        serialization.load_pem_private_key(blocks[0], b"errada")
    assert assinar.main(arguments) == 1  # não troca a cópia existente


@pytest.fixture
def files(tmp_path):
    installer, notes = tmp_path / "Featherbox-Setup.exe", tmp_path / "notas.md"
    installer.write_bytes(b"MZ instalador de teste")
    notes.write_text("## Novidades\n- Ações", "utf-8")
    return installer, notes, tmp_path / "latest.json"


def _latest(folder, files, *more):
    installer, notes, target = files
    return assinar.main(
        ["latest", "--pasta", str(folder), "--instalador", str(installer), "--versao", "0.3.0"]
        + ["--notas", str(notes), "--tamanho-instalado", "5000", "--saida", str(target), *more]
    )


def test_latest_is_signed_and_checked(folder, files, monkeypatch):
    installer, _notes, target = files
    check = ["conferir", "--latest", str(target), "--instalador", str(installer)]
    public = assinar.create_keys(folder)
    assert _latest(folder, files) == 1  # a pública ainda não está no código
    assert not target.exists()
    monkeypatch.setattr(update_source, "PUBLIC_KEYS", tuple(public.values()))
    for more in ((), ("--chave", "reserva")):
        assert _latest(folder, files, *more) == 0
        assert assinar.main(check) == 0
    installer.write_bytes(b"MZ outro instalador")
    assert assinar.main(check) == 1


def test_key_from_the_environment(folder, files, monkeypatch, capsys):
    secret = base64.b64encode(MAIN.private_bytes_raw()).decode()
    monkeypatch.setattr(update_source, "PUBLIC_KEYS", KEYS)
    monkeypatch.setenv(assinar.VARIABLE, secret)
    assert _latest(folder, files) == 0
    monkeypatch.setenv(assinar.VARIABLE, secret[:-6] + "!!")
    assert _latest(folder, files) == 1
    shown = capsys.readouterr()
    assert secret[:20] not in shown.out + shown.err


def test_unexpected_error_shows_only_its_type(folder, files, monkeypatch, capsys):
    monkeypatch.setattr(assinar, "signing_key", lambda *_: (_ for _ in ()).throw(TypeError("abc")))
    assert _latest(folder, files) == 1
    assert capsys.readouterr().err == "Erro: TypeError.\n"


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI é do Windows")
def test_real_vault_belongs_to_this_user(tmp_path, monkeypatch):
    place = tmp_path / "chaves"
    public = assinar.create_keys(place)
    assert assinar.public_text(assinar.load_key(place, "reserva")) == public["reserva"]
    listing = subprocess.run(["icacls", str(place)], capture_output=True).stdout
    assert b"(I)" not in listing  # nada herdado da pasta de cima


def test_git_ignores_private_keys():
    ignored = (ROOT / ".gitignore").read_text("utf-8").splitlines()
    assert {"*.pem", "*.key", "*.dpapi"} <= set(ignored)
