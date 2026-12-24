import asyncio
import os
import shutil
import time

import pytest
from pydantic import ValidationError

from featherbox.core.crypto import (
    Cipher,
    DpapiProtector,
    KeyUnavailableError,
    derive_key,
    load_or_create_data_key,
)
from featherbox.core.log import redact
from featherbox.core.registry import ToolRegistry
from featherbox.core.search import search_tools
from featherbox.core.staging import StagingError, safe_filename
from featherbox.services.deepseek import (
    AuthError,
    DeepSeekClient,
    DeepSeekError,
    MissingKeyError,
)


def test_dpapi_roundtrip_and_key_reuse(tmp_path):
    protector = DpapiProtector()
    path = tmp_path / "chave.dpapi"
    key = load_or_create_data_key(path, protector)
    assert load_or_create_data_key(path, protector) == key
    assert key not in path.read_bytes()


def test_new_key_reaches_the_disk_before_and_after_getting_its_name(tmp_path, monkeypatch):
    """O banco nasce logo depois: sem a chave no disco, uma queda de energia o deixaria ilegível."""
    path, steps = tmp_path / "chave.dpapi", []
    fsync, replace = os.fsync, os.replace

    def flushed(handle):
        fsync(handle)
        steps.append(("disco", os.fstat(handle).st_size))

    def renamed(source, target):
        replace(source, target)
        steps.append(("nome", os.path.getsize(target)))

    monkeypatch.setattr(os, "fsync", flushed)
    monkeypatch.setattr(os, "replace", renamed)
    load_or_create_data_key(path, DpapiProtector())
    size = path.stat().st_size
    assert size and steps == [("disco", size), ("nome", size), ("disco", size)]
    load_or_create_data_key(path, DpapiProtector())
    assert len(steps) == 3  # a chave que já existe só é lida


def test_unreadable_key_is_never_overwritten(tmp_path):
    path = tmp_path / "chave.dpapi"
    path.write_bytes(b"lixo")
    with pytest.raises(KeyUnavailableError):
        load_or_create_data_key(path, DpapiProtector())
    assert path.read_bytes() == b"lixo"


@pytest.mark.parametrize("damage", ["ausente", "de outro perfil"])
def test_data_without_its_key_is_not_opened_nor_changed(make_services, tmp_path, damage):
    """Abrir com outra chave apagaria os arquivos da Lixeira, que ela não reconhece."""
    services = make_services()
    services.tool_context("snippets").data.add("snippets", {"title": "Guardado"})
    kept = services.trash.create("ocr", "relatório.txt", b"conteudo")
    key, other = services.paths.key_file, make_services("outro").paths.key_file
    services.shutdown()
    original = key.read_bytes()
    key.unlink() if damage == "ausente" else key.write_bytes(other.read_bytes())
    before = services.paths.database.read_bytes()

    for _ in range(2):
        with pytest.raises(KeyUnavailableError):
            make_services()
    assert services.paths.database.read_bytes() == before
    assert key.exists() == (damage != "ausente")

    key.write_bytes(original)
    again = make_services()
    again.trash.cleanup(retention_days=7)
    assert again.trash.get(kept.id).path.read_bytes() == b"conteudo"
    assert len(again.tool_context("snippets").data.items("snippets")) == 1


def test_some_unreadable_data_does_not_prevent_opening(make_services):
    services = make_services()
    data = services.tool_context("snippets").data
    for number in range(3):
        data.add("snippets", {"title": str(number)})
    services.db.execute("UPDATE tool_data SET payload = 'estragado' WHERE rowid < 2")
    services.shutdown()
    assert len(make_services().tool_context("snippets").data.items("snippets")) == 1


def test_cleanup_keeps_a_file_whose_name_is_unreadable(services):
    kept = services.trash.create("ocr", "a.txt", b"1")
    services.db.execute("UPDATE artifacts SET details = 'estragado' WHERE id = ?", [kept.id])
    services.trash.cleanup(retention_days=7)
    assert kept.path.read_bytes() == b"1"
    assert services.trash.count_pending() == 1


