"""Exportação de ferramentas: análise dos imports, formato e comando."""

from __future__ import annotations

import subprocess
import sys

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
        "ai.py",
        "qt/__init__.py",
        "qt/host.py",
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


def test_screen_needs_the_host_of_the_kit(fake_repo):
    (fake_repo.kit / "qt" / "host.py").unlink()
    assert problems(fake_repo) == [
        "featherbox_kit/qt/host.py: falta no kit; sem ele a tela não abre fora do app"
    ]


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


# --- Comando -------------------------------------------------------------------------------------


def tree(folder):
    return {p.relative_to(folder).as_posix() for p in folder.rglob("*")}


def files_in(folder):
    return {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}


EXPORTED = {
    "demo/__init__.py",
    "demo/tool.toml",
    "demo/logic.py",
    "demo/cli.py",
    "demo/ui.py",
    "demo/requirements.txt",
    "demo/README.md",
    "demo/tests/__init__.py",
    "demo/tests/test_logic.py",
    "demo/tests/test_cli.py",
    "featherbox_kit/__init__.py",
    "featherbox_kit/ai.py",
    "featherbox_kit/qt/__init__.py",
    "featherbox_kit/qt/host.py",
    "featherbox_kit/qt/widgets.py",
    "requirements.txt",
    "requirements-tela.txt",
    "requirements-testes.txt",
    "LICENCAS/Featherbox.txt",
    "LICENCAS/dependencias.md",
    "README.md",
}


def useful_lines(path):
    return [x for x in path.read_text("utf-8").splitlines() if x and not x.startswith("#")]


@pytest.mark.parametrize("destination_exists", [False, True])
def test_export_creates_exactly_the_described_tree(fake_repo, tmp_path, capsys, destination_exists):
    out = tmp_path / "novo" / "projeto"
    if destination_exists:
        out.mkdir(parents=True)
    assert export.run(["demo", str(out)], fake_repo.root) == 0
    assert files_in(out) == EXPORTED
    printed = capsys.readouterr().out
    assert all(f"  {name}\n" in printed for name in EXPORTED)
    assert [p.name for p in out.parent.iterdir()] == ["projeto"]
    assert (out / "demo/logic.py").read_bytes() == (fake_repo.tool / "logic.py").read_bytes()
    assert useful_lines(out / "requirements.txt") == []
    assert useful_lines(out / "requirements-tela.txt") == [
        "-r requirements.txt",
        "PySide6-Essentials==6.12.0",
    ]
    assert useful_lines(out / "requirements-testes.txt") == ["-r requirements.txt", "pytest==9.2.0"]


def test_export_without_screen_and_with_licenses(fake_repo, tmp_path):
    repo, out = fake_repo, tmp_path / "saida"
    (repo.tool / "ui.py").unlink()
    repo.write(
        repo.tool,
        {
            "logic.py": "from featherbox_kit.motor import ai\nshout = ai\n",
            "requirements.txt": "segno==1.6.6\nnao-instalado==1.0\n",
            "LICENCAS.md": "código derivado",
        },
    )
    repo.write(
        repo.kit,
        {
            "LICENCAS.md": "kit",
            "motor/__init__.py": "",
            "motor/ai.py": "import httpx\nfrom .. import ai\n",
            "motor/LICENCAS.md": "pesos",
            "qt/LICENCAS.md": "não usado",
        },
    )
    export.export_tool("demo", out, repo.root)
    found = files_in(out)
    assert not (out / "requirements-tela.txt").exists()
    assert not (out / "featherbox_kit/qt").exists()
    assert {n for n in found if n.startswith("LICENCAS/")} == {
        "LICENCAS/Featherbox.txt",
        "LICENCAS/demo.md",
        "LICENCAS/kit-geral.md",
        "LICENCAS/kit-motor.md",
        "LICENCAS/dependencias.md",
    }
    assert {"featherbox_kit/LICENCAS.md", "featherbox_kit/motor/LICENCAS.md"} <= found
    text = (out / "LICENCAS/dependencias.md").read_text("utf-8")
    assert "| segno | 1.6.6 | BSD-3-Clause | lógica |" in text
    assert "| nao-instalado | 1.0 | não verificada | lógica |" in text
    assert "| certifi |" in text  # dependência transitiva do httpx
    assert "### httpx 0.28.1: " in text and "Encode OSS" in text
    readme = (out / "README.md").read_text("utf-8")
    assert "## Usar outra IA" in readme and "## Tela" not in readme


