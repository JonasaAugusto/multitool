"""Backup portátil e Google Drive, sempre com o Google simulado."""

import asyncio
import io
import json
import zipfile

import pytest

from featherbox.core.context import create_services
from featherbox.core.crypto import Cipher, DpapiProtector, derive_key
from featherbox.core.tooldata import ToolData
from featherbox.services import gdrive
from featherbox.services.backup import (
    AutoBackup,
    BackupError,
    BackupManager,
    PasswordNotKeptError,
    WrongPasswordError,
)

PASSWORD = "senha de recuperacao"
N = 2**12
GOOGLE = {"google_client_id": "id-falso", "google_client_secret": "segredo-do-cliente-falso"}
SECRETS = ("sk-chave-deepseek-falsa", "refresh-token-falso", "segredo-do-cliente-falso")


class HttpError(Exception):
    def __init__(self, status):
        super().__init__(str(status))
        self.resp = type("R", (), {"status": status})()


class _Call:
    def __init__(self, function):
        self.execute = function


class FakeDrive:
    """Imita o suficiente do recurso files() da API v3."""

    def __init__(self):
        self.store: dict[str, dict] = {}
        self.log: list[str] = []
        self.counter = 0

    def files(self):
        return self

    def create(self, body, media_body=None, fields=None):
        def run():
            self.counter += 1
            file_id = f"id{self.counter}"
            content = media_body.getbytes(0, media_body.size()) if media_body else None
            self.store[file_id] = {**body, "content": content, "trashed": False}
            self.log.append(f"create:{body['name']}")
            return {"id": file_id}

        return _Call(run)

    def update(self, fileId, media_body, fields=None):
        def run():
            self.store[fileId]["content"] = media_body.getbytes(0, media_body.size())
            self.log.append(f"update:{fileId}")
            return {"id": fileId}

        return _Call(run)

    def get(self, fileId, fields):
        def run():
            if fileId not in self.store:
                raise HttpError(404)
            entry = self.store[fileId]
            size = len(entry["content"] or b"")
            return {"id": fileId, "trashed": entry["trashed"], "size": str(size)}

        return _Call(run)

    def get_media(self, fileId):
        return _Call(lambda: self.store[fileId]["content"])

    def list(self, q, **kwargs):
        def run():
            name = q.split("name = '", 1)[1].split("'", 1)[0]
            found = [
                {"id": i} for i, f in self.store.items() if f["name"] == name and not f["trashed"]
            ]
            return {"files": found}

        return _Call(run)


def _connected(services, drive_api):
    services.settings.set_secret("google_token", json.dumps({"refresh_token": SECRETS[1]}))
    drive = gdrive.GoogleDrive(services, api_factory=lambda credentials: drive_api)
    manager = BackupManager(services, drive)
    manager.set_password(PASSWORD, n=N)
    return manager


def _fill(services):
    services.settings.update(theme_mode="light", ping_interval_minutes=3, sidebar_expanded=False)
    services.settings.set_secret("deepseek_api_key", SECRETS[0])
    services.settings.set_state("session_active", True)
    services.tool_context("ping").data.add("alvos", {"url": "https://interno.exemplo.test"})
    services.tool_context("qr_code").data.set("preferencia", {"cor": "#000000"})


def test_password_rules(services):
    manager = BackupManager(services)
    with pytest.raises(BackupError):
        manager.export()
    with pytest.raises(BackupError):
        manager.set_password("curta", n=N)
    assert not manager.has_password


