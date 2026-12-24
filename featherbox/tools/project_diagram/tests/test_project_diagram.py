import asyncio
import builtins
import io
import json
import xml.etree.ElementTree as ElementTree
from pathlib import Path

import pytest

from featherbox.tools.project_diagram import logic, scan
from featherbox.ui import dialogs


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


def test_mermaid_escapes_labels():
    graph = logic.Graph(
        "LR",
        [logic.Node("n0", 'a"] --> x["<b>#`'), logic.Node("n1", "banco", "db")],
        [logic.Edge("n0", "n1", "x|y")],
    )
    text = logic.to_mermaid(graph)
    assert text.splitlines() == [
        "flowchart LR",
        '    n0["a#quot;] --#gt; x[#quot;#lt;b#gt;#35;\'"]',
        '    n1[("banco")]',
        '    n0 -->|"x#124;y"| n1',
    ]
    assert logic.to_markdown(graph).count("```") == 2


def test_parse_graph_is_defensive():
    graph = logic.parse_graph(
        {
            "direction": "XX",
            "nodes": [
                {"id": "a\n", "label": "A" * 500, "shape": "bomba"},
                {"id": "b"},
                {"id": "b", "label": "repetido"},
                "lixo",
            ],
            "edges": [{"from": "a", "to": "b"}, {"from": "a", "to": "fantasma"}, 3],
        }
    )
    assert graph.direction == "TD" and [n.id for n in graph.nodes] == ["n0", "n1"]
    assert len(graph.nodes[0].label) == logic.MAX_LABEL and graph.nodes[0].kind == "box"
    assert graph.edges == [logic.Edge("n0", "n1")]
    for bad in (None, [], {"nodes": "x"}, {"nodes": []}):
        with pytest.raises(logic.DiagramError):
            logic.parse_graph(bad)
    with pytest.raises(logic.DiagramError):
        logic.build_messages("  ")


@pytest.mark.parametrize("direction", logic.DIRECTIONS)
@pytest.mark.parametrize("cycle", [False, True])
def test_layout_never_overlaps(direction, cycle):
    nodes = [logic.Node(f"n{i}", "x") for i in range(9)]
    edges = [logic.Edge(f"n{(i - 1) // 3}", f"n{i}") for i in range(1, 9)]
    if cycle:
        edges += [logic.Edge("n8", "n0"), logic.Edge("n4", "n7")]
    sizes = {n.id: (200 if n.id == "n1" else 40, 20) for n in nodes}
    boxes = logic.layout(logic.Graph(direction, nodes, edges), sizes).boxes
    values = list(boxes.values())
    assert len(values) == 9 and min(min(b[0], b[1]) for b in values) >= 0
    for i, (x, y, w, h) in enumerate(values):
        for x2, y2, w2, h2 in values[i + 1 :]:
            assert x + w <= x2 or x2 + w2 <= x or y + h <= y2 or y2 + h2 <= y


@pytest.mark.parametrize("direction", logic.DIRECTIONS)
def test_long_edges_get_their_own_space(direction):
    nodes = [logic.Node(f"n{i}", "x") for i in range(4)]
    edges = [logic.Edge(f"n{i}", f"n{i + 1}") for i in range(3)] + [logic.Edge("n0", "n3", "salto")]
    sizes = {n.id: (80, 30) for n in nodes}
    result = logic.layout(logic.Graph(direction, nodes, edges), sizes)
    assert set(result.boxes) == set(sizes)
    route = result.routes["n0", "n3"]
    assert len(route) == 2
    for x, y, w, h in route:
        for x2, y2, w2, h2 in result.boxes.values():
            assert x + w <= x2 or x2 + w2 <= x or y + h <= y2 or y2 + h2 <= y


@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    loop.run_until_complete(loop.shutdown_default_executor())
    loop.close()
    asyncio.set_event_loop(None)


def _wait(loop, page):
    loop.run_until_complete(asyncio.wait([page.task]))
    loop.run_until_complete(asyncio.sleep(0))


def test_page_folder_and_exports(qtbot, tool_context, tmp_path, monkeypatch, loop):
    ctx = tool_context("project_diagram")
    page = ctx.app.registry.page_class("project_diagram")(ctx)
    qtbot.addWidget(page)
    page.generate_from_folder()
    assert "Escolha uma pasta" in page.status.text()
    page.set_folder(_project(tmp_path / "proj"))
    page.generate_from_folder()
    _wait(loop, page)
    assert page.code.toPlainText().startswith("flowchart LR")
    assert ".env" not in page.code.toPlainText() and page.view.scene().items()
    for index in range(page.format.count()):
        page.format.setCurrentIndex(index)
        page.export()
        fmt = page.format.currentData()
        target = tmp_path / "saida" / f"d.{fmt}"
        monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, t=target, **k: str(t))
        assert page.save.save() == target
        data = target.read_bytes()
        if fmt == "png":
            assert data.startswith(b"\x89PNG")
        elif fmt == "svg":
            assert ElementTree.fromstring(data).tag.endswith("svg")
        else:
            assert b"flowchart" in data


def test_page_ai(qtbot, make_services, fake_deepseek, loop):
    services = make_services(deepseek_base_url=fake_deepseek.url, deepseek_api_key="chave-de-teste")
    ctx = services.tool_context("project_diagram")
    page = services.registry.page_class("project_diagram")(ctx)
    qtbot.addWidget(page)
    page.apply_params({"descricao": "uma API que grava num banco"})
    assert fake_deepseek.requests == []  # preencher não envia nada
    fake_deepseek.reply = json.dumps(
        {
            "direction": "LR",
            "nodes": [{"id": "a", "label": "API"}, {"id": "b", "label": "Banco", "shape": "db"}],
            "edges": [{"from": "a", "to": "b", "label": "SQL"}],
        }
    )
    page.generate_from_text()
    _wait(loop, page)
    assert 'n0 -->|"SQL"| n1' in page.code.toPlainText()
    request = fake_deepseek.requests[0]
    assert request["model"] == "deepseek-flash"
    assert "uma API que grava num banco" in request["messages"][1]["content"]

    fake_deepseek.reply = "não é json"
    page.generate_from_text()
    _wait(loop, page)
    assert "JSON" in page.status.text() and page.ai_button.isEnabled()


def test_page_ai_without_key(qtbot, tool_context, loop):
    ctx = tool_context("project_diagram")
    page = ctx.app.registry.page_class("project_diagram")(ctx)
    qtbot.addWidget(page)
    page.description.setPlainText("algo")
    page.generate_from_text()
    _wait(loop, page)
    assert "chave" in page.status.text()
