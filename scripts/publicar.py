"""Passos da publicação usados por .github/workflows/release.yml. Só a biblioteca padrão.

    antes       confere branch, versão, chaves públicas, notas, CI e releases já existentes
    requisitos  separa do lock o que o trabalho que assina precisa instalar
    textos      monta a página da release e o resumo do aviso, a partir de docs/NOTAS-<versão>.md
    publicar    rascunho, envio, conferência do que foi enviado e só então a publicação

Nenhum passo recebe a chave de assinatura: quem a usa é scripts/assinar.py. A versão só fica
visível quando tudo já está no GitHub e conferido; até lá, quem procura atualização continua vendo a
anterior.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import sys
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from featherbox.core import update_source  # noqa: E402

REPOSITORY = "JonasaAugusto/multitool"
API = "https://api.github.com"
INSTALLER = update_source.INSTALLER_NAME
SUMS = "SHA256SUMS.txt"
SIGNER_PACKAGES = ("cffi", "cryptography", "pycparser")
_TAG = re.compile(r"v((?:0|[1-9][0-9]{0,3})(?:\.(?:0|[1-9][0-9]{0,3})){2})")


class PublishError(Exception):
    pass


def version_of(tag: str) -> str:
    match = _TAG.fullmatch(tag)
    if not match:
        raise PublishError("A tag precisa ter o formato v1.2.3.")
    return match[1]


def _numbers(version: str) -> tuple[int, ...]:
    return tuple(map(int, version.split(".")))


def digest(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


# -- GitHub ----------------------------------------------------------------------
class GitHub:
    def __init__(self, token: str, api: str = API) -> None:
        self.token = token
        self.root = f"{api}/repos/{REPOSITORY}"

    def open(self, method: str, url: str, body: Any = None, headers: dict[str, str] | None = None):
        request = urllib.request.Request(url, data=body, method=method, headers=headers or {})
        request.add_header("User-Agent", "featherbox-release")
        request.add_header("X-GitHub-Api-Version", "2022-11-28")
        if self.token:
            # Fora dos redirecionamentos: o arquivo vem de outro servidor, que não deve recebê-lo.
            request.add_unredirected_header("Authorization", f"Bearer {self.token}")
        return urllib.request.urlopen(request, timeout=120)

    def json(self, method: str, path: str, data: dict[str, Any] | None = None) -> Any:
        body = None if data is None else json.dumps(data).encode("utf-8")
        headers = {"Accept": "application/vnd.github+json", "Content-Type": "application/json"}
        with self.open(method, self.root + path, body, headers) as answer:
            content = answer.read()
        return json.loads(content) if content else None

    def releases(self) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        for page in range(1, 11):
            part = self.json("GET", f"/releases?per_page=100&page={page}")
            found += part
            if len(part) < 100:
                return found
        raise PublishError("Há releases demais para conferir.")

    def has_tag(self, tag: str) -> bool:
        refs = self.json("GET", f"/git/matching-refs/tags/{tag}")
        return any(ref["ref"] == f"refs/tags/{tag}" for ref in refs)

    def upload(self, release: dict[str, Any], path: Path) -> None:
        url = release["upload_url"].split("{")[0] + "?name=" + urllib.parse.quote(path.name)
        headers = {
            "Content-Type": "application/octet-stream",
            "Content-Length": str(path.stat().st_size),
        }
        with path.open("rb") as file, self.open("POST", url, file, headers) as answer:
            answer.read()

    def download_digest(self, url: str) -> tuple[int, str]:
        headers = {"Accept": "application/octet-stream"}
        size, found = 0, hashlib.sha256()
        with self.open("GET", url, headers=headers) as answer:
            while block := answer.read(1 << 20):
                size += len(block)
                found.update(block)
        return size, found.hexdigest()


# -- antes de montar ---------------------------------------------------------------
def code_version(root: Path = ROOT) -> str:
    text = (root / "featherbox" / "__init__.py").read_text("utf-8")
    match = re.search(r'^__version__ = "([^"]+)"', text, re.MULTILINE)
    project = tomllib.loads((root / "pyproject.toml").read_text("utf-8"))["project"]["version"]
    if not match or match[1] != project:
        raise PublishError("featherbox/__init__.py e pyproject.toml dizem versões diferentes.")
    return project


def check_keys(keys: tuple[str, ...]) -> None:
    """A principal e a reserva: sem a segunda, perder a primeira deixaria todos sem atualização."""
    try:
        sizes = [len(base64.b64decode(key, validate=True)) for key in keys]
    except ValueError:
        sizes = []
    if len(set(keys)) != 2 or sizes != [32, 32]:
        raise PublishError("PUBLIC_KEYS precisa ter as duas chaves públicas, principal e reserva.")


def notes_file(version: str, root: Path = ROOT) -> Path:
    return root / "docs" / f"NOTAS-{version}.md"


def split_notes(text: str) -> tuple[str, str]:
    """(resumo, notas inteiras). O resumo é o que vem entre o título e a primeira seção."""
    lines = text.replace("\r\n", "\n").strip().split("\n")
    if not lines[0].startswith("# "):
        raise PublishError("As notas precisam começar pelo título.")
    body = lines[1:]
    end = next((i for i, line in enumerate(body) if line.startswith("## ")), len(body))
    summary = [line.strip() for line in body[:end] if line.strip()]
    if not 1 <= len(summary) <= 4 or len("\n".join(summary)) > 280:
        raise PublishError("Entre o título e a primeira seção, as notas precisam de 1 a 4 linhas.")
    if re.search(r"ainda não publicada", text, re.IGNORECASE):
        raise PublishError("As notas ainda dizem que a versão não foi publicada.")
    return "\n".join(summary) + "\n", "\n".join(body).strip() + "\n"


def check_new(github: GitHub, tag: str) -> None:
    """Vale antes de montar e de novo antes de publicar: há cerca de uma hora entre os dois."""
    version = version_of(tag)
    if github.has_tag(tag):
        raise PublishError(f"A tag {tag} já existe. Uma versão publicada nunca é refeita.")
    for release in github.releases():
        name = release["tag_name"]
        if name == tag:
            raise PublishError(
                f"Já existe uma release ou um rascunho {tag}. Confira e apague antes."
            )
        if release["draft"] or not _TAG.fullmatch(name):
            continue
        if _numbers(version_of(name)) >= _numbers(version):
            raise PublishError(f"A versão {name} já publicada é igual ou mais nova.")


def check_before(github: GitHub, tag: str, env: dict[str, str]) -> None:
    if env.get("GITHUB_REPOSITORY") != REPOSITORY or env.get("GITHUB_REF") != "refs/heads/main":
        raise PublishError("Só a branch main deste repositório pode ser publicada.")
    version = version_of(tag)
    if version != code_version():
        raise PublishError(f"A tag diz {version}, mas o código é {code_version()}.")
    check_keys(update_source.PUBLIC_KEYS)
    path = notes_file(version)
    if not path.is_file():
        raise PublishError(f"Falta docs/{path.name}.")
    split_notes(path.read_text("utf-8"))
    commit = env["GITHUB_SHA"]
    if github.json("GET", "/git/ref/heads/main")["object"]["sha"] != commit:
        raise PublishError("A main já tem um commit mais novo. Dispare de novo a partir dele.")
    runs = github.json(
        "GET", f"/actions/workflows/ci.yml/runs?branch=main&event=push&head_sha={commit}"
    )["workflow_runs"]
    if not runs or runs[0]["conclusion"] != "success":
        raise PublishError("A CI deste commit na main ainda não passou.")
    check_new(github, tag)


# -- textos e requisitos --------------------------------------------------------------
def signer_requirements(lock: str) -> str:
    """Os blocos do lock, com os hashes, dos três pacotes que a assinatura usa."""
    blocks = []
    for name in SIGNER_PACKAGES:
        match = re.search(rf"^{name}==(?:[^\n]*\\\n)*[^\n]*", lock, re.MULTILINE)
        if not match or "--hash=sha256:" not in match[0]:
            raise PublishError(f"{name} não está no lock com hash.")
        blocks.append(match[0])
    return "\n".join(blocks) + "\n"


def release_page(notes: str, tag: str, size: int) -> str:
    blob = f"https://github.com/{REPOSITORY}/blob/{tag}"
    # As notas ficam em docs/: na página da release, os links relativos não funcionariam.
    notes = notes.replace("](../", f"]({blob}/")
    notes = re.sub(r"\]\((?!https?://|#)", f"]({blob}/docs/", notes)
    return f"""{notes}