def test_password_key_is_deterministic():
    a = derive_key("senha longa", b"s" * 16, n=2**12)
    assert a == derive_key("senha longa", b"s" * 16, n=2**12)
    assert a != derive_key("outra senha", b"s" * 16, n=2**12)
    Cipher(a)


def test_settings_persist_validate_and_notify(make_services):
    first = make_services()
    changes = []
    first.settings.changed.subscribe(changes.append)
    first.settings.update(theme_mode="light", ping_interval_minutes=5)
    first.settings.update(theme_mode="light")
    assert changes == [{"theme_mode", "ping_interval_minutes"}]
    with pytest.raises(ValidationError):
        first.settings.update(trash_retention_days=0)
    first.shutdown()
    second = make_services()
    assert second.settings.values.theme_mode == "light"
    assert second.settings.values.ping_interval_minutes == 5


def test_secrets_and_tool_data_are_encrypted_on_disk(make_services):
    services = make_services()
    services.settings.set_secret("deepseek_api_key", "sk-segredo-muito-secreto")
    services.tool_context("qr_code").data.set("nota", "conteudo-confidencial")
    services.trash.create("qr_code", "nome-confidencial.txt", b"x")
    path = services.paths.database
    services.shutdown()
    files = [*path.parent.glob("featherbox.duckdb*"), services.paths.credentials]
    raw = b"".join(file.read_bytes() for file in files)
    for text in (b"sk-segredo", b"conteudo-confidencial", b"nome-confidencial"):
        assert text not in raw
    again = make_services()
    assert again.settings.get_secret("deepseek_api_key") == "sk-segredo-muito-secreto"
    assert again.tool_context("qr_code").data.get("nota") == "conteudo-confidencial"
    assert again.trash.list_pending()[0].name == "nome-confidencial.txt"


def test_trash_lifecycle(services, tmp_path):
    trash = services.trash
    a = trash.create("t", "relatorio.txt", b"um")
    b = trash.create("t", "relatorio.txt", b"dois")
    assert trash.count_pending() == 2 and a.path != b.path

    folder = tmp_path / "restaurados"
    first = trash.save_to(a.id, folder / "um.txt")
    trash.save_to(b.id, folder / "dois.txt")
    assert first.read_bytes() == b"um"
    assert trash.count_pending() == 0 and not a.path.exists()

    c = trash.create("t", "c.txt", b"tres")
    with pytest.raises(StagingError):
        trash.save_to(c.id, services.paths.staging / "dentro.txt")
    trash.discard(c.id)
    assert trash.count_pending() == 0 and first.exists()


def test_interrupted_save_keeps_the_old_file_and_the_item(services, tmp_path, monkeypatch):
    trash, target = services.trash, tmp_path / "relatorio.txt"
    target.write_bytes(b"versao antiga")
    item = trash.create("t", "relatorio.txt", b"versao nova")

    def full_disk(source, destination, **options):
        with open(destination, "wb") as file:
            file.write(b"versao")
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as patch:
        patch.setattr(shutil, "copy2", full_disk)
        with pytest.raises(OSError, match="space"):
            trash.save_to(item.id, target)
    assert target.read_bytes() == b"versao antiga"
    assert [file.name for file in tmp_path.iterdir() if file.is_file()] == [target.name]
    assert trash.count_pending() == 1 and item.path.read_bytes() == b"versao nova"

    trash.save_to(item.id, target)
    assert target.read_bytes() == b"versao nova" and trash.count_pending() == 0


def test_cleanup_expires_only_old_items(services):
    trash = services.trash
    old = trash.create("t", "velho.txt", b"v")
    new = trash.create("t", "novo.txt", b"n")
    services.db.execute(
        "UPDATE artifacts SET created_at = ? WHERE id = ?", [time.time() - 8 * 86400, old.id]
    )
    assert trash.cleanup(retention_days=7) == 1
    assert [a.id for a in trash.list_pending()] == [new.id]
    assert not old.path.exists()


def test_failed_write_and_temp_dir_leave_nothing(services):
    with pytest.raises(RuntimeError), services.trash.writing("t", "x.bin") as path:
        path.write_bytes(b"parcial")
        raise RuntimeError("falhou")
    with services.trash.temp_dir("t") as folder:
        (folder / "intermediario").write_bytes(b"x")
    assert not folder.exists()
    assert services.trash.count_pending() == 0
    assert list(services.paths.staging.iterdir()) == []


