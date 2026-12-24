"""Chaves e assinatura das versões do Featherbox.

    python scripts/assinar.py gerar [--enviar-github]
    python scripts/assinar.py copia --saida E:\\featherbox-chaves.pem
    python scripts/assinar.py latest --instalador ... --versao 0.3.0 --notas notas.md \\
        --tamanho-instalado 512345678 --saida latest.json
    python scripts/assinar.py conferir --latest latest.json --instalador Featherbox-Setup.exe

A chave privada só entra pela variável FEATHERBOX_SIGNING_KEY ou pelo cofre local, cifrado para
este usuário do Windows. Nunca é argumento, nunca é mostrada.
"""

from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import json
import os
import subprocess
import sys
import warnings
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

from featherbox.core import update_manifest, update_source  # noqa: E402

VARIABLE = "FEATHERBOX_SIGNING_KEY"
REPOSITORY = "JonasaAugusto/multitool"
NAMES = ("principal", "reserva")
MIN_PASSWORD = 12


class SignError(Exception):
    """Mensagem segura para mostrar: nunca traz o conteúdo de uma chave."""


def vault() -> Path:
    return Path.home() / "Featherbox-chaves"


def public_text(key: Ed25519PrivateKey) -> str:
    return base64.b64encode(key.public_key().public_bytes_raw()).decode("ascii")


def _protector():
    from featherbox.core.crypto import DpapiProtector

    return DpapiProtector()


def _refuse_git(folder: Path) -> None:
    folder = folder.resolve()
    if any((place / ".git").exists() for place in (folder, *folder.parents)):
        raise SignError("Esta pasta está dentro de um repositório git. Escolha outra.")


def _refuse_onedrive(folder: Path) -> None:
    folder = folder.resolve()
    synced = {Path(v).resolve() for n, v in os.environ.items() if n.startswith("ONEDRIVE") and v}
    named = any(part.lower().startswith("onedrive") for part in folder.parts)
    if named or any(place in synced for place in (folder, *folder.parents)):
        raise SignError("Esta pasta é copiada pelo OneDrive. Escolha outra.")


# -- cofre ---------------------------------------------------------------------
def create_keys(folder: Path, protector=None) -> dict[str, str]:
    """Cria as duas chaves e devolve só as públicas."""
    _refuse_git(folder)
    _refuse_onedrive(folder)
    protector = protector or _protector()
    keys = {name: Ed25519PrivateKey.generate() for name in NAMES}
    sealed = {name: protector.protect(key.private_bytes_raw()) for name, key in keys.items()}
    try:
        # No Windows, 0o700 deixa a pasta legível só pelo dono, administradores e sistema.
        folder.mkdir(mode=0o700)
    except FileExistsError:
        raise SignError("A pasta das chaves já existe; nada foi criado nem trocado.") from None
    for name, content in sealed.items():
        with (folder / f"{name}.dpapi").open("xb") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
    public = {name: public_text(key) for name, key in keys.items()}
    if any(public_text(load_key(folder, name, protector)) != public[name] for name in NAMES):
        raise SignError("As chaves gravadas não conferem. Não as use.")
    return public


def load_key(folder: Path, name: str, protector=None) -> Ed25519PrivateKey:
    from featherbox.core.crypto import CryptoError

    try:
        content = (folder / f"{name}.dpapi").read_bytes()
        return Ed25519PrivateKey.from_private_bytes((protector or _protector()).unprotect(content))
    except (OSError, ValueError, CryptoError):
        raise SignError(f"Não foi possível abrir a chave {name} do cofre local.") from None


def signing_key(folder: Path, name: str | None = None) -> Ed25519PrivateKey:
    """A da variável de ambiente ou, sem ela ou com ``name``, a do cofre."""
    text = os.environ.get(VARIABLE, "").strip()
    if name or not text:
        return load_key(folder, name or NAMES[0])
    try:
        return Ed25519PrivateKey.from_private_bytes(base64.b64decode(text, validate=True))
    except ValueError:
        raise SignError(f"O valor de {VARIABLE} não é uma chave válida.") from None


def send_to_github(key: Ed25519PrivateKey) -> None:
    secret = base64.b64encode(key.private_bytes_raw())
    command = ["gh", "secret", "set", VARIABLE, "--env", "release", "--repo", REPOSITORY]
    try:
        # A saída do gh fica de fora: só o resultado interessa.
        code = subprocess.run(command, input=secret, capture_output=True, timeout=120).returncode
    except (OSError, subprocess.SubprocessError):
        code = -1
    if code:
        raise SignError("O gh não guardou a chave no GitHub. Rode de novo com --enviar-github.")


def export_copy(folder: Path, target: Path, password: str, protector=None) -> None:
    """As duas chaves num PEM cifrado com senha, para guardar fora do computador."""
    _refuse_git(target.parent)
    if len(password) < MIN_PASSWORD:
        raise SignError(f"Use uma senha de pelo menos {MIN_PASSWORD} letras.")
    secret = password.encode("utf-8")
    blocks = [
        load_key(folder, name, protector).private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.BestAvailableEncryption(secret),
        )
        for name in NAMES
    ]
    try:
        with target.open("xb") as file:
            file.write(b"".join(blocks))
    except FileExistsError:
        raise SignError("O arquivo da cópia já existe; nada foi trocado.") from None