def test_zip_has_no_keys_tokens_or_plaintext(make_services):
    services = make_services(**GOOGLE)
    _fill(services)
    manager = _connected(services, FakeDrive())
    data = manager.export()
    local_key = services.paths.key_file.read_bytes()
    derived = services.settings.get_secret("backup_key").encode()
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert sorted(archive.namelist()) == ["dados.enc", "manifest.json"]
        manifest = archive.read("manifest.json")
        encrypted = archive.read("dados.enc")
    salt_info = json.loads(manifest)["kdf"]
    import base64

    key = derive_key(PASSWORD, base64.b64decode(salt_info["salt"]), n=N)
    plain = Cipher(key).decrypt_bytes(encrypted)
    for secret in (*SECRETS, PASSWORD):
        assert secret.encode() not in data and secret.encode() not in plain
    for forbidden in (local_key, derived, b"interno.exemplo"):
        assert forbidden not in data
    assert b"session_active" not in plain and b"interno.exemplo" in plain


def test_restore_on_clean_profile_with_real_dpapi(make_services, tmp_path):
    """PC novo: outra pasta de dados, outra chave local, só o zip e a senha."""
    origin = make_services("origem", **GOOGLE)
    _fill(origin)
    data = _connected(origin, FakeDrive()).export()

    clean = create_services(tmp_path / "perfil-limpo", protector=DpapiProtector(), env=origin.env)
    try:
        manager = BackupManager(clean)
        with pytest.raises(WrongPasswordError):
            manager.restore(data, "senha errada mesmo")
        assert clean.tool_context("ping").data.items("alvos") == []
        assert manager.restore(data, PASSWORD) == 2
        values = clean.settings.values
        assert (values.theme_mode, values.ping_interval_minutes, values.sidebar_expanded) == (
            "light",
            3,
            False,
        )
        targets = clean.tool_context("ping").data.items("alvos")
        assert targets[0][1] == {"url": "https://interno.exemplo.test"}
        assert clean.settings.get_secret("deepseek_api_key") is None
        assert clean.settings.get_secret("google_token") is None
        assert manager.has_password and manager.export()
        # Restaurar de novo (mesmas chaves primárias) e remover o que não está no backup.
        clean.tool_context("ping").data.add("alvos", {"url": "https://sobra.test"})
        assert manager.restore(data, PASSWORD) == 2
        assert len(clean.tool_context("ping").data.items("alvos")) == 1
    finally:
        clean.shutdown()


@pytest.mark.parametrize("data", [b"nao e zip", b""])
def test_restore_rejects_garbage(services, data):
    with pytest.raises(BackupError):
        BackupManager(services).restore(data, PASSWORD)


def test_restore_rejects_foreign_zip_and_absurd_cost(services):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("../fora.txt", "x")
    with pytest.raises(BackupError):
        BackupManager(services).restore(buffer.getvalue(), PASSWORD)
    buffer = io.BytesIO()
    manifest = {
        "format": "featherbox-backup",
        "version": 1,
        "kdf": {"name": "scrypt", "n": 2**30, "r": 8, "p": 1, "salt": "AAAA"},
    }
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("dados.enc", "x")
    with pytest.raises(BackupError, match="inválidos"):
        BackupManager(services).restore(buffer.getvalue(), PASSWORD)


def _zip(manifest: str, encrypted: bytes = b"x", compression=zipfile.ZIP_STORED) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression) as archive:
        archive.writestr("manifest.json", manifest)
        archive.writestr("dados.enc", encrypted)
    return buffer.getvalue()


def _patch_headers(data: bytes, local_offset: int, value: int) -> bytes:
    """Altera um campo de 2 bytes nos cabeçalhos local e central de todos os membros."""
    out = bytearray(data)
    for signature, offset in ((b"PK\x03\x04", local_offset), (b"PK\x01\x02", local_offset + 2)):
        start = out.find(signature)
        while start >= 0:
            out[start + offset : start + offset + 2] = value.to_bytes(2, "little")
            start = out.find(signature, start + 4)
    return bytes(out)


def _kdf_manifest(n: str) -> str:
    return (
        '{"format": "featherbox-backup", "version": 1, '
        f'"kdf": {{"name": "scrypt", "n": {n}, "r": 8, "p": 1, "salt": "AAAA"}}}}'
    )


