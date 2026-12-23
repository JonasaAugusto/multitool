"""Regenera os extras de ferramentas no pyproject.toml.

Fonte da verdade: featherbox/tools/<id>/requirements.txt. Assim, criar uma ferramenta não exige
editar arquivos centrais; a sincronização é feita na integração (scripts/lock.ps1).
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
START = (
    "# >>> extras gerados por scripts/sync_extras.py "
    "a partir de featherbox/tools/*/requirements.txt"
)
END = "# <<< extras"


def tool_requirements(tools_dir: Path) -> dict[str, list[str]]:
    result = {}
    for file in sorted(tools_dir.glob("*/requirements.txt")):
        lines = (line.split("#", 1)[0].strip() for line in file.read_text("utf-8").splitlines())
        packages = [line for line in lines if line and not line.startswith("-")]
        if packages:
            result[file.parent.name] = packages
    return result


def render(extras: dict[str, list[str]]) -> str:
    lines = [START]
    for name, packages in extras.items():
        quoted = ", ".join(f'"{p}"' for p in packages)
        lines.append(f"{name} = [{quoted}]")
    lines.append(END)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    argparse.ArgumentParser(
        description="Regenera os extras de ferramentas no pyproject.toml. Sem opções, grava."
    ).parse_args(argv)
    pyproject = ROOT / "pyproject.toml"
    text = pyproject.read_text("utf-8")
    pattern = re.compile(re.escape(START) + ".*?" + re.escape(END), re.DOTALL)
    if not pattern.search(text):
        raise SystemExit("Marcadores de extras não encontrados no pyproject.toml")
    block = render(tool_requirements(ROOT / "featherbox" / "tools"))
    pyproject.write_text(pattern.sub(lambda _: block, text), "utf-8", newline="\n")
    print(block)


if __name__ == "__main__":
    main()
