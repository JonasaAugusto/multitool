"""Cópia dos dados antes de trocar um Featherbox sem atualizador pelo instalado, e a volta.

    python scripts/copia_dados.py guardar --antigo PASTA_DO_EXECUTAVEL --copia PASTA_NOVA \\
        [--dados PASTA] [--atalho ATALHO.lnk]
    python scripts/copia_dados.py voltar --copia PASTA [--dados PASTA]

Nada é apagado nem mostrado: a saída traz só contagens, tamanhos e "iguais". O conteúdo dos dados e
do .env nunca é interpretado, só copiado e somado em SHA-256.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

SPARE = 1536 * 2**20
OLD_LINK = "Featherbox (versão antiga).lnk"
LIST = "hashes.json"
DATA = "dados"


class CopyError(Exception):
    pass


def default_data() -> Path:
    return Path(os.environ["LOCALAPPDATA"]) / "Featherbox"


def _powershell(script: str, **values: str) -> str:
    done = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        env={**os.environ, **values},
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if done.returncode:
        raise CopyError("O PowerShell não respondeu à conferência.")
    return done.stdout.strip()


def running(folders: list[Path] | None = None) -> int:
    """Quantos Featherbox.exe estão abertos; com ``folders``, só os que vêm delas."""
    script = (
        "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
        "$ErrorActionPreference='Stop';"
        "Get-CimInstance Win32_Process -Filter \"Name='Featherbox.exe'\" |"
        " ForEach-Object { '=' + $_.ExecutablePath }"
    )
    paths = [line[1:] for line in _powershell(script).splitlines() if line.startswith("=")]
    if folders is None:
        return len(paths)
    places = [folder.resolve() for folder in folders]
    # Sem caminho, o processo é de outro usuário ou está protegido: na dúvida, conta.
    return sum(not p or any(Path(p).resolve().is_relative_to(f) for f in places) for p in paths)


def link_target(link: Path) -> Path:
    script = (
        "[Console]::OutputEncoding=[Text.Encoding]::UTF8;$ErrorActionPreference='Stop';"
        "(New-Object -ComObject WScript.Shell).CreateShortcut($env:ATALHO_LIDO).TargetPath"
    )
    return Path(_powershell(script, ATALHO_LIDO=str(link)))


def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def files_of(folder: Path) -> tuple[list[Path], int]:
    """(arquivos, ligações deixadas de fora). Nunca entra em junção nem em link."""
    found, skipped = [], 0
    pending = [folder]
    while pending:
        for path in pending.pop().iterdir():
            if _is_link(path):
                skipped += 1
            elif path.is_dir():
                pending.append(path)
            else:
                found.append(path)
    return found, skipped


def hashes(folder: Path) -> dict[str, list]:
    result = {}
    for path in files_of(folder)[0]:
        with path.open("rb") as file:
            digest = hashlib.file_digest(file, "sha256").hexdigest()
        result[path.relative_to(folder).as_posix()] = [path.stat().st_size, digest]
    return result


def copy_tree(source: Path, target: Path) -> dict[str, list]:
    """Copia e compara os dois lados; devolve a lista de hashes."""
    target.mkdir(parents=True)
    for path in files_of(source)[0]:
        place = target / path.relative_to(source)
        place.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, place)
    before = hashes(source)
    if hashes(target) != before:
        raise CopyError("A cópia não ficou igual aos dados. Nada mais foi feito.")
    return before


def _refuse_place(folder: Path) -> None:
    folder = folder.resolve()
    if any((place / ".git").exists() for place in (folder, *folder.parents)):
        raise CopyError("A cópia não pode ficar dentro de um repositório git.")
    if any(part.lower().startswith("onedrive") for part in folder.parts):
        raise CopyError("A cópia não pode ficar no OneDrive.")


def _total(listing: dict[str, list]) -> str:
    return f"{len(listing)} arquivos, {sum(size for size, _ in listing.values())} bytes"


def keep(data: Path, old: Path, copy: Path, link: Path | None, *, only_these: bool = False) -> None:
    program = old / "Featherbox.exe"
    if not data.is_dir() or _is_link(data) or not program.is_file():
        raise CopyError("A pasta de dados ou a do Featherbox antigo não foi encontrada.")
    if copy.exists():
        raise CopyError("A pasta da cópia já existe. Escolha outra.")
    if copy.resolve().is_relative_to(data.resolve()):
        raise CopyError("A cópia não pode ficar dentro dos dados.")
    _refuse_place(copy)
    if running([old] if only_these else None):
        raise CopyError("O Featherbox está aberto. Saia por ele, no ícone perto do relógio.")
    if link and link_target(link).resolve() != program.resolve():
        raise CopyError("O atalho não abre o Featherbox antigo. Confira antes de continuar.")
    size = sum(path.stat().st_size for path in files_of(data)[0])
    if shutil.disk_usage(copy.parent).free < size + SPARE:
        raise CopyError("Falta espaço para a cópia e a instalação.")

    listing = copy_tree(data, copy / DATA)
    with program.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    content = {"antigo": digest, "dados": listing}
    (copy / LIST).write_text(json.dumps(content, ensure_ascii=False), "utf-8")
    print(f"Cópia igual aos dados: {_total(listing)}.")
    if skipped := files_of(data)[1]:
        print(f"Atenção: {skipped} ligação(ões) para outras pastas ficaram fora da cópia.")
    if link:
        shutil.copy2(link, copy / OLD_LINK)
        print("Atalho antigo guardado na pasta da cópia.")
    # O app instalado não olha a pasta do antigo: sem isto, a chave escrita ali deixaria de valer.
    if (old / ".env").is_file():
        if (data / ".env").exists():
            print("Atenção: há um .env nos dois lugares. O da pasta de dados foi mantido.")
        else:
            with (old / ".env").open("rb") as source, (data / ".env").open("xb") as target:
                shutil.copyfileobj(source, target)
            print("O .env do antigo foi levado para a pasta de dados.")
    print(f"SHA-256 do executável antigo: {digest}")


def restore(data: Path, copy: Path) -> None:
    """Os dados de agora ficam ao lado, com outro nome; a cópia continua inteira."""
    if running():
        raise CopyError("O Featherbox está aberto. Saia por ele, no ícone perto do relógio.")
    listing = json.loads((copy / LIST).read_text("utf-8"))["dados"]
    if hashes(copy / DATA) != listing:
        raise CopyError("A cópia mudou desde que foi feita. Nada foi trocado.")
    if data.exists():
        aside = data.with_name(f"{data.name}-antes-da-volta-{time.strftime('%Y%m%d-%H%M%S')}")
        data.rename(aside)
        print(f"Os dados de agora ficaram em {aside.name}, na mesma pasta.")
    copy_tree(copy / DATA, data)
    print(f"Dados de antes no lugar e iguais à cópia: {_total(listing)}.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="comando", required=True)
    for name in ("guardar", "voltar"):
        sub = commands.add_parser(name)
        sub.add_argument("--dados", type=Path, default=None, help="padrão: a do Featherbox")
        sub.add_argument("--copia", type=Path, required=True)
        if name == "guardar":
            sub.add_argument("--antigo", type=Path, required=True)
            sub.add_argument("--atalho", type=Path)
    args = parser.parse_args(argv)
    data = args.dados or default_data()
    try:
        if args.comando == "guardar":
            keep(data, args.antigo, args.copia, args.atalho)
        else:
            restore(data, args.copia)
    except CopyError as error:
        print(f"Erro: {error}", file=sys.stderr)
        return 1
    except Exception as error:  # a mensagem do sistema traria nomes de arquivos do usuário
        print(f"Erro: {type(error).__name__}.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