def _corrupt_deflate() -> bytes:
    data = bytearray(_zip("{}" * 100, compression=zipfile.ZIP_DEFLATED))
    start = 30 + len("manifest.json")
    data[start : start + 4] = b"\xff\xff\xff\xff"
    return bytes(data)


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(_patch_headers(_zip("{}"), 8, 99), id="metodo-desconhecido"),
        pytest.param(_patch_headers(_zip("{}"), 6, 1), id="entrada-cifrada"),
        pytest.param(_corrupt_deflate(), id="deflate-corrompido"),
        pytest.param(_zip(_kdf_manifest("4096"), compression=zipfile.ZIP_BZIP2), id="bzip2"),
        pytest.param(_zip("[" * 200_000), id="json-profundo"),
        pytest.param(_zip(_kdf_manifest("Infinity")), id="custo-infinito"),
    ],
)
def test_restore_rejects_hostile_zip(services, data):
    with pytest.raises(BackupError) as caught:
        BackupManager(services).restore(data, PASSWORD)
    assert not isinstance(caught.value, WrongPasswordError)


@pytest.mark.parametrize(
    "plain",
    [
        pytest.param(b"[" * 200_000, id="json-profundo"),
        pytest.param(
            b'{"settings": {}, "tool_data": [["t", "c", "i", 1, 1' + b"0" * 400 + b", 1]]}",
            id="data-enorme",
        ),
        pytest.param(
            b'{"settings": {}, "tool_data": [["t", "c", "i", {"a": "\\ud800"}, 1, 1]]}',
            id="texto-impossivel-de-gravar",
        ),
        pytest.param(
            b'{"settings": {}, "tool_data": [["t", "c", "\\udfff", 1, 1, 1]]}',
            id="identificador-impossivel-de-gravar",
        ),
    ],
)
def test_restore_rejects_hostile_content(services, plain):
    kept = ToolData(services.db, services.cipher, "minha")
    kept.set("nota", "fica")
    key = derive_key(PASSWORD, b"\x00\x00\x00", n=N)
    data = _zip(_kdf_manifest(str(N)), Cipher(key).encrypt_bytes(plain))
    with pytest.raises(BackupError, match="inválido"):
        BackupManager(services).restore(data, PASSWORD)
    assert kept.get("nota") == "fica"


def test_restore_writes_in_batches_and_the_last_copy_of_a_record_wins(services, monkeypatch):
    """Gravados um a um, 3 mil registros deixavam a janela parada por 7 s."""
    records = [["t", "c", f"i{number}", {"n": number}, number, number] for number in range(450)]
    records.append(["t", "c", "i7", {"n": "último"}, 1, 2])
    plain = json.dumps({"settings": {}, "tool_data": records}).encode()
    key = derive_key(PASSWORD, b"\x00\x00\x00", n=N)
    data = _zip(_kdf_manifest(str(N)), Cipher(key).encrypt_bytes(plain))
    writes = []
    execute = services.db.execute

    def counting(sql, params=None):
        if sql.startswith("INSERT INTO tool_data"):
            writes.append(sql)
        return execute(sql, params)

    monkeypatch.setattr(services.db, "execute", counting)
    assert BackupManager(services).restore(data, PASSWORD) == 451
    assert len(writes) == 3
    restored = dict(ToolData(services.db, services.cipher, "t").items("c"))
    assert (
        len(restored) == 450
        and restored["i7"] == {"n": "último"}
        and restored["i449"] == {"n": 449}
    )


