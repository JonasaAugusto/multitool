"""Entrega de arquivo entre duas ferramentas inventadas, dentro do app."""

from __future__ import annotations

import pytest

from featherbox import export
from featherbox.core.manifest import ManifestError, load_manifest
from featherbox.core.registry import ToolRegistry


def write_manifest(folder, extra=""):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "tool.toml").write_text(
        f'id = "{folder.name}"\nname = "Nome de {folder.name}"\ndescription = "Teste."\n'
        f'category = "Dev"\nentry = "ui:Page"\n{extra}\n',
        "utf-8",
    )
    return folder


# --- Manifesto -----------------------------------------------------------------------------------


def test_manifest_says_what_the_tool_accepts(tmp_path):
    folder = write_manifest(tmp_path / "demo", 'accepts = ["audio"]')
    assert load_manifest(folder).accepts == ("audio",)
    write_manifest(folder)
    assert load_manifest(folder).accepts == ()


@pytest.mark.parametrize("value", ['"audio"', '["video"]', '["audio", 1]', "[[]]", "true", "{}"])
def test_invalid_accepts_is_refused(tmp_path, value):
    folder = write_manifest(tmp_path / "demo", f"accepts = {value}")
    with pytest.raises(ManifestError, match="accepts"):
        load_manifest(folder)


def test_current_manifests_remain_valid():
    registry = ToolRegistry()
    assert registry.manifests and not registry.errors


def test_tool_with_accepts_can_be_exported(fake_repo, tmp_path):
    manifest = fake_repo.tool / "tool.toml"
    manifest.write_text(manifest.read_text("utf-8") + 'accepts = ["audio"]\n', "utf-8")
    export.export_tool("demo", tmp_path / "saida", fake_repo.root)
    assert (tmp_path / "saida" / "demo" / "logic.py").is_file()
