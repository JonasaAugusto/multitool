"""Exportação de ferramentas: análise dos imports, formato e comando."""

from __future__ import annotations

import pytest

from featherbox import export


def problems(repo, files=None, kit=None):
    repo.write(repo.tool, files or {})
    repo.write(repo.kit, kit or {})
    return export.check(repo.tool, repo.kit)


def names(group, folder):
    return {f.relative_to(folder).as_posix() for f in group.files if f.is_relative_to(folder)}


# --- Imports -------------------------------------------------------------------------------------


def test_tool_in_the_format_passes_and_splits_logic_from_screen(fake_repo):
    result = export.closure(fake_repo.tool, fake_repo.kit)
    assert result.problems == []
    assert names(result.logic, fake_repo.tool) == {"__init__.py", "logic.py", "cli.py"}
    assert names(result.logic, fake_repo.kit) == set()
    assert result.logic.requirements == ()
    assert names(result.screen, fake_repo.kit) == {
        "__init__.py",
        "qt/__init__.py",
        "qt/widgets.py",
    }
    assert [r.text for r in result.screen.requirements] == ["PySide6-Essentials==6.12.0"]


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ("import PySide6.QtCore", "importa PySide6.QtCore; só a tela"),
        ("from PySide6 import QtCore", "importa PySide6; só a tela"),
        ("import featherbox.core.paths", "importa featherbox.core.paths, que não vai junto"),
        ("from featherbox_kit.qt import widgets", "importa featherbox_kit.qt; só a tela"),
        ("from featherbox_kit import qt", "importa featherbox_kit.qt; só a tela"),
        ("from . import ui", "a lógica não pode importar a tela"),
        ("from featherbox.tools.demo import cli", "use import relativo"),
        ("from featherbox.tools import demo", "use import relativo"),
        ("from demo import cli", "importa demo; use import relativo"),
        ("from .. import outra", "import relativo sai da pasta"),
        ("from .nada import x", "importa demo.nada, que não existe"),
        ("from .Cli import main", "importa demo.Cli, que não existe"),
        ("from featherbox_kit import nada", "importa featherbox_kit.nada, que não existe"),
        ("import importlib; importlib.import_module('PySide6')", "importa PySide6; só a tela"),
        ("from importlib import import_module as m; m('featherbox')", "importa featherbox, que"),
        ("import importlib as i; i.import_module('.ui', __package__)", "importar a tela"),
        ("__import__('PySide6')", "importa PySide6; só a tela"),
        ("__import__('featherbox_kit', fromlist=['qt'])", "importa featherbox_kit.qt; só a tela"),
        ("__import__(str(1))", "import dinâmico com nome calculado"),
        ("import importlib; importlib.import_module(name=str(1))", "import dinâmico"),
        ("import segno", "importa segno, que nenhum pacote de requirements.txt fornece"),
    ],
)
@pytest.mark.parametrize("inside_function", [False, True])
def test_forbidden_import_in_logic_points_to_file_and_line(
    fake_repo, line, message, inside_function
):
    source = f"def f():\n    {line}\n" if inside_function else f"\n{line}\n"
    found = problems(fake_repo, {"logic.py": source + "shout = str.upper\n"})
    assert len(found) == 1, found
    assert found[0].startswith("demo/logic.py:2: ")
    assert message in found[0]


def test_forbidden_import_through_another_tool_file(fake_repo):
    found = problems(
        fake_repo,
        {
            "logic.py": "from .helper import shout\n",
            "helper.py": "import PySide6\n\nshout = str.upper\n",
        },
    )
    assert found == [
        "demo/helper.py:1: importa PySide6; só a tela (ui.py) pode "
        "(alcançado por demo/logic.py -> demo/helper.py)"
    ]


@pytest.mark.parametrize("line", ["import PySide6", "import featherbox", "from .qt import widgets"])
def test_forbidden_import_through_the_kit(fake_repo, line):
    found = problems(
        fake_repo,
        {"logic.py": "from featherbox_kit import ai\nshout = str.upper\n"},
        {"ai.py": f"{line}\n"},
    )
    assert len(found) == 1
    assert found[0].startswith("featherbox_kit/ai.py:1: ")
    assert "demo/logic.py -> featherbox_kit/ai.py" in found[0]


def test_module_nobody_imports_counts_as_logic_but_screen_helper_does_not(fake_repo):
    assert (
        problems(
            fake_repo,
            {"ui.py": "from . import painel\n", "painel.py": "import PySide6\n"},
        )
        == []
    )
    found = problems(fake_repo, {"worker.py": "import PySide6\n"})
    assert found == ["demo/worker.py:1: importa PySide6; só a tela (ui.py) pode"]


def test_screen_cannot_import_the_app(fake_repo):
    found = problems(fake_repo, {"ui.py": "from featherbox.ui import api\n"})
    assert found == ["demo/ui.py:1: importa featherbox.ui, que não vai junto na exportação"]


def test_tests_follow_the_same_rules_except_the_app_one(fake_repo):
    found = problems(
        fake_repo,
        {
            "tests/test_logic.py": "import pytest\nimport featherbox\n",
            "tests/test_ui.py": "import featherbox.app\nfrom featherbox.tools.demo import ui\n",
        },
    )
    assert sorted(found) == [
        "demo/tests/test_logic.py:2: importa featherbox, que não vai junto na exportação",
        "demo/tests/test_ui.py:2: importa featherbox.tools.demo; "
        "use import relativo, como `from ..ui import ...`",
    ]