def test_automatic_backup_keeps_remote_file_from_another_computer(make_services):
    """PC novo: definir a senha e conectar não pode trocar o backup antigo por um vazio."""
    api = FakeDrive()
    old = make_services("antigo", **GOOGLE)
    _fill(old)
    file_id = _connected(old, api).backup_to_drive()
    original = api.store[file_id]["content"]

    new = make_services("novo", **GOOGLE)
    manager = _connected(new, api)
    auto = AutoBackup(manager)
    messages = []
    auto.finished.subscribe(lambda ok, message: messages.append(message))
    assert asyncio.run(auto.run()) is False
    assert api.store[file_id]["content"] == original and "Restaure" in messages[0]

    # Baixar e desistir (ou errar a senha) não libera a substituição.
    data = manager.download_from_drive()
    with pytest.raises(WrongPasswordError):
        manager.restore(data, "senha errada mesmo")
    assert asyncio.run(auto.run()) is False
    assert api.store[file_id]["content"] == original

    manager.restore(data, PASSWORD)
    assert asyncio.run(auto.run()) is True
    assert list(api.log).count(f"update:{file_id}") == 1


def test_manual_backup_may_replace_remote_file(make_services):
    api = FakeDrive()
    old = make_services("antigo", **GOOGLE)
    file_id = _connected(old, api).backup_to_drive()
    new = make_services("novo", **GOOGLE)
    auto = AutoBackup(_connected(new, api))
    assert asyncio.run(auto.run(replace=True)) is True
    assert api.log[-1] == f"update:{file_id}"
    assert asyncio.run(auto.run()) is True  # a partir daqui o envio automático segue normal


def test_drive_creates_once_then_updates_same_id(make_services):
    services = make_services(**GOOGLE)
    _fill(services)
    api = FakeDrive()
    manager = _connected(services, api)
    first = manager.backup_to_drive()
    second = manager.backup_to_drive()
    assert first == second
    assert api.log == [
        f"create:{gdrive.FOLDER_NAME}",
        f"create:{gdrive.FILE_NAME}",
        f"update:{first}",
    ]
    assert manager.download_from_drive() == api.store[first]["content"]

    # PC novo: sem ID salvo, acha pelo nome e continua usando o mesmo arquivo.
    services.settings.set_state("drive.file_id", None)
    assert manager.backup_to_drive() == first
    # Arquivo apagado no Drive: cria outro na mesma pasta.
    del api.store[first]
    assert manager.backup_to_drive() != first
    assert api.log.count(f"create:{gdrive.FOLDER_NAME}") == 1


def test_drive_with_real_client_library(make_services):
    """Confere as requisições geradas pela biblioteca oficial, sem rede."""
    from googleapiclient.discovery import build
    from googleapiclient.http import HttpMockSequence

    def ok(body):
        return ({"status": "200"}, json.dumps(body))

    http = HttpMockSequence(
        [
            ok({"files": []}),
            ok({"files": []}),
            ok({"id": "PASTA"}),
            ok({"id": "ZIP"}),
            ok({"id": "ZIP", "trashed": False}),
            ok({"id": "ZIP"}),
        ]
    )
    api = build("drive", "v3", http=http, cache_discovery=False, static_discovery=True)
    services = make_services(**GOOGLE)
    manager = _connected(services, api)
    manager.backup_to_drive()
    manager.backup_to_drive()
    methods = [(request[1], request[0].split("?")[0]) for request in http.request_sequence]
    assert methods[3] == ("POST", "https://www.googleapis.com/upload/drive/v3/files")
    assert methods[5] == ("PATCH", "https://www.googleapis.com/upload/drive/v3/files/ZIP")
    gdrive._build_api(manager.drive._credentials()).files()  # cliente real, descoberta local


def test_expired_refresh_token_disconnects(make_services):
    class RefreshError(Exception):
        pass

    class Broken(FakeDrive):
        def list(self, q, **kwargs):
            def run():
                raise RefreshError("invalid_grant: Token has been expired or revoked.")

            return _Call(run)

    services = make_services(**GOOGLE)
    manager = _connected(services, Broken())
    with pytest.raises(gdrive.NotConnectedError):
        manager.backup_to_drive()
    assert not manager.drive.is_connected


