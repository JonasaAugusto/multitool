"""Imagem que vem de fora só é aberta com a lista de formatos aceitos."""

import ast

from featherbox import export


def test_every_image_open_limits_the_formats():
    found, missing = 0, []
    for folder in (export.ROOT / "featherbox", export.ROOT / export.KIT):
        for file in folder.rglob("*.py"):
            if "tests" in file.parts:
                continue
            for node in ast.walk(ast.parse(file.read_text("utf-8"))):
                if not isinstance(node, ast.Call):
                    continue
                if ast.unparse(node.func).lower() not in ("image.open", "pil.open"):
                    continue
                found += 1
                if "formats" not in {keyword.arg for keyword in node.keywords}:
                    missing.append(f"{file.relative_to(export.ROOT).as_posix()}:{node.lineno}")
    assert found >= 10 and not missing, missing
