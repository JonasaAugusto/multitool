import builtins
import io
from pathlib import Path

import pytest

from .. import logic, scan


def _project(root):
    for path, text in {
        ".gitignore": "*.log\n/segredo/\n!importante.log\nsrc/gerado_*\n",
        ".env": "CHAVE=nao-ler",
        ".env.local": "x",
        "app.log": "x",
        "importante.log": "x",
        "src/main.py": "x",
        "src/gerado_1.py": "x",
        "src/util/.gitignore": "tmp*\n",
        "src/util/tmp1": "x",
        "src/util/a.py": "x",
        "outro/tmp1": "x",
        "segredo/x.py": "x",
        "node_modules/pkg/index.js": "x",
        ".git/config": "x",
    }.items():
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)
    return root


def _paths(result):
    labels = {n.id: n.label for n in result.graph.nodes}
    parent = {e.target: e.source for e in result.graph.edges}

    def path(key):
        return (path(parent[key]) if key in parent else "") + labels[key]

    return {path(key).split("/", 1)[1] for key in labels} - {""}


def test_scan_respects_ignored_and_never_reads_env(tmp_path, monkeypatch):
    root = _project(tmp_path / "proj")
    opened = []
    real_open = io.open

    def spy(file, *args, **kwargs):
        opened.append(Path(str(file)).name)
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(io, "open", spy)
    monkeypatch.setattr(builtins, "open", spy)
    result = scan.scan(root, max_depth=5)
    assert _paths(result) == {
        "outro/",
        "outro/tmp1",
        "src/",
        "src/util/",
        "src/util/.gitignore",
        "src/util/a.py",
        "src/main.py",
        ".gitignore",
        "importante.log",
    }
    assert opened and set(opened) == {".gitignore"}


def test_scan_options(tmp_path):
    root = _project(tmp_path / "proj")
    shallow = scan.scan(root, max_depth=1, include_files=False, extra="outro/")
    assert _paths(shallow) == {"src/"}
    everything = scan.scan(root, max_depth=1, use_gitignore=False)
    assert {"segredo/", "app.log"} <= _paths(everything)
    assert not {".env", ".env.local", "node_modules/", ".git/"} & _paths(everything)
    for index in range(30):
        (root / f"f{index:02}.txt").write_text("x")
    summary = scan.scan(root, files_per_folder=3)
    assert any(n.kind == "more" for n in summary.graph.nodes)
    cut = scan.scan(root, files_per_folder=100, max_nodes=10)
    assert cut.truncated and len(cut.graph.nodes) <= 11
    with pytest.raises(logic.DiagramError):
        scan.scan(root / "nao-existe")


@pytest.mark.parametrize(
    "pattern,path,expected",
    [
        ("**/cache", "a/b/cache", True),
        ("a/**/z", "a/z", True),
        ("a/**/z", "a/b/c/z", True),
        ("docs/*.md", "docs/x.md", True),
        ("docs/*.md", "x/docs/x.md", False),
        ("f?[0-9]", "d/fa1", True),
        ("logs/**", "logs/a/b", True),
    ],
)
def test_gitignore_patterns(pattern, path, expected):
    assert scan.is_ignored(scan.parse_rules([pattern]), path, False) is expected


def test_rule_with_many_wildcards_cannot_stall_the_scan():
    """Cada "*" seguido de outro para na primeira posição que serve, sem testar as demais."""
    (rule,) = scan.parse_rules(["/" + "*a" * 30 + "*b"])
    assert rule.regex.pattern == "(?>[^/]*?a)" * 30 + "[^/]*b"
    assert not rule.matches("a" * 200 + ".txt", False)
    assert rule.matches("xa" * 30 + "zzb", False)
    # O "**" não tem essa saída: acima do limite, a regra é deixada de lado.
    assert len(scan.parse_rules(["/a/**/b/**/c", "a/**/b"])) == 2
    assert scan.parse_rules(["/**a**a**b", "**a**b"]) == []


@pytest.mark.parametrize(
    "pattern,path,expected",
    [
        ("*a*b", "xaab", True),
        ("*a*b", "xbba", False),
        ("*.min.*", "site.min.js", True),
        ("*.min.*", "site.js", False),
        ("a*b*c", "abc", True),
        ("a*b*c", "a/b/c", False),
        ("docs/*a*/*b*", "docs/xay/zbw", True),
        ("docs/*a*/*b*", "docs/xay/zzz", False),
        ("*[ab]?*c", "zzaxc", True),
        ("*[ab]?*c", "zzac", False),
    ],
)
def test_several_wildcards_in_a_name(pattern, path, expected):
    assert scan.is_ignored(scan.parse_rules([pattern]), path, False) is expected


