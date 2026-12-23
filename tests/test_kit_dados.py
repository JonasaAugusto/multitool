"""Kit sem Qt: dados salvos, eventos e serviço em segundo plano."""

from __future__ import annotations

import importlib
import itertools
import json
import logging
import os
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from loguru import logger as loguru_logger

from featherbox.core import tooldata
from featherbox.core.log import setup_logging
from featherbox_kit import events, service
from featherbox_kit.data import JsonData, MemoryData
from featherbox_kit.files import FileError

ROOT = Path(__file__).resolve().parents[1]


# -- a mesma bateria para os três armazenamentos ------------------------------
@pytest.fixture(params=["app", "memoria", "json"])
def store(request, tmp_path, monkeypatch):
    if request.param == "memoria":
        return MemoryData()
    if request.param == "json":
        return JsonData(tmp_path / "dados.json")
    # A ordem no banco vem do relógio, que pode repetir o valor em gravações seguidas.
    clock = itertools.count(1_700_000_000)
    monkeypatch.setattr(tooldata, "time", SimpleNamespace(time=lambda: float(next(clock))))
    return request.getfixturevalue("tool_context")("qr_code").data


def test_key_values(store):
    assert store.get("estilo") is None
    assert store.get("estilo", "padrão") == "padrão"
    store.set("estilo", "olá, João")
    store.set("estilo", "até amanhã")
    assert store.get("estilo", "padrão") == "até amanhã"
    for value in (False, 0, "", []):
        store.set("vazio", value)
        assert store.get("vazio", "padrão") == value
    store.delete("estilo")
    store.delete("estilo")
    assert store.get("estilo") is None


def test_items_keep_creation_order_and_ids(store):
    first, second, third = (store.add("alvos", {"n": n}) for n in range(3))
    assert len({first, second, third}) == 3
    store.put("alvos", first, {"n": "mudou"})
    assert store.items("alvos") == [(first, {"n": "mudou"}), (second, {"n": 1}), (third, {"n": 2})]
    store.remove("alvos", second)
    store.put("alvos", second, {"n": "voltou"})
    assert [item_id for item_id, _ in store.items("alvos")] == [first, third, second]


def test_missing_items(store):
    assert store.item("alvos", "nada") is None
    assert store.items("alvos") == []
    store.remove("alvos", "nada")


def test_collections_and_keys_do_not_mix(store):
    store.set("a", 1)
    store.put("outra", "a", 2)
    assert (store.get("a"), store.item("outra", "a")) == (1, 2)
    assert store.items("outra") == [("a", 2)]


def test_values_are_copies(store):
    value = {"tags": ["a"]}
    item_id = store.add("snippets", value)
    value["tags"].append("b")
    store.item("snippets", item_id)["tags"].append("c")
    store.items("snippets")[0][1]["tags"].append("d")
    assert store.item("snippets", item_id) == {"tags": ["a"]}


def test_values_follow_json_rules(store):
    item_id = store.add("c", {"par": (1, 2), 3: "três"})
    assert store.item("c", item_id) == {"par": [1, 2], "3": "três"}
    for value in ({1, 2}, Path("x"), b"x"):
        with pytest.raises(TypeError):
            store.put("c", item_id, value)
    with pytest.raises(UnicodeEncodeError):
        store.put("c", item_id, "\ud800")
    assert store.item("c", item_id) == {"par": [1, 2], "3": "três"}


def test_none_counts_as_missing(store):
    item_id = store.add("c", None)
    assert store.item("c", item_id) is None and store.items("c") == []


def test_transaction_is_all_or_nothing(store):
    store.set("a", 1)
    kept = store.add("c", "fica")
    with pytest.raises(ZeroDivisionError), store.transaction():
        store.set("a", 2)
        store.remove("c", kept)
        assert store.get("a") == 2 and store.items("c") == []
        raise ZeroDivisionError
    assert store.get("a") == 1 and store.items("c") == [(kept, "fica")]
    with store.transaction():
        store.set("a", store.get("a") + 1)
        with store.transaction():  # faz parte da primeira
            store.set("b", 3)
    assert (store.get("a"), store.get("b")) == (2, 3)


def test_transaction_error_undoes_the_inner_one_too(store):
    with pytest.raises(ZeroDivisionError), store.transaction():
        with store.transaction():
            store.set("a", 1)
        raise ZeroDivisionError
    assert store.get("a") is None


def test_transaction_keeps_other_threads_waiting(store):
    store.set("total", 0)

    def count():
        for _ in range(10):
            with store.transaction():
                store.set("total", store.get("total") + 1)

    threads = [threading.Thread(target=count) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert store.get("total") == 40


# -- arquivo JSON -------------------------------------------------------------
def test_json_file_appears_only_on_first_write(tmp_path):
    path = tmp_path / "nova" / "dados.json"
    data = JsonData(path)
    data.items("alvos"), data.get("x"), data.delete("x")
    assert not path.parent.exists()
    item_id = data.add("alvos", {"url": "https://saúde.test"})
    assert "saúde" in path.read_text("utf-8")
    assert [p.name for p in path.parent.iterdir()] == ["dados.json"]
    assert JsonData(str(path)).items("alvos") == [(item_id, {"url": "https://saúde.test"})]


@pytest.mark.parametrize("step", ["fsync", "replace"])
def test_failed_write_keeps_previous_content(tmp_path, monkeypatch, step):
    path = tmp_path / "dados.json"
    data = JsonData(path)
    data.set("a", 1)
    before = path.read_bytes()

    def fail(*args):
        raise OSError("disco cheio")

    with monkeypatch.context() as patch:
        patch.setattr(os, step, fail)
        with pytest.raises(FileError):
            data.set("a", 2)
    assert path.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir()] == ["dados.json"]
    assert data.get("a") == 1