def test_cleanup_only_removes_what_the_app_created(services):
    """FEATHERBOX_DATA_DIR pode apontar para uma pasta que já tem "tmp" ou "staging" do usuário."""
    paths, trash = services.paths, services.trash
    foreign = []
    for root in (paths.temp, paths.staging):
        for name in ("fotos", "backup-20240101"):
            (root / name).mkdir()
            foreign.append(root / name / "a.jpg")
        foreign.append(root / "c.txt")
    for file in foreign:
        file.write_bytes(b"do usuario")
    interrupted = trash.temp_dir("ocr")  # nunca sai do bloco: simula o app morto no meio
    leftover = interrupted.__enter__()
    (leftover / "intermediario").write_bytes(b"x")
    orphan = paths.staging / ("0123456789abcdef" * 2)
    orphan.mkdir()
    trash.purge_temp()
    trash.cleanup(retention_days=1, now=time.time() + 30 * 86400)
    assert not leftover.exists() and not orphan.exists()
    assert all(file.exists() for file in foreign)


@pytest.mark.parametrize(
    "raw", ["../../etc/passwd", "C:\\Windows\\x.dll", "con.txt", 'a<b>:"c|?*.txt', "...", ""]
)
def test_safe_filename(raw):
    name = safe_filename(raw)
    assert name and not set(name) & set('<>:"/\\|?*') and name != "con.txt"


def test_registry_discovers_without_importing_tools(tmp_path):
    good = tmp_path / "boa"
    good.mkdir()
    (good / "tool.toml").write_text(
        'id="boa"\nname="Boa"\ndescription="d"\ncategory="Dev"\nentry="ui:Pagina"\n', "utf-8"
    )
    bad = tmp_path / "ruim"
    bad.mkdir()
    (bad / "tool.toml").write_text('id="outro"', "utf-8")
    registry = ToolRegistry(tmp_path, package="pacote_inexistente")
    assert list(registry.manifests) == ["boa"] and "ruim" in registry.errors


def test_real_tools_and_search():
    registry = ToolRegistry()
    assert {"qr_code", "ping"} <= set(registry.manifests) and not registry.errors
    tools = [registry.get("qr_code"), registry.get("ping")]
    assert search_tools(tools, "codigo")[0].id == "qr_code"
    assert search_tools(tools, "uptime api")[0].id == "ping"
    assert search_tools(tools, "inexistente xyz") == []


def test_log_redaction():
    text = redact(
        "Authorization: Bearer abcdef123456 sk-abcdefghijk refresh_token='1//0abcdefghij'"
    )
    assert "abcdef123456" not in text and "sk-abcdefghijk" not in text and "0abcdef" not in text


def test_deepseek_against_fake_server(make_services, fake_deepseek):
    services = make_services(deepseek_base_url=fake_deepseek.url)
    message = "Informe sua chave da DeepSeek em Configurações (ou DEEPSEEK_API_KEY no .env)."
    with pytest.raises(MissingKeyError) as caught:
        asyncio.run(services.deepseek.chat([{"role": "user", "content": "oi"}]))
    assert str(caught.value) == message and fake_deepseek.requests == []

    services.settings.set_secret("deepseek_api_key", "chave-de-teste")
    fake_deepseek.reply = '{"ok": true}'
    data = asyncio.run(services.deepseek.chat_json([{"role": "user", "content": "json"}]))
    assert data == {"ok": True}
    assert fake_deepseek.requests[0]["model"] == "deepseek-flash"
    assert fake_deepseek.headers[0]["Authorization"] == "Bearer chave-de-teste"

    fake_deepseek.status = 401
    with pytest.raises(AuthError) as caught:
        asyncio.run(services.deepseek.chat([{"role": "user", "content": "oi"}]))
    assert "chave-de-teste" not in str(caught.value)


def test_deepseek_requires_https():
    with pytest.raises(DeepSeekError):
        DeepSeekClient(lambda: "k", base_url="http://exemplo.com")
