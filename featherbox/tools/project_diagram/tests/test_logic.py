import pytest

from .. import logic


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
