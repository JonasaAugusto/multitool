"""Repositório fictício com uma ferramenta convertida, para testar a exportação e o portão."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

from featherbox.core.log import setup_logging

TOOL = {
    "__init__.py": '"""Ferramenta fictícia."""\n',
    "tool.toml": (
        'id = "demo"\nname = "Demonstração"\ndescription = "Só para testes."\n'
        'category = "Dev"\nentry = "ui:DemoPage"\n'
    ),
    "logic.py": 'def shout(text: str) -> str:\n    return text.upper() + "!"\n',
    "cli.py": (
        "import argparse\n\nfrom .logic import shout\n\n\n"
        "def main(argv=None) -> int:\n"
        "    parser = argparse.ArgumentParser()\n"
        '    parser.add_argument("texto")\n'
        "    print(shout(parser.parse_args(argv).texto))\n"
        "    return 0\n\n\n"
        'if __name__ == "__main__":\n    raise SystemExit(main())\n'
    ),
    "ui.py": (
        "from featherbox_kit.qt.widgets import ToolPage\n\nfrom .logic import shout\n\n\n"
        "class DemoPage(ToolPage):\n    text = shout('tela')\n"
    ),
    "requirements.txt": "# sem dependências\n",
    "README.md": (
        "# Demonstração\n\n## Usar em outro projeto\n\nTexto da seção.\n\n"
        "```python\nfrom demo.logic import shout\n\nassert shout('oi') == 'OI!'\n```\n\n"
        "## Outra seção\n\nFora do exemplo.\n"
    ),
    "tests/__init__.py": "",
    "tests/test_logic.py": (
        "from ..logic import shout\n\n\ndef test_shout():\n    assert shout('a') == 'A!'\n"
    ),
    "tests/test_cli.py": (
        "from ..cli import main\n\n\ndef test_cli(capsys):\n"
        "    assert main(['a']) == 0\n    assert capsys.readouterr().out == 'A!\\n'\n"
    ),
    "tests/test_ui.py": (
        "from featherbox.core import paths\n\nfrom ..ui import DemoPage\n\n\n"
        "def test_ui():\n    assert paths and DemoPage\n"
    ),
}
KIT = {
    "__init__.py": '"""Kit fictício."""\n',
    "dependencias.toml": (
        '[importacoes]\nhttpx = "httpx==0.28.1"\nPySide6 = "PySide6-Essentials==6.12.0"\n'
    ),
    "ai.py": "class AIError(Exception):\n    pass\n",
    "net.py": "import httpx\n\nfrom .ai import AIError\n\nUSED = (httpx, AIError)\n",
    "unused.py": "",
    "qt/__init__.py": '"""Telas."""\n',
    "qt/host.py": "from featherbox_kit import ai\n\nERROR = ai.AIError\n",
    "qt/widgets.py": (
        "from PySide6.QtWidgets import QWidget\n\n\nclass ToolPage(QWidget):\n    pass\n"
    ),
}
ROOT_FILES = {
    "LICENSE": "MIT License\n\nCopyright (c) Fulano\n",
    "pyproject.toml": '[project.optional-dependencies]\ndev = ["pytest==9.2.0", "ruff==0.17.4"]\n',
}


def _write(folder: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, "utf-8", newline="\n")


@pytest.fixture
def fake_repo(tmp_path):
    """Use .tool, .kit e .root; .write(pasta, {nome: texto}) altera arquivos."""
    root = tmp_path / "repo"
    tool, kit = root / "featherbox" / "tools" / "demo", root / "featherbox_kit"
    _write(root, ROOT_FILES)
    _write(tool, TOOL)
    _write(kit, KIT)
    return SimpleNamespace(root=root, tool=tool, kit=kit, write=_write)


@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    loop.run_until_complete(asyncio.sleep(0))
    loop.run_until_complete(loop.shutdown_default_executor())
    asyncio.set_event_loop(None)
    loop.close()


@pytest.fixture
def log_file(tmp_path):
    """Tudo o que o programa e as bibliotecas registram, sem nível mínimo."""
    path = tmp_path / "detalhado.log"
    handler = logging.FileHandler(path, encoding="utf-8")
    root = logging.getLogger()
    level = root.level
    root.addHandler(handler)
    root.setLevel(0)
    yield path
    root.removeHandler(handler)
    root.setLevel(level)
    handler.close()
    setup_logging(None)