def test_exported_readme(fake_repo, tmp_path):
    out = tmp_path / "saida"
    export.export_tool("demo", out, fake_repo.root)
    readme = (out / "README.md").read_text("utf-8")
    for text in (
        "python -m demo.cli --help",
        "Copie `demo/` e `featherbox_kit/`",
        "assert shout('oi') == 'OI!'",
        'context = StandaloneContext("demo")\n    run_page(DemoPage, context)',
        "apague `demo/ui.py`, `featherbox_kit/qt/`",
    ):
        assert text in readme
    assert "Fora do exemplo" not in readme
    assert "## Usar outra IA" not in readme


def test_exported_screen_example_uses_the_models_folder_of_the_logic(fake_repo, tmp_path):
    with (fake_repo.tool / "logic.py").open("a", encoding="utf-8") as file:
        file.write("\n\ndef default_models_dir():\n    return None\n")
    out = tmp_path / "saida"
    export.export_tool("demo", out, fake_repo.root)
    readme = (out / "README.md").read_text("utf-8")
    assert "from demo.logic import default_models_dir\nfrom demo.ui import DemoPage" in readme
    assert 'StandaloneContext("demo", models_dir=default_models_dir())' in readme


def test_secrets_data_caches_and_links_stay_behind(fake_repo, tmp_path, capsys):
    repo, out = fake_repo, tmp_path / "saida"
    left = {
        ".env": "CHAVE=1",
        "credentials.json": "{}",
        "client_secret_1.txt": "x",
        "dados.json": "{}",
        "banco.duckdb": "x",
        "app.log": "x",
        "outputs/a.png": "x",
        ".cache/x.py": "x",
    }
    repo.write(repo.tool, {**left, "__pycache__/logic.pyc": "x", "tests/caso.json": "{}"})
    outside = tmp_path / "fora.txt"
    outside.write_text("segredo", "utf-8")
    try:
        (repo.tool / "atalho.txt").symlink_to(outside)
    except OSError:
        pass  # Windows sem permissão para criar links
    assert export.run(["demo", str(out)], repo.root) == 0
    assert files_in(out) == EXPORTED | {"demo/tests/caso.json"}
    printed = capsys.readouterr().out
    assert "Não copiados" in printed and "  .env\n" in printed and "  dados.json\n" in printed


@pytest.mark.parametrize("tool_id", ["nada", "dem", "../demo", "..", ".", "demo/", "DEMO", ""])
def test_unknown_id_is_refused(fake_repo, tmp_path, capsys, tool_id):
    before = tree(tmp_path)
    assert export.run([tool_id, str(tmp_path / "x" / "y")], fake_repo.root) == 2
    assert tree(tmp_path) == before
    assert "Não existe ferramenta" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("destination", "message"),
    [
        ("cheio", "não está vazia"),
        ("arquivo.txt", "é um arquivo"),
        ("repo/featherbox/novo", "dentro de featherbox/"),
        ("repo/featherbox/tools/../novo", "dentro de featherbox/"),
        ("repo/featherbox_kit/a/b", "dentro de featherbox_kit/"),
    ],
)
def test_bad_destination_is_refused(fake_repo, tmp_path, capsys, destination, message):
    (tmp_path / "cheio").mkdir()
    (tmp_path / "cheio" / "meu.txt").write_text("importante", "utf-8")
    (tmp_path / "arquivo.txt").write_text("importante", "utf-8")
    before = tree(tmp_path)
    assert export.run(["demo", str(tmp_path / destination)], fake_repo.root) == 2
    assert tree(tmp_path) == before
    assert (tmp_path / "cheio" / "meu.txt").read_text("utf-8") == "importante"
    assert (tmp_path / "arquivo.txt").read_text("utf-8") == "importante"
    assert message in capsys.readouterr().err


