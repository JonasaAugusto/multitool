"""``JsonData`` com programas de verdade gravando ao mesmo tempo no mesmo arquivo."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from featherbox_kit import files
from featherbox_kit.data import JsonData
from featherbox_kit.files import FileError

ROOT = Path(__file__).resolve().parents[1]
START = """
import sys
from pathlib import Path
from featherbox_kit.data import JsonData
path, name = Path(sys.argv[1]), sys.argv[2]
data = JsonData(path, timeout=30)
def ready():
    print("pronto", flush=True)
    sys.stdin.readline()
"""


@pytest.fixture
def launch():
    """Abre programas que esperam uma linha na entrada para seguir; no fim, encerra todos."""
    running = []

    def start(code: str, *args: object) -> subprocess.Popen:
        process = subprocess.Popen(
            [sys.executable, "-X", "utf8", "-c", START + code, *map(str, args)],
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
        )
        running.append(process)
        assert process.stdout.readline() == "pronto\n", process.stderr.read()
        return process

    yield start
    for process in running:
        process.kill()
        process.communicate()


def _go(process: subprocess.Popen) -> None:
    process.stdin.write("\n")
    process.stdin.flush()


WRITER = """
ready()
for n in range(25):
    item_id = data.add("itens", {"de": name, "n": n})
    print(item_id, flush=True)  # confirmado
    if n % 5 == 4:
        data.remove("itens", item_id)
        print("-" + item_id, flush=True)
"""


@pytest.mark.parametrize("attempt", range(5))
def test_programs_writing_together_lose_nothing(tmp_path, launch, attempt):
    path = tmp_path / "dados.json"
    writers = [launch(WRITER, path, f"programa {n}") for n in range(4)]
    for writer in writers:
        _go(writer)
    confirmed, removed = set(), set()
    for writer in writers:
        out, err = writer.communicate(timeout=60)
        assert writer.returncode == 0, err
        for line in out.split():
            (removed if line.startswith("-") else confirmed).add(line.lstrip("-"))
    assert len(confirmed) == 100 and len(removed) == 20
    assert {item_id for item_id, _ in JsonData(path).items("itens")} == confirmed - removed
    assert os.listdir(tmp_path) == ["dados.json"]


COUNTER = """
ready()
for _ in range(25):
    with data.transaction():
        data.set("total", data.get("total", 0) + 1)
        data.add("recibos", name)
"""


@pytest.mark.parametrize("attempt", range(5))
def test_reading_and_writing_in_a_transaction_is_one_step(tmp_path, launch, attempt):
    path = tmp_path / "dados.json"
    programs = [launch(COUNTER, path, n) for n in range(4)]
    for program in programs:
        _go(program)
    for program in programs:
        _, err = program.communicate(timeout=60)
        assert program.returncode == 0, err
    data = JsonData(path)
    assert data.get("total") == 100 == len(data.items("recibos"))


HOLDER = """
with data.transaction():
    data.set("a", "não confirmado")
    ready()
"""


def test_waiting_has_a_limit_and_writes_nothing(tmp_path, launch):
    path = tmp_path / "dados.json"
    data = JsonData(path, timeout=0.3)
    data.set("a", 1)
    before = path.read_bytes()
    holder = launch(HOLDER, path, "")
    started = time.monotonic()
    for action in (lambda: data.set("a", 2), lambda: data.add("b", 1), lambda: data.delete("a")):
        with pytest.raises(FileError, match="Outro programa está usando .* Nada foi gravado"):
            action()
    assert 0.9 <= time.monotonic() - started < 5
    assert data.get("a") == 1 and path.read_bytes() == before  # ler não espera
    data.delete("não existe")  # nem isto, que não muda nada
    assert (tmp_path / ".dados.json.trava").stat().st_size == 0
    _go(holder)
    assert holder.wait(timeout=30) == 0
    assert data.get("a") == "não confirmado"
    data.set("a", 2)
    assert os.listdir(tmp_path) == ["dados.json"]


@pytest.mark.parametrize("attempt", range(5))
def test_dead_program_releases_the_lock(tmp_path, launch, attempt):
    path = tmp_path / "dados.json"
    data = JsonData(path, timeout=10)
    data.set("a", 1)
    holder = launch(HOLDER, path, "")
    with pytest.raises(FileError):
        JsonData(path, timeout=0).set("a", 2)
    holder.kill()
    holder.wait(timeout=30)
    assert (tmp_path / ".dados.json.trava").exists()  # sobrou, mas não tranca ninguém
    assert data.get("a") == 1
    data.set("b", 2)
    assert (data.get("a"), data.get("b")) == (1, 2)
    assert os.listdir(tmp_path) == ["dados.json"]


# -- a trava ------------------------------------------------------------------
def test_file_with_the_name_of_the_lock_is_kept(tmp_path):
    other = tmp_path / ".dados.json.trava"
    other.write_bytes(b"de outra pessoa")
    JsonData(tmp_path / "dados.json").set("a", 1)
    assert other.read_bytes() == b"de outra pessoa"


def test_folder_without_locks_is_refused(tmp_path, monkeypatch):
    def unsupported(_handle):
        raise OSError("sem suporte")

    data = JsonData(tmp_path / "dados.json")
    data.set("a", 1)
    monkeypatch.setattr(files, "_try_lock", unsupported)
    with pytest.raises(FileError, match="não permite travar"):
        data.set("a", 2)
    assert data.get("a") == 1


@pytest.mark.skipif(os.name != "nt", reason="em POSIX, trocar o arquivo só depende da pasta")
def test_read_only_file_is_read_but_not_replaced(tmp_path):
    path = tmp_path / "dados.json"
    data = JsonData(path)
    data.set("a", 1)
    path.chmod(0o400)
    try:
        started = time.monotonic()
        with pytest.raises(FileError, match="Não foi possível gravar"):
            data.set("a", 2)
        assert time.monotonic() - started < 0.9  # não insiste à toa
        assert data.get("a") == 1 and os.listdir(tmp_path) == ["dados.json"]
    finally:
        path.chmod(0o600)


def test_a_reader_does_not_break_the_writer(tmp_path):
    """No Windows, a troca falha enquanto alguém lê o arquivo: a gravação insiste."""
    path = tmp_path / "dados.json"
    data = JsonData(path)
    data.set("a", 1)
    reader = path.open("rb")
    closing = threading.Timer(0.2, reader.close)
    closing.start()
    data.set("a", 2)
    closing.join()
    assert data.get("a") == 2


def test_shortcut_uses_the_lock_of_the_real_file(tmp_path):
    path, link = tmp_path / "dados.json", tmp_path / "atalho.json"
    JsonData(path).set("a", 1)
    try:
        link.symlink_to(path)
    except OSError:
        pytest.skip("sem permissão para criar atalhos simbólicos")
    with JsonData(path).transaction(), pytest.raises(FileError, match="Outro programa"):
        JsonData(link, timeout=0).set("a", 2)
    JsonData(link).set("a", 3)
    assert link.is_symlink() and JsonData(path).get("a") == 3
