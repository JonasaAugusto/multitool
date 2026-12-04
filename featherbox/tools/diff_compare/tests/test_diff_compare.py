import asyncio
import json

import pytest
from PIL import Image

from featherbox.tools.diff_compare import logic
from featherbox.ui import dialogs


def test_text_diff_rows_and_counts():
    result = logic.text_diff("a\nb\nc\n", "a\nB\nc\nd\n")
    assert (result.changed, result.added, result.removed) == (1, 1, 0)
    assert [r.kind for r in result.rows] == ["equal", "changed", "equal", "added"]
    assert not result.equal


def test_text_diff_options_and_line_endings():
    assert logic.text_diff("A   b", "a b", ignore_space=True, ignore_case=True).equal
    result = logic.text_diff("a\r\nb\r\n", "a\nb\n")
    assert result.equal and result.only_line_endings


def test_unified_without_final_newline():
    text = logic.unified("a\nb", "a\nc")
    assert "-b\n\\ No newline at end of file\n+c\n" in text


def test_context_rows_collapses_equal_lines():
    left = "\n".join(str(i) for i in range(40))
    rows = logic.context_rows(logic.text_diff(left, left.replace("20", "x")).rows, 2)
    assert rows[0] is None and rows[-1] is None and len(rows) == 7


def test_json_diff_types_paths_and_order():
    a = '{"n": 1, "l": [1, 2], "x y": true, "old": null, "f": 2}'
    b = '{"l": [2, 1], "n": "1", "x y": 1, "new": {}, "f": 2.0}'
    changes = {c.path: c.kind for c in logic.json_diff(a, b)}
    assert changes == {
        "$.n": "changed",
        "$.l[0]": "changed",
        "$.l[1]": "changed",
        '$["x y"]': "changed",
        "$.old": "removed",
        "$.new": "added",
    }
    assert "$.l[0]" not in {c.path for c in logic.json_diff(a, b, ignore_order=True)}
    assert logic.json_diff('[{"a":[1,2]},3]', '[3,{"a":[2,1]}]', ignore_order=True) == []
    assert json.loads(logic.json_report(logic.json_diff("[1]", "[]"))) == [
        {"caminho": "$[0]", "tipo": "removido", "antes": 1}
    ]


@pytest.mark.parametrize("bad", ["", "{x}", '{"a":1,"a":2}', "NaN", "[" * 100_000])
def test_json_errors(bad):
    with pytest.raises(logic.DiffError, match="JSON A"):
        logic.json_diff(bad, "{}")


def test_read_text(tmp_path):
    file = tmp_path / "a.txt"
    file.write_bytes("ação".encode("cp1252"))
    assert logic.read_text(file) == "ação"
    file.write_bytes(b"\x00\x01")
    with pytest.raises(logic.DiffError):
        logic.read_text(file)


def _image(path, size=(10, 8), color=(255, 0, 0, 255), dot=None):
    image = Image.new("RGBA", size, color)
    if dot:
        image.putpixel(*dot)
    image.save(path)
    return path


def test_image_diff(tmp_path):
    a = _image(tmp_path / "a.png")
    b = _image(tmp_path / "b.png", dot=((3, 4), (250, 0, 0, 255)))
    result = logic.image_diff(a, b)
    assert result.changed == 1 and result.box == (3, 4, 4, 5)
    assert result.diff_png.startswith(b"\x89PNG")
    assert logic.image_diff(a, b, tolerance=5).equal


def test_image_diff_sizes_and_hidden_color(tmp_path):
    a = _image(tmp_path / "a.png", (10, 10), (0, 0, 0, 0))
    b = _image(tmp_path / "b.png", (10, 12), (255, 255, 255, 0))
    result = logic.image_diff(a, b)
    assert result.changed == 20 and not result.equal


def test_image_diff_rejects_non_image(tmp_path):
    bad = tmp_path / "x.png"
    bad.write_text("nada")
    with pytest.raises(logic.DiffError, match="imagem A"):
        logic.image_diff(bad, bad)


@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    loop.run_until_complete(loop.shutdown_default_executor())
    loop.close()
    asyncio.set_event_loop(None)


def _page(qtbot, tool_context):
    ctx = tool_context("diff_compare")
    page = ctx.app.registry.page_class("diff_compare")(ctx)
    qtbot.addWidget(page)
    return ctx, page


def _wait(loop, page):
    loop.run_until_complete(asyncio.wait([page.task]))
    loop.run_until_complete(asyncio.sleep(0))


def test_page_text_and_json(qtbot, tool_context, tmp_path, monkeypatch, loop):
    ctx, page = _page(qtbot, tool_context)
    page.text_inputs.editors[0].setPlainText("um\ndois")
    page.text_inputs.editors[1].setPlainText("um\ntrês")
    page.compare_text()
    _wait(loop, page)
    assert page.text_table.rowCount() == 2 and "1 linha(s) alterada" in page.text_status.text()
    assert ctx.app.trash.count_pending() == 0  # comparar não gera arquivo
    page.export_text()
    target = tmp_path / "saida.diff"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    assert page.text_save.save() == target and "+três" in target.read_text("utf-8")

    page.apply_params({"modo": "json"})
    assert page.tabs.currentIndex() == 1
    page.json_inputs.editors[0].setPlainText('{"a": 1}')
    page.json_inputs.editors[1].setPlainText('{"a": 2}')
    page.compare_json()
    _wait(loop, page)
    assert page.json_table.item(0, 0).text() == "$.a"
    page.export_json()
    assert ctx.app.trash.count_pending() == 1

    page.json_inputs.editors[1].setPlainText("{")
    page.compare_json()
    _wait(loop, page)
    assert "JSON B inválido" in page.json_status.text()
    assert page.json_table.rowCount() == 0 and not page.json_save.isEnabled()
    assert page.json_button.isEnabled()


def test_page_images(qtbot, tool_context, tmp_path, loop):
    ctx, page = _page(qtbot, tool_context)
    page.compare_images()
    assert "duas imagens" in page.image_status.text()
    page.set_image(0, _image(tmp_path / "a.png"))
    page.set_image(1, _image(tmp_path / "b.png", color=(0, 0, 255, 255)))
    page.compare_images()
    _wait(loop, page)
    assert "100.00%" in page.image_status.text() and not page.previews[2].pixmap().isNull()
    page.export_image()
    assert ctx.app.trash.count_pending() == 1