## Baixar

- **{INSTALLER}** ({size / 2**20:.0f} MB): Windows 10 e 11 de 64 bits, sem administrador. Quem
  já tem o Featherbox instalado recebe esta versão pelo próprio app.
- `{SUMS}`: SHA-256 de cada arquivo. `latest.json`: o que o app lê para se atualizar.

## Código-fonte das bibliotecas LGPL

Os arquivos `qt*`, `pyside-setup*` e `geos*` são o código-fonte, sem modificação, do Qt e do
Qt for Python (LGPL-3.0) e da GEOS (LGPL-2.1) que vão no programa. Ninguém precisa deles para usar o
Featherbox. As licenças estão em [THIRD-PARTY-NOTICES.md]({blob}/THIRD-PARTY-NOTICES.md).
"""


# -- publicação ----------------------------------------------------------------------
def write_sums(folder: Path) -> list[Path]:
    files = sorted(p for p in folder.iterdir() if p.name != SUMS)
    text = "".join(f"{digest(path)}  {path.name}\n" for path in files)
    (folder / SUMS).write_text(text, "ascii", newline="\n")
    return [*files, folder / SUMS]


def expected_names() -> set[str]:
    from scripts import fontes

    return {INSTALLER, "latest.json", *(source.name for source in fontes.SOURCES)}


def check_uploaded(github: GitHub, release: dict[str, Any], files: list[Path]) -> None:
    """Baixa de volta cada arquivo do rascunho e compara com o que foi enviado."""
    assets = {
        a["name"]: a for a in github.json("GET", f"/releases/{release['id']}/assets?per_page=100")
    }
    if set(assets) != {path.name for path in files}:
        raise PublishError("O rascunho não tem exatamente os arquivos esperados.")
    for path in files:
        if github.download_digest(assets[path.name]["url"]) != (path.stat().st_size, digest(path)):
            raise PublishError(f"{path.name} chegou diferente ao GitHub.")


def discard(github: GitHub, release: dict[str, Any]) -> None:
    """Apaga o rascunho criado agora; nunca algo já publicado."""
    try:
        if github.json("GET", f"/releases/{release['id']}")["draft"]:
            github.json("DELETE", f"/releases/{release['id']}")
            print("O rascunho foi apagado; nada foi publicado.")
    except (OSError, ValueError, KeyError) as error:
        print(f"Confira na página de releases se sobrou um rascunho ({type(error).__name__}).")


def check_public(folder: Path, attempts: int = 12, wait: float = 10) -> bool | None:
    """Os dois endereços que o app e o site usam. True: certos; False: outro conteúdo; None: sem
    resposta."""
    public = GitHub("")
    result = None
    for attempt in range(attempts):
        if attempt:
            time.sleep(wait)
        try:
            result = all(
                public.download_digest(url) == (path.stat().st_size, digest(path))
                for url, path in (
                    (update_source.LATEST_URL, folder / "latest.json"),
                    (f"{update_source.PAGE_URL}/download/{INSTALLER}", folder / INSTALLER),
                )
            )
        except OSError:
            result = None
        if result:
            break
    return result


def publish(github: GitHub, tag: str, commit: str, folder: Path, page: str, verify) -> None:
    """``verify`` confere assinatura, versão e instalador da pasta; levanta se algo não bate."""
    if {path.name for path in folder.iterdir()} - {SUMS} != expected_names():
        raise PublishError("A pasta não tem exatamente os arquivos esperados.")
    verify(folder, version_of(tag))
    files = write_sums(folder)
    check_new(github, tag)
    release = github.json(
        "POST",
        "/releases",
        {
            "tag_name": tag,
            "target_commitish": commit,
            "name": f"Featherbox {version_of(tag)}",
            "body": page,
            "draft": True,
        },
    )
    try:
        for path in files:
            github.upload(release, path)
        check_uploaded(github, release, files)
        # Um pedido só: a versão, com tudo já lá, passa a ser a mais recente.
        github.json("PATCH", f"/releases/{release['id']}", {"draft": False, "make_latest": "true"})
    except BaseException:
        # Se a resposta se perdeu depois de publicar, discard vê que não é mais rascunho.
        discard(github, release)
        raise
    result = check_public(folder)
    if result is False:
        github.json("PATCH", f"/releases/{release['id']}", {"draft": True})
        raise PublishError(
            "Os endereços públicos entregam outro conteúdo. A release voltou a ser rascunho e a "
            "anterior continua valendo."
        )
    if result is None:
        raise PublishError(
            "A versão foi publicada, mas os endereços públicos não responderam. Confira à mão."
        )
    print(f"{tag} publicada e conferida nos endereços públicos.")


def verify_signed(folder: Path, version: str) -> None:
    from scripts import assinar, fontes

    if assinar.check_files(folder / "latest.json", folder / INSTALLER).version != version:
        raise PublishError("O latest.json é de outra versão.")
    fontes.check_folder(folder)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="comando", required=True)
    commands.add_parser("antes")
    commands.add_parser("requisitos").add_argument("--saida", type=Path, required=True)
    sub = commands.add_parser("textos")
    sub.add_argument("--instalador", type=Path, required=True)
    sub.add_argument("--saida", type=Path, required=True, help="pasta de pagina.md e resumo.txt")
    sub = commands.add_parser("publicar")
    sub.add_argument("--pasta", type=Path, required=True)
    sub.add_argument("--pagina", type=Path, required=True)
    args = parser.parse_args(argv)
    env = dict(os.environ)
    try:
        if args.comando == "requisitos":
            lock = (ROOT / "requirements.txt").read_text("utf-8")
            args.saida.write_text(signer_requirements(lock), "utf-8", newline="\n")
            return 0
        tag = env.get("RELEASE_TAG", "")  # nunca pelo texto do comando
        version = version_of(tag)
        if args.comando == "antes":
            check_before(GitHub(env["GH_TOKEN"]), tag, env)
            print(f"{tag}: pode ser montada.")
        elif args.comando == "textos":
            summary, notes = split_notes(notes_file(version).read_text("utf-8"))
            args.saida.mkdir(parents=True, exist_ok=True)
            page = release_page(notes, tag, args.instalador.stat().st_size)
            (args.saida / "resumo.txt").write_text(summary, "utf-8", newline="\n")
            (args.saida / "pagina.md").write_text(page, "utf-8", newline="\n")
        else:
            page = args.pagina.read_text("utf-8")
            github = GitHub(env["GH_TOKEN"])
            publish(github, tag, env["GITHUB_SHA"], args.pasta, page, verify_signed)
    except PublishError as error:
        print(f"Erro: {error}", file=sys.stderr)
        return 1
    except urllib.error.HTTPError as error:
        print(f"Erro: o GitHub respondeu {error.code}.", file=sys.stderr)
        return 1
    except Exception as error:  # o rastro de um pedido poderia trazer o token
        print(f"Erro: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