def test_kit_submodules_bring_the_parent_packages(fake_repo):
    repo = fake_repo
    repo.write(repo.kit, {"sub/__init__.py": "", "sub/motor.py": "", "sub/outro.py": ""})
    repo.write(
        repo.tool,
        {"logic.py": "from featherbox_kit import ai\nfrom featherbox_kit.sub import motor\n"},
    )
    result = export.closure(repo.tool, repo.kit)
    assert names(result.logic, repo.kit) == {
        "__init__.py",
        "ai.py",
        "sub/__init__.py",
        "sub/motor.py",
    }


def test_type_checking_imports_of_the_kit_are_followed(fake_repo):
    repo = fake_repo
    repo.write(
        repo.kit,
        {"ai.py": "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from . import net\n"},
    )
    repo.write(repo.tool, {"logic.py": "from featherbox_kit import ai\n"})
    result = export.closure(repo.tool, repo.kit)
    assert names(result.logic, repo.kit) == {"__init__.py", "ai.py", "net.py"}
    assert [r.text for r in result.logic.requirements] == ["httpx==0.28.1"]


def test_kit_used_only_by_tests_goes_to_the_tests_group(fake_repo):
    repo = fake_repo
    repo.write(repo.tool, {"tests/test_logic.py": "from featherbox_kit import net\n"})
    result = export.closure(repo.tool, repo.kit)
    assert result.problems == []
    assert result.logic.requirements == ()
    assert [r.text for r in result.tests.requirements] == ["httpx==0.28.1"]
    assert names(result.tests, repo.kit) == {"__init__.py", "ai.py", "net.py"}


# --- Requisitos ----------------------------------------------------------------------------------


def test_kit_dependency_missing_from_the_table(fake_repo):
    found = problems(
        fake_repo,
        {"logic.py": "from featherbox_kit import ai\n", "requirements.txt": "segno==1.6.6\n"},
        {"ai.py": "import segno\n"},
    )
    assert found == [
        "featherbox_kit/ai.py:1: importa segno, ausente de featherbox_kit/dependencias.toml"
    ]


def test_diverging_versions(fake_repo):
    found = problems(
        fake_repo,
        {"logic.py": "from featherbox_kit import net\n", "requirements.txt": "HTTPX==0.27.0\n"},
    )
    assert found == [
        "featherbox_kit/dependencias.toml: httpx==0.28.1 diverge de 0.27.0, "
        "em demo/requirements.txt"
    ]


@pytest.mark.parametrize("line", ["segno", "segno>=1", "segno==1.*", "-r outro.txt", "git+x"])
def test_requirements_must_be_pinned(fake_repo, line):
    found = problems(fake_repo, {"requirements.txt": f"# nota\n{line}\n"})
    assert found == [f"demo/requirements.txt:2: use versão fixa com ==, não {line!r}"]


def test_requirements_cannot_bring_pyside(fake_repo):
    found = problems(fake_repo, {"requirements.txt": "PySide6_Essentials==6.12.0\n"})
    assert found == ["demo/requirements.txt:1: o PySide6 é da tela e não entra nos requisitos"]


def test_import_name_different_from_the_package_name(fake_repo):
    files = {"logic.py": "from PIL import Image\n", "requirements.txt": "pillow==13.0.0  # HPND\n"}
    assert problems(fake_repo, files) == []


# --- Formato -------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", export.REQUIRED_FILES)
def test_required_files(fake_repo, name):
    (fake_repo.tool / name).unlink()
    assert f"demo/{name}: arquivo obrigatório ausente" in problems(fake_repo)


def test_screen_is_optional(fake_repo):
    (fake_repo.tool / "ui.py").unlink()
    (fake_repo.tool / "tests" / "test_ui.py").unlink()
    result = export.closure(fake_repo.tool, fake_repo.kit)
    assert result.problems == []
    assert result.screen == export.Group()


@pytest.mark.parametrize(
    "readme",
    [
        "# Demo\n",
        "## Usar em outro projeto\n\n```text\nx\n```\n",
        "## Usar em outro projeto\n\n## Outra\n\n```python\nx = 1\n```\n",
        "```\n## Usar em outro projeto\n```\n\n```python\nx = 1\n```\n",
        "## Usar em outro projeto\n\n```python\n```\n",
    ],
)
def test_readme_needs_an_example(fake_repo, readme):
    assert problems(fake_repo, {"README.md": readme}) == [
        'demo/README.md: falta um bloco python na seção "## Usar em outro projeto"'
    ]


def test_readme_example_is_analyzed_with_its_own_line(fake_repo):
    readme = "## Usar em outro projeto\n\n```python\n## nota\nimport featherbox\n```\n"
    assert problems(fake_repo, {"README.md": readme}) == [
        "demo/README.md:5: importa featherbox, que não vai junto na exportação"
    ]


def test_invalid_python_and_manifest(fake_repo):
    found = problems(fake_repo, {"logic.py": "x = 1\ndef\n", "tool.toml": 'id = "outro"\n'})
    assert "demo/logic.py:2: código Python inválido" in found
    assert any(p.startswith("demo/tool.toml: campos obrigatórios ausentes") for p in found)
