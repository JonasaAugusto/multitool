"""Cópia dos dados e volta, com pastas inventadas."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import copia_dados as copia  # noqa: E402


@pytest.fixture
def place(tmp_path, monkeypatch):
    monkeypatch.setattr(copia, "running", lambda _folders=None: 0)
    data, old = tmp_path / "José" / "Featherbox", tmp_path / "antigo"
    (data / "staging" / "a b").mkdir(parents=True)
    (data / "featherbox.duckdb").write_bytes(b"segredo-de-teste")
    (data / "staging" / "a b" / "ação.bin").write_bytes(b"x" * 1000)
    old.mkdir()
    (old / "Featherbox.exe").write_bytes(b"MZ antigo")
    return data, old, tmp_path / "copia"


def run(command: str, place, *more: str) -> int:
    data, old, target = place
    args = [command, "--dados", str(data), "--copia", str(target), *more]
    return copia.main([*args, "--antigo", str(old)] if command == "guardar" else args)


def test_round_trip_keeps_both_sides(place, capsys):
    data, old, target = place
    (old / ".env").write_text("DEEPSEEK_API_KEY=inventada", "utf-8")
    before = copia.hashes(data)
    assert run("guardar", place) == 0
    assert copia.hashes(target / "dados") == before
    # O .env vai para os dados depois da cópia: ela é o estado de antes.
    assert (data / ".env").read_bytes() == (old / ".env").read_bytes()
    (data / "featherbox.duckdb").write_bytes(b"novo formato")
    assert run("voltar", place) == 0
    assert copia.hashes(data) == before and copia.hashes(target / "dados") == before
    [aside] = [p for p in data.parent.iterdir() if p != data]
    assert (aside / "featherbox.duckdb").read_bytes() == b"novo formato"
    output = "".join(capsys.readouterr())
    for private in ("ação", "featherbox.duckdb", "inventada", "segredo"):
        assert private not in output


def test_existing_env_is_not_replaced(place, capsys):
    data, old, _ = place
    (old / ".env").write_text("A=1", "utf-8")
    (data / ".env").write_text("A=2", "utf-8")
    assert run("guardar", place) == 0
    assert (data / ".env").read_text("utf-8") == "A=2"
    assert "nos dois lugares" in capsys.readouterr().out


def test_open_app_stops_both_ways(place, monkeypatch):
    assert run("guardar", place) == 0
    monkeypatch.setattr(copia, "running", lambda _folders=None: 1)
    before = copia.hashes(place[0])
    assert run("voltar", place) == 1
    assert run("guardar", (place[0], place[1], place[2].with_name("outra"))) == 1
    assert copia.hashes(place[0]) == before and not place[2].with_name("outra").exists()


def test_changed_or_existing_copy_is_refused(place):
    assert run("guardar", place) == 0
    assert run("guardar", place) == 1
    (place[2] / "dados" / "featherbox.duckdb").write_bytes(b"mexida")
    before = copia.hashes(place[0])
    assert run("voltar", place) == 1 and copia.hashes(place[0]) == before


@pytest.mark.parametrize("folder", ["OneDrive - Casa", "repositorio", "dados"])
def test_bad_places_for_the_copy(place, folder):
    data, old, target = place
    base = data if folder == "dados" else target.parent / folder
    base.mkdir(exist_ok=True)
    if folder == "repositorio":
        (base / ".git").mkdir()
    assert run("guardar", (data, old, base / "copia")) == 1
    assert not (base / "copia").exists()


def test_junction_is_left_out_and_reported(place, capsys):
    data, _, target = place
    outside = target.parent / "fora"
    outside.mkdir()
    (outside / "foto.jpg").touch()
    subprocess.run(["cmd", "/c", "mklink", "/J", str(data / "ligada"), str(outside)], check=True)
    assert run("guardar", place) == 0
    assert not (target / "dados" / "ligada").exists()
    assert "1 ligação" in capsys.readouterr().out


def test_shortcut_is_kept_only_if_it_opens_the_old_one(place, tmp_path):
    data, old, target = place
    link = tmp_path / "Atalho ção.lnk"
    script = "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LINK);"
    script += "$s.TargetPath=$env:ALVO;$s.Save()"

    def point(program: Path) -> None:
        copia._powershell(script, LINK=str(link), ALVO=str(program))

    other = tmp_path / "outro.exe"
    other.touch()
    point(other)
    assert run("guardar", place, "--atalho", str(link)) == 1 and not target.exists()
    point(old / "Featherbox.exe")
    assert run("guardar", place, "--atalho", str(link)) == 0
    assert copia.link_target(target / copia.OLD_LINK) == old / "Featherbox.exe"


def test_real_process_list_is_readable(tmp_path):
    assert copia.running([tmp_path]) >= 0


def test_list_has_no_content(place):
    assert run("guardar", place) == 0
    text = (place[2] / copia.LIST).read_text("utf-8")
    assert set(json.loads(text)) == {"antigo", "dados"} and "segredo" not in text
