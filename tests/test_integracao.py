"""Coerência entre ferramentas, locks, avisos de licença e empacotamento."""

from __future__ import annotations

import importlib.util
import json
import re
import tomllib
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]


def _script(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


notices = _script("gerar_avisos")
extras = _script("sync_extras")


def _lock(name: str) -> dict[str, str]:
    found = re.findall(
        r"^([A-Za-z0-9_.-]+)==([^\s;\\]+)", (ROOT / name).read_text("utf-8"), re.MULTILINE
    )
    return {notices.normalize(package): version for package, version in found}


def test_extras_match_tool_requirements():
    expected = extras.tool_requirements(ROOT / "featherbox" / "tools")
    declared = {k: v for k, v in PROJECT["optional-dependencies"].items() if k != "dev"}
    assert declared == expected, "rode scripts/lock.ps1"


def test_sync_extras_help_changes_nothing(tmp_path, monkeypatch, capsys):
    text = f"{extras.START}\nantigo = []\n{extras.END}\n"
    (tmp_path / "pyproject.toml").write_text(text, "utf-8")
    monkeypatch.setattr(extras, "ROOT", tmp_path)
    for argument, code in (("--help", 0), ("--nao-existe", 2)):
        with pytest.raises(SystemExit) as stop:
            extras.main([argument])
        assert stop.value.code == code
        assert (tmp_path / "pyproject.toml").read_text("utf-8") == text
    assert "pyproject.toml" in capsys.readouterr().out
    extras.main([])
    assert "antigo" not in (tmp_path / "pyproject.toml").read_text("utf-8")


@pytest.mark.parametrize("lock", ["requirements.txt", "requirements-dev.txt"])
def test_locks_cover_every_declared_pin_with_hashes(lock):
    versions = _lock(lock)
    wanted = list(PROJECT["dependencies"])
    for name, packages in PROJECT["optional-dependencies"].items():
        if name != "dev" or lock == "requirements-dev.txt":
            wanted += packages
    for requirement in wanted:
        package, version = requirement.split("==")
        assert versions.get(notices.normalize(package)) == version, f"{lock}: {requirement}"
    blocks = re.split(r"\n(?=[A-Za-z0-9])", (ROOT / lock).read_text("utf-8"))
    unhashed = [b.split("==")[0] for b in blocks if "==" in b and "--hash=sha256:" not in b]
    assert not unhashed, unhashed
    forbidden = [p for p in versions if re.search("pymupdf|fluent-widgets|^nvidia", p)]
    assert not forbidden, forbidden


def test_runtime_lock_is_a_subset_of_development_lock():
    development = _lock("requirements-dev.txt")
    different = {k: v for k, v in _lock("requirements.txt").items() if development.get(k) != v}
    assert not different, different


def test_third_party_notices_are_current():
    assert notices.NOTICES.read_text("utf-8") == notices.render(), "rode scripts/gerar_avisos.py"


@pytest.mark.parametrize(
    "intruder", ["cudnn64_9.dll", "opencv_videoio_ffmpeg500_64.dll", "DarkGardenMK.pfb"]
)
def test_package_with_forbidden_file_is_refused(tmp_path, monkeypatch, intruder):
    package = tmp_path / "pacote"
    (package / "_internal").mkdir(parents=True)
    (package / "Featherbox.exe").write_bytes(b"x")
    (package / "_internal" / intruder).write_bytes(b"x")
    bundled = tmp_path / "distribuicoes.json"
    bundled.write_text(json.dumps(["loguru"]), "utf-8")
    monkeypatch.setattr(notices, "BUNDLED", bundled)
    with pytest.raises(SystemExit, match="não podem ser distribuídos"):
        notices.package(package)


def test_package_receives_licenses_and_rejects_unlisted(tmp_path, monkeypatch):
    package = tmp_path / "pacote"
    package.mkdir()
    (package / "Featherbox.exe").write_bytes(b"x")
    bundled = tmp_path / "distribuicoes.json"
    monkeypatch.setattr(notices, "BUNDLED", bundled)
    bundled.write_text(json.dumps(["PySide6_Essentials", "shapely", "tokenizers"]), "utf-8")
    assert notices.package(package) == 3
    texts = package / "licencas"
    assert (texts / "comuns" / "LGPL-3.0.txt").is_file()
    assert list(texts.glob("shapely-*/LICENSE_GEOS"))
    assert list(texts.glob("tokenizers-*/Apache-2.0.txt"))
    assert (package / "THIRD-PARTY-NOTICES.md").is_file()
    bundled.write_text(json.dumps(["pytest"]), "utf-8")
    with pytest.raises(SystemExit, match="sem constar nos avisos"):
        notices.package(package)


def test_ci_is_read_only_pinned_and_always_audits():
    text = (ROOT / ".github" / "workflows" / "ci.yml").read_text("utf-8")
    config = yaml.safe_load(text)
    assert config["permissions"] == {"contents": "read"}
    for job in config["jobs"].values():
        assert "permissions" not in job and job["timeout-minutes"] == 60
        for step in job["steps"]:
            if "uses" in step:  # commit inteiro: uma tag pode ser trocada
                assert re.fullmatch(r"[\w-]+/[\w-]+@[0-9a-f]{40}", step["uses"]), step["uses"]
        audits = {s["run"].split()[-1]: s for s in job["steps"] if "pip-audit" in s.get("run", "")}
        assert audits.keys() == {"requirements.txt", "requirements-dev.txt"}
        for step in audits.values():
            assert step["if"] == "${{ !cancelled() }}" and "--require-hashes" in step["run"]
            assert re.findall(r"--ignore-vuln (\S+)", step["run"]) == ["CVE-2026-137940"]
