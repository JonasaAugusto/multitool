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