def test_transaction_writes_the_file_once(tmp_path, monkeypatch):
    path = tmp_path / "dados.json"
    data, replaced, real = JsonData(path), [], os.replace
    monkeypatch.setattr(os, "replace", lambda *args: (replaced.append(args), real(*args)))
    with data.transaction():
        data.set("a", 1)
        data.add("c", 2)
        assert not path.exists()
    assert len(replaced) == 1 and data.get("a") == 1
    before = path.read_bytes()
    with data.transaction():
        data.get("a")
    assert len(replaced) == 1 and path.read_bytes() == before


@pytest.mark.parametrize(
    "content",
    [b"", b'{"alvos": {"a": ', b"[]", b'{"alvos": []}', b"\xff\xfe\x00", b"[" * 200_000],
    ids=["vazio", "cortado", "lista", "colecao", "binario", "profundo"],
)
def test_unreadable_file_is_never_overwritten(tmp_path, content):
    path = tmp_path / "dados.json"
    path.write_bytes(content)
    data = JsonData(path)
    for action in (
        lambda: data.get("a"),
        lambda: data.items("alvos"),
        lambda: data.set("a", 1),
        lambda: data.add("alvos", {}),
        lambda: data.remove("alvos", "a"),
    ):
        with pytest.raises(FileError):
            action()
    assert path.read_bytes() == content


def test_folder_in_place_of_the_file_is_a_file_error(tmp_path):
    with pytest.raises(FileError):
        JsonData(tmp_path).set("a", 1)


def test_file_saved_by_notepad_is_read(tmp_path):
    path = tmp_path / "dados.json"
    path.write_text(json.dumps({"_kv": {"a": "é"}}), encoding="utf-8-sig")
    assert JsonData(path).get("a") == "é"


# -- eventos ------------------------------------------------------------------
def test_old_events_module_is_the_kit_module():
    old = importlib.import_module("featherbox.core.events")
    assert old is events
    assert importlib.import_module("featherbox.core").events is events


def _emit_in_thread(event, *args):
    thread = threading.Thread(target=event.emit, args=args)
    thread.start()
    thread.join()


def test_dispatcher_of_the_app_reaches_kit_events(monkeypatch):
    from featherbox.core.events import set_dispatcher

    monkeypatch.setattr(events, "_dispatcher", None)
    waiting, received = [], []
    event = events.Event()
    event.subscribe(received.append)
    _emit_in_thread(event, "direto")
    assert received == ["direto"]
    set_dispatcher(waiting.append)
    _emit_in_thread(event, "reencaminhado")
    assert received == ["direto"] and len(waiting) == 1
    waiting.pop()()
    event.emit("principal")
    assert received == ["direto", "reencaminhado", "principal"] and not waiting


def test_broken_listener_does_not_stop_the_others(caplog):
    received = []
    event = events.Event()
    event.subscribe(lambda: 1 / 0)
    unsubscribe = event.subscribe(lambda: received.append(1))
    with caplog.at_level(logging.ERROR, "featherbox_kit.events"):
        event.emit()
    assert received == [1] and "ZeroDivisionError" in caplog.text
    unsubscribe()
    unsubscribe()
    event.emit()
    assert received == [1]


# -- serviço ------------------------------------------------------------------
def test_old_service_module_is_the_kit_module(services):
    old = importlib.import_module("featherbox.core.tool")
    assert old is service
    assert importlib.import_module("featherbox.core").tool is service
    assert isinstance(services.service("ping"), service.ToolService)


def test_service_defaults_do_nothing():
    context = object()
    plain = service.ToolService(context)
    assert plain.ctx is context and plain.is_active() is False
    plain.set_active(True)
    plain.on_settings_changed({"x"})
    plain.shutdown()
    assert plain.is_active() is False


# -- registro de eventos do app -----------------------------------------------
@pytest.mark.parametrize("name", ["featherbox_kit.events", "featherbox.tools.ping.service"])
def test_standard_logging_reaches_app_once_and_redacted(name):
    lines = []
    try:
        setup_logging(None, console=False)
        setup_logging(None, console=False)
        loguru_logger.add(lines.append, format="{level} {message}")
        logging.getLogger(name).info("chave %s", "sk-chave-falsa-de-teste")
        logging.getLogger(name).debug("detalhe que não interessa")
        try:
            raise RuntimeError("Bearer abcdefghijklmnop")
        except RuntimeError:
            logging.getLogger(name).exception("quebrou")
    finally:
        loguru_logger.remove()
    assert len(lines) == 2
    assert lines[0].strip() == "INFO chave sk-***"
    assert "RuntimeError: Bearer ***" in lines[1]


# -- independência ------------------------------------------------------------
@pytest.mark.parametrize("name", ["data", "events", "service"])
def test_module_loads_nothing_from_the_app(name):
    code = (
        f"import sys; sys.path.insert(0, {str(ROOT)!r}); import featherbox_kit.{name}; "
        "names = {m.split('.')[0] for m in sys.modules}; "
        "print(sorted(names & {'PySide6', 'loguru', 'featherbox', 'httpx'}))"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "[]"