def test_tool_out_of_format_lists_every_problem(fake_repo, tmp_path, capsys):
    (fake_repo.tool / "cli.py").unlink()
    fake_repo.write(fake_repo.tool, {"logic.py": "import PySide6\n"})
    assert export.run(["demo", str(tmp_path / "x")], fake_repo.root) == 2
    error = capsys.readouterr().err
    assert "demo/cli.py: arquivo obrigatório ausente" in error
    assert "demo/logic.py:1: importa PySide6" in error
    assert not (tmp_path / "x").exists()


@pytest.mark.parametrize("destination_exists", [False, True])
@pytest.mark.parametrize("step", ["copyfile", "rename"])
def test_failure_midway_leaves_nothing(
    fake_repo, tmp_path, monkeypatch, capsys, step, destination_exists
):
    out = tmp_path / "novo" / "projeto"
    if destination_exists:
        out.mkdir(parents=True)
    before = tree(tmp_path)
    calls = []

    def fail(*args):
        calls.append(args)
        if step == "rename" or len(calls) == 4:
            raise OSError(28, "sem espaço")
        real(*args)

    owner = export.shutil if step == "copyfile" else export.os
    real = getattr(owner, step)
    monkeypatch.setattr(owner, step, fail)
    assert export.run(["demo", str(out)], fake_repo.root) == 1
    assert calls
    assert tree(tmp_path) == before
    assert "sem espaço" in capsys.readouterr().err


def test_file_created_during_the_copy_is_preserved(fake_repo, tmp_path, monkeypatch):
    out = tmp_path / "projeto"
    out.mkdir()
    real = export.shutil.copyfile

    def copy(source, target):
        (out / "meu.txt").write_text("importante", "utf-8")
        return real(source, target)

    monkeypatch.setattr(export.shutil, "copyfile", copy)
    assert export.run(["demo", str(out)], fake_repo.root) == 1
    assert files_in(out) == {"meu.txt"}
    assert not list(tmp_path.glob(".exportando-*"))


def test_executable_explains_why_it_cannot_export(fake_repo, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert export.run(["demo", str(tmp_path / "x")], fake_repo.root) == 2
    assert "executável não traz o código-fonte" in capsys.readouterr().err


def test_help_is_in_portuguese_and_does_not_load_the_app():
    code = (
        "import sys\nfrom featherbox.cli import main\n"
        "try:\n    main(['exportar', '--help'])\nexcept SystemExit as end:\n    code = end.code\n"
        "bad = {'PySide6', 'loguru', 'pydantic', 'featherbox.app'} & set(sys.modules)\n"
        "sys.exit(str(bad) if bad else code)\n"
    )
    done = subprocess.run([sys.executable, "-c", code], cwd=export.ROOT, capture_output=True)
    text = done.stdout.decode("utf-8")
    assert done.returncode == 0, done.stderr
    assert "Uso: featherbox exportar" in text and "Opções" in text
    assert "usage" not in text and "options" not in text


def test_missing_arguments(capsys):
    with pytest.raises(SystemExit) as end:
        export.run([])
    assert end.value.code == 2
    assert "Informe a ferramenta e a pasta de destino" in capsys.readouterr().err


@pytest.mark.parametrize("args", [[], ["--autoteste", "pasta"]])
def test_other_arguments_still_open_the_app(monkeypatch, args):
    from featherbox import app, cli

    received = []
    monkeypatch.setattr(app, "main", lambda argv: received.append(argv) or 7)
    assert cli.main(args) == 7
    assert received == [args]