def test_connect_and_disconnect(make_services):
    services = make_services(**GOOGLE)
    seen = {}

    class Credentials:
        refresh_token = SECRETS[1]
        token = "access-falso"
        expiry = None
        scopes = gdrive.SCOPES
        granted_scopes = gdrive.SCOPES

    class Flow:
        def run_local_server(self, **kwargs):
            seen.update(kwargs)
            return Credentials()

    def factory(config, scopes):
        seen["scopes"] = scopes
        return Flow()

    drive = gdrive.GoogleDrive(services, flow_factory=factory)
    drive.connect()
    assert drive.is_connected
    assert seen["scopes"] == ["https://www.googleapis.com/auth/drive.file"]
    assert seen["host"] == "127.0.0.1" and seen["timeout_seconds"]
    stored = services.settings.get_secret("google_token")
    assert "segredo-do-cliente" not in stored
    assert SECRETS[1].encode() not in services.paths.credentials.read_bytes()
    assert not services.db.execute("SELECT 1 FROM config WHERE key LIKE 'secret.%'")
    revoked = []
    drive.disconnect(revoke=revoked.append)
    assert revoked == [SECRETS[1]] and not drive.is_connected


def test_real_flow_uses_pkce(make_services):
    services = make_services(**GOOGLE)
    drive = gdrive.GoogleDrive(services)
    flow = gdrive._build_flow(drive._client_config(), gdrive.SCOPES)
    flow.redirect_uri = "http://127.0.0.1:1/"
    url, _ = flow.authorization_url()
    assert "code_challenge_method=S256" in url and "drive.file" in url


def test_not_configured(services):
    with pytest.raises(gdrive.NotConfiguredError):
        gdrive.GoogleDrive(services).connect()


def test_auto_backup_groups_changes(make_services):
    services = make_services(**GOOGLE)
    api = FakeDrive()
    manager = _connected(services, api)
    auto = AutoBackup(manager, delay=0.05)
    results = []
    auto.finished.subscribe(lambda ok, message: results.append(ok))

    async def scenario():
        for _ in range(5):
            auto.request()
        async with asyncio.timeout(30):  # máquina lenta: espera o envio, e não o relógio
            while not results:
                await asyncio.sleep(0.01)
        await asyncio.sleep(0.2)  # um segundo envio apareceria aqui

    asyncio.run(scenario())
    assert results == [True]
    assert api.log.count(f"create:{gdrive.FILE_NAME}") == 1


def test_auto_backup_ignored_when_disabled_and_reports_failure(make_services):
    services = make_services(**GOOGLE)
    assert asyncio.run(AutoBackup(BackupManager(services)).run()) is False

    class Offline(FakeDrive):
        def list(self, q, **kwargs):
            raise OSError("sem rede")

    auto = AutoBackup(_connected(services, Offline()))
    results = []
    auto.finished.subscribe(lambda ok, message: results.append((ok, message)))
    assert asyncio.run(auto.run()) is False
    assert results[0][0] is False and "Drive" in results[0][1]


def test_restore_without_a_place_for_the_password_still_warns_the_screens(make_services):
    origin, target = make_services("origem"), make_services("destino")
    _fill(origin)
    manager = BackupManager(origin)
    manager.set_password(PASSWORD, n=N)
    data = manager.export()
    target.paths.credentials.write_bytes(b"isto nao e um banco " * 400)
    warned = []
    target.hub.data_restored.subscribe(lambda: warned.append(1))
    with pytest.raises(PasswordNotKeptError, match="Backup restaurado .*danificado"):
        BackupManager(target).restore(data, PASSWORD)
    assert warned == [1] and target.settings.values.ping_interval_minutes == 3
    assert len(target.tool_context("ping").data.items("alvos")) == 1
    with pytest.raises(BackupError, match="A senha não foi guardada"):
        BackupManager(target).set_password(PASSWORD, n=N)