@pytest.mark.parametrize(
    "data",
    [
        "segredó/\n*.log\n".encode("utf-8-sig"),
        "segredó/\r\n*.log\r\n".encode("utf-16"),
        b"\xfe\xff" + "segredó/\n*.log\n".encode("utf-16-be"),
        "segredó/\n*.log\n".encode("cp1252"),
    ],
    ids=["utf-8 com BOM", "utf-16 le", "utf-16 be", "ansi"],
)
def test_gitignore_in_other_encodings(tmp_path, data):
    (tmp_path / "segredó").mkdir()
    for name in ("a.log", "a.py"):
        (tmp_path / name).touch()
    (tmp_path / ".gitignore").write_bytes(data)
    assert _paths(scan.scan(tmp_path)) == {".gitignore", "a.py"}


@pytest.mark.parametrize(
    "data", ["segredo/\n".encode("utf-16-le"), b"x" * (scan.MAX_GITIGNORE + 1)]
)
def test_unreadable_gitignore_is_never_taken_as_no_rules(tmp_path, data):
    (tmp_path / "sub" / "segredo").mkdir(parents=True)
    (tmp_path / "sub" / ".gitignore").write_bytes(data)
    result = scan.scan(tmp_path)
    assert _paths(result) == {"sub/"}
    assert "sub/ não pôde ser lido" in result.warnings[0]
    (tmp_path / ".gitignore").write_bytes(data)
    with pytest.raises(logic.DiagramError, match="Não foi possível ler um .gitignore"):
        scan.scan(tmp_path)
    assert "sub/" in _paths(scan.scan(tmp_path, use_gitignore=False))


def test_gitignore_without_permission_is_not_ignored(tmp_path, monkeypatch):
    (tmp_path / ".gitignore").write_text("segredo/")
    real = builtins.open

    def denied(file, *args, **kwargs):
        if str(file).endswith(".gitignore"):
            raise PermissionError
        return real(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", denied)
    with pytest.raises(logic.DiagramError, match="gitignore"):
        scan.scan(tmp_path)


@pytest.mark.parametrize("git", ["pasta", "arquivo"])
def test_rules_above_count_up_to_the_repository_root(tmp_path, git):
    repo = tmp_path / "repo"
    root = repo / "apps" / "loja"
    for path in ("clientes/ana.txt", "src/a.py", "src/a.log", "src/b.tmp", "docs/x.md", "nota.txt"):
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).touch()
    (tmp_path / ".gitignore").write_text("src/\n")  # acima do repositório: não vale
    (repo / ".gitignore").write_text("/apps/loja/clientes/\n*.log\n*.tmp\n/docs/\n")
    (repo / "apps" / ".gitignore").write_text("!b.tmp\nloja/nota.txt\n")
    assert "clientes/ana.txt" in _paths(scan.scan(root))  # sem repositório, só o da pasta
    if git == "pasta":
        (repo / ".git").mkdir()
    else:
        (repo / ".git").write_text("gitdir: outro")  # worktree ou submódulo
    seen = {"docs/", "docs/x.md", "src/", "src/a.py", "src/b.tmp"}
    assert _paths(scan.scan(root)) == seen
    # O que o usuário digita parte da pasta escolhida, e não da raiz do repositório.
    assert _paths(scan.scan(root, extra="/docs/")) == seen - {"docs/", "docs/x.md"}
    assert "clientes/ana.txt" in _paths(scan.scan(root, use_gitignore=False))
    (root / ".git").mkdir()  # repositório próprio: o de cima deixa de valer
    assert "clientes/ana.txt" in _paths(scan.scan(root))


def test_folder_excluded_by_the_repository_is_refused(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / "clientes" / "ana").mkdir(parents=True)
    (tmp_path / ".gitignore").write_text("clientes/\n")
    for folder in ("clientes", "clientes/ana"):
        with pytest.raises(logic.DiagramError, match="excluída pelo .gitignore"):
            scan.scan(tmp_path / folder)
    (tmp_path / ".gitignore").write_bytes("clientes/".encode("utf-16-le"))
    with pytest.raises(logic.DiagramError, match="Não foi possível ler"):
        scan.scan(tmp_path / "clientes")


def test_reading_stops_when_asked(tmp_path):
    for index in range(50):
        (tmp_path / f"{index}.txt").touch()
    asked = []

    def stop():
        asked.append(1)
        return len(asked) > 10

    with pytest.raises(scan.ReadCancelled, match="cancelada"):
        scan.scan(tmp_path, stop=stop)
    assert len(asked) == 11  # para no meio de uma pasta, sem ler o resto