# -- latest.json ---------------------------------------------------------------
def measure(installer: Path) -> tuple[int, str]:
    with installer.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
        return file.tell(), digest


def build_latest(
    key: Ed25519PrivateKey, installer: Path, version: str, notes: str, installed_size: int
) -> bytes:
    """Monta, assina e confere com as chaves que o app aceita."""
    if public_text(key) not in update_source.PUBLIC_KEYS:
        raise SignError("O app não aceita esta chave: a pública não está em PUBLIC_KEYS.")
    size, sha256 = measure(installer)
    data = {
        "format": 1,
        "version": version,
        "notes": notes.strip(),
        "pub_date": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "platforms": {
            update_manifest.PLATFORM: {
                "url": update_manifest.installer_url(version),
                "size": size,
                "sha256": sha256,
                "installed_size": installed_size,
            }
        },
    }
    signature = key.sign(update_manifest.signed_bytes(data))
    data["signature"] = base64.b64encode(signature).decode("ascii")
    raw = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    update_manifest.verify(raw, update_source.PUBLIC_KEYS)
    return raw


def check_files(latest: Path, installer: Path) -> update_manifest.Release:
    release = update_manifest.verify(latest.read_bytes(), update_source.PUBLIC_KEYS)
    if measure(installer) != (release.size, release.sha256):
        raise SignError("O instalador não é o que foi assinado.")
    return release


# -- comandos ------------------------------------------------------------------
def _generate(args: argparse.Namespace) -> None:
    folder = args.pasta
    if args.enviar_github and folder.exists():
        print("As chaves já existem; nenhuma foi criada.")
        public = {name: public_text(load_key(folder, name)) for name in NAMES}
    else:
        public = create_keys(folder)
    for name in NAMES:
        print(f"{name}: {public[name]}")
    if args.enviar_github:
        send_to_github(load_key(folder, NAMES[0]))
        print("Chave principal guardada no ambiente release do GitHub.")


def _copy(args: argparse.Namespace) -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)  # sem como esconder, não pede
        try:
            password = getpass.getpass("Senha da cópia: ")
            again = getpass.getpass("Repita a senha: ")
        except getpass.GetPassWarning:
            raise SignError("Rode num terminal, para a senha não aparecer na tela.") from None
    if password != again:
        raise SignError("As senhas não são iguais.")
    export_copy(args.pasta, args.saida, password)
    print("Cópia cifrada gravada. Guarde-a fora do computador, longe da senha.")


def _latest(args: argparse.Namespace) -> None:
    key = signing_key(args.pasta, args.chave)
    notes = args.notas.read_text("utf-8-sig")
    raw = build_latest(key, args.instalador, args.versao, notes, args.tamanho_instalado)
    args.saida.write_bytes(raw)
    check_files(args.saida, args.instalador)
    print(f"latest.json da versão {args.versao} assinado e conferido.")


def _check(args: argparse.Namespace) -> None:
    release = check_files(args.latest, args.instalador)
    print(f"Versão {release.version}: assinatura, tamanho e SHA-256 conferem.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Chaves e assinatura das versões do Featherbox.")
    commands = parser.add_subparsers(dest="comando", required=True)

    def command(name, action, help_text, *, keys=True):
        sub = commands.add_parser(name, help=help_text)
        sub.set_defaults(action=action)
        if keys:
            sub.add_argument("--pasta", type=Path, default=vault(), help="cofre local das chaves")
        return sub

    sub = command("gerar", _generate, "cria a chave principal e a reserva")
    sub.add_argument("--enviar-github", action="store_true", help="guarda a principal no GitHub")
    sub = command("copia", _copy, "grava as duas num arquivo cifrado com senha")
    sub.add_argument("--saida", type=Path, required=True)
    sub = command("latest", _latest, "monta e assina o latest.json")
    sub.add_argument("--instalador", type=Path, required=True)
    sub.add_argument("--versao", required=True)
    sub.add_argument("--notas", type=Path, required=True, help="arquivo de texto com as notas")
    sub.add_argument("--tamanho-instalado", type=int, required=True, help="em bytes")
    sub.add_argument("--saida", type=Path, default=Path("latest.json"))
    sub.add_argument("--chave", choices=NAMES, help="usa esta chave do cofre local")
    sub = command("conferir", _check, "confere um latest.json e o instalador", keys=False)
    sub.add_argument("--latest", type=Path, required=True)
    sub.add_argument("--instalador", type=Path, required=True)

    args = parser.parse_args(argv)
    try:
        args.action(args)
    except (SignError, update_manifest.UpdateError) as error:
        print(f"Erro: {error}", file=sys.stderr)
        return 1
    except Exception as error:  # o texto e o rastro poderiam trazer caminhos ou a chave
        print(f"Erro: {type(error).__name__}.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
