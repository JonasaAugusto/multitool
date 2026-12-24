"""Código-fonte das bibliotecas LGPL que vão no executável: Qt, Qt for Python e GEOS.

    python scripts/fontes.py pacote dist/Featherbox     # toda DLL LGPL do pacote tem fonte aqui
    python scripts/fontes.py baixar --pasta fontes      # das origens oficiais, com SHA-256 fixo
    python scripts/fontes.py conferir --pasta fontes

Cada versão publicada leva estes arquivos na mesma página do instalador. É o que a LGPL-2.1
(seção 6d) pede para a GEOS e o jeito mais simples de atender à LGPL-3.0 (seção 4) e à GPL-3.0
(seção 6d) para o Qt: não depende de outro servidor continuar no ar. Só usa a biblioteca padrão.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "requirements.txt"
# De onde os pacotes tiram as bibliotecas. O shapely 2.2.0 compila a GEOS 3.14.1 oficial, sem
# mudanças (ci/install_geos.cmd do projeto). Ao atualizar um deles, confira e troque as fontes.
VERSIONS = {"pyside6-essentials": "6.12.0", "shiboken6": "6.12.0", "shapely": "2.2.0"}
_QT = "https://download.qt.io/official_releases/qt/6.12/6.12.0/submodules/"
_PYSIDE = "https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.0-src/"
MAX_SIZE = 200_000_000


class SourceError(Exception):
    pass


@dataclass(frozen=True)
class Source:
    base: str
    name: str
    sha256: str
    files: str  # o que sai dele, no pacote: expressão sobre o caminho em _internal


SOURCES = (
    Source(
        _QT,
        "qtbase-everywhere-src-6.12.0.tar.xz",
        "a951bd163c7b80fc6b8c88d7668fb56abf91c152373e13c10666763238131307",
        r"PySide6/(Qt6(Core|Gui|Network|OpenGL|OpenGLWidgets|Widgets)\.dll"
        r"|plugins/(generic|networkinformation|platforms|styles|tls)/q\w+\.dll"
        r"|plugins/imageformats/q(gif|ico|jpeg)\.dll)",
    ),
    Source(
        _QT,
        "qtsvg-everywhere-src-6.12.0.tar.xz",
        "e4ab39534ec97987b1b9b60ef7f4d3253d5912a69f8c713a01753174a4029331",
        r"PySide6/(Qt6Svg\.dll|plugins/iconengines/qsvgicon\.dll|plugins/imageformats/qsvg\.dll)",
    ),
    Source(
        _QT,
        "qtimageformats-everywhere-src-6.12.0.tar.xz",
        "0943132b5db8de6b6a7f1d162682173e8763c7ed94e80fd39113292845f67762",
        r"PySide6/plugins/imageformats/q(icns|tga|tiff|wbmp|webp)\.dll",
    ),
    Source(
        _QT,
        "qttools-everywhere-src-6.12.0.tar.xz",
        "8dab8f3611496486a470ad5f115ceea584f36bc22a2b8b6f6ebdbafbb8160693",
        r"PySide6/Qt6UiTools\.dll",
    ),
    Source(
        _QT,
        "qttranslations-everywhere-src-6.12.0.tar.xz",
        "85929c0c30d6f273f23bd879bb69803ea17b010ab73cab2f8abf95357f6f6bbb",
        r"PySide6/translations/\w+\.qm",
    ),
    Source(
        _PYSIDE,
        "pyside-setup-everywhere-src-6.12.0.tar.xz",
        "099c1a597cf33c1b000e11cf68a0b82d216fb802bf81726efc720394f10c7751",
        r"PySide6/(pyside6\.abi3\.dll|Qt\w+\.pyd)|shiboken6/(shiboken6\.abi3\.dll|Shiboken\.pyd)",
    ),
    Source(
        "https://download.osgeo.org/geos/",
        "geos-3.14.1.tar.bz2",
        "3c20919cda9a505db07b5216baa980bacdaa0702da715b43f176fb07eff7e716",
        r"Shapely\.libs/geos(_c)?-[0-9a-f]+\.dll",
    ),
)
_FOLDERS = ("PySide6", "shiboken6", "Shapely.libs")
_LIBRARY = re.compile(r"\.(dll|pyd|qm)$", re.IGNORECASE)
_MICROSOFT = re.compile(r"[\w.]+/(msvcp|vcruntime)[\w-]*\.dll", re.IGNORECASE)


def digest(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def check_versions(lock: str | None = None) -> None:
    lock = LOCK.read_text("utf-8") if lock is None else lock
    for name, version in VERSIONS.items():
        if f"\n{name}=={version} " not in f"\n{lock}":
            raise SourceError(f"{name} mudou de versão: atualize scripts/fontes.py.")


def check_package(package: Path) -> int:
    """Recusa biblioteca destas pastas que não tenha o código-fonte na lista."""
    internal = package / "_internal"
    count = 0
    for folder in _FOLDERS:
        found = [p for p in (internal / folder).rglob("*") if _LIBRARY.search(p.name)]
        if not found:
            raise SourceError(f"Falta a pasta {folder} no pacote.")
        for path in found:
            name = path.relative_to(internal).as_posix()
            if _MICROSOFT.fullmatch(name):
                continue
            if not any(re.fullmatch(source.files, name) for source in SOURCES):
                raise SourceError(f"{name} está no pacote sem código-fonte em scripts/fontes.py.")
            count += 1
    return count


def check_folder(folder: Path) -> None:
    for source in SOURCES:
        path = folder / source.name
        if not path.is_file() or digest(path) != source.sha256:
            raise SourceError(f"{source.name} falta ou não tem o SHA-256 esperado.")


class _OnlyHttps(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith("https://"):
            raise SourceError("A origem redirecionou para um endereço sem HTTPS.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "featherbox-build"})
    with urllib.request.build_opener(_OnlyHttps).open(request, timeout=60) as answer:
        content = answer.read(MAX_SIZE + 1)
    if len(content) > MAX_SIZE:
        raise SourceError("O arquivo é maior que o esperado.")
    return content


def download(folder: Path, fetch=_fetch, attempts: int = 5, wait: float = 10) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for source in SOURCES:
        target = folder / source.name
        if target.is_file() and digest(target) == source.sha256:
            continue
        for attempt in range(1, attempts + 1):  # o Qt manda cada pedido a um espelho diferente
            try:
                content = fetch(source.base + source.name)
                if hashlib.sha256(content).hexdigest() != source.sha256:
                    raise SourceError(f"{source.name} não tem o SHA-256 esperado.")
                break
            except (OSError, SourceError):
                if attempt == attempts:
                    raise
                time.sleep(wait)
        target.write_bytes(content)
        print(f"{source.name}: {len(content)} bytes, SHA-256 conferido.")
    check_folder(folder)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="comando", required=True)
    commands.add_parser("pacote").add_argument("pacote", type=Path)
    for name in ("baixar", "conferir"):
        commands.add_parser(name).add_argument("--pasta", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        check_versions()
        if args.comando == "pacote":
            print(
                f"{check_package(args.pacote)} bibliotecas LGPL, todas com código-fonte na lista."
            )
        elif args.comando == "baixar":
            download(args.pasta)
        else:
            check_folder(args.pasta)
            print("Código-fonte conferido.")
    except (SourceError, OSError) as error:
        print(f"Erro: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
