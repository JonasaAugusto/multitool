"""O que o packaging/featherbox.spec deixa entrar no executável."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

SPEC = Path(__file__).resolve().parents[1] / "packaging" / "featherbox.spec"


@pytest.fixture(scope="module")
def keep():
    """A função ``keep`` do .spec, que só o PyInstaller consegue executar inteiro."""
    wanted = {"NVIDIA", "UNUSED", "keep"}
    tree = ast.parse(SPEC.read_text("utf-8"))
    tree.body = [
        node
        for node in tree.body
        if getattr(node, "name", None) in wanted
        or (isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) in wanted)
    ]
    names = {"re": re}
    exec(compile(tree, str(SPEC), "exec"), names)
    return lambda name: names["keep"]((name, "origem", "DATA"))


@pytest.mark.parametrize(
    "name",
    [
        # Compilado no computador de quem gera: leva o caminho da pasta dele.
        r"qt_material\resources\__pycache__\generate.cpython-312.pyc",
        "ctranslate2/cudnn64_9.dll",
        "reportlab/fonts/VeraBd.ttf",
        "googleapiclient/discovery_cache/documents/gmail.v1.json",
    ],
)
def test_unwanted_files_stay_out(keep, name):
    assert not keep(name)


@pytest.mark.parametrize(
    "name",
    [
        r"qt_material\resources\source\checklist.svg",
        "googleapiclient/discovery_cache/documents/drive.v3.json",
        "PySide6/translations/qtbase_pt_BR.qm",
    ],
)
def test_needed_files_go_in(keep, name):
    assert keep(name)
