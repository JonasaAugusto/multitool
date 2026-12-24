"""Imagem que vem de fora só é aberta com a lista de formatos aceitos."""

import ast

from featherbox import export

ROOT = export.ROOT
CODE = ("featherbox", export.KIT)


def _calls(code: str):
    """(linha, declara os formatos?) de cada abertura de imagem pelo Pillow."""
    tree = ast.parse(code)
    # Também vale para "from PIL import Image as X", "import PIL.Image as X" e "open as X".
    openers = {"image.open", "pil.open", "pil.image.open"}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module in ("PIL", "PIL.Image"):
            for name in node.names:
                if node.module == "PIL" and name.name == "Image":
                    openers.add(f"{name.asname or name.name}.open".lower())
                elif node.module == "PIL.Image" and name.name == "open":
                    openers.add((name.asname or name.name).lower())
        elif isinstance(node, ast.Import):
            for name in node.names:
                if name.name == "PIL.Image" and name.asname:
                    openers.add(f"{name.asname}.open".lower())
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and ast.unparse(node.func).lower() in openers:
            formats = [k.value for k in node.keywords if k.arg == "formats"]
            # "formats=None" é o mesmo que não limitar.
            limited = bool(formats) and ast.unparse(formats[0]) != "None"
            yield node.lineno, limited


def test_every_image_open_limits_the_formats():
    found, missing = 0, []
    for folder in CODE:
        for file in (ROOT / folder).rglob("*.py"):
            if "tests" in file.relative_to(ROOT).parts:
                continue
            for line, limited in _calls(file.read_text("utf-8")):
                found += 1
                if not limited:
                    missing.append(f"{file.relative_to(ROOT).as_posix()}:{line}")
    assert found >= 13 and not missing, missing


def test_the_guard_sees_the_usual_ways_to_open():
    for code in (
        "Image.open(p)",
        "pil.open(p)",
        "PIL.Image.open(p)",
        "Image.open(p, formats=None)",
        "from PIL import Image as Foto\nFoto.open(p)",
        "import PIL.Image as foto\nfoto.open(p)",
        "from PIL.Image import open as abrir\nabrir(p)",
    ):
        assert [limited for _, limited in _calls(code)] == [False], code
    assert [limited for _, limited in _calls("Image.open(p, formats=FORMATS)")] == [True]
    assert not list(_calls("path.open()\nopen(p)"))


def test_imagemath_is_never_used():
    """A auditoria do CI ignora a CVE-2026-137940 (ImageMath) porque nada aqui usa esse módulo."""
    used = [
        file.relative_to(ROOT).as_posix()
        for folder in (*CODE, "scripts", "packaging")
        for file in (ROOT / folder).rglob("*")
        if file.suffix in (".py", ".spec") and "ImageMath" in file.read_text("utf-8")
    ]
    assert not used, f"Remova o uso ou a exceção no .github/workflows/ci.yml: {used}"
