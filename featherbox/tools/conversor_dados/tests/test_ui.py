import asyncio
import time

import pytest
from PySide6.QtGui import QGuiApplication

from featherbox.ui import dialogs

from .. import logic


@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    loop.run_until_complete(loop.shutdown_default_executor())
    loop.close()
    asyncio.set_event_loop(None)


@pytest.fixture
def page(qtbot, tool_context, loop):
    ctx = tool_context("conversor_dados")
    page = ctx.app.registry.page_class("conversor_dados")(ctx)
    qtbot.addWidget(page)
    yield page
    page.shutdown()


@pytest.fixture
def save_as(monkeypatch):
    """Responde ao diálogo de salvar e guarda as mensagens de erro."""
    errors = []
    monkeypatch.setattr(dialogs, "error", lambda _parent, *texts: errors.append(texts))

    def answer(path):
        monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(path or ""))
        return errors

    return answer


def _pick(combo, value):
    combo.setCurrentIndex(combo.findData(value))


def _convert(loop, page, text=None, source=None, target=None):
    if text is not None:
        page.input.setPlainText(text)
    if source:
        _pick(page.source, source)
    if target:
        _pick(page.target, target)
    page.convert()
    _wait(loop, page)


def _wait(loop, page):
    loop.run_until_complete(asyncio.wait([page.task]))
    loop.run_until_complete(asyncio.sleep(0))


def test_simple_conversion_and_save(page, loop, save_as, tmp_path):
    files = page.ctx.files
    _convert(loop, page, '[{"nome": "Ação"}]', target="csv")  # formato detectado
    assert page.output.toPlainText().startswith("nome\nAção")
    assert page.summary.text() == "Nenhuma perda encontrada." and page.accept.isHidden()
    assert files.pending() == [] and page.save_button.isEnabled()

    save_as(None)  # desistiu no diálogo
    assert page.save_button.save() is None and files.pending() == []
    target = tmp_path / "saida.csv"
    save_as(target)
    assert page.save_button.save() == target and files.pending() == []
    assert target.read_bytes() == "nome\r\nAção\r\n".encode()


def test_loss_blocks_save_and_copy_until_accepted(page, loop, save_as, tmp_path):
    clipboard = QGuiApplication.clipboard()  # a plataforma "offscreen" não usa a do Windows
    clipboard.setText("antes")
    target = tmp_path / "saida.toml"
    save_as(target)
    _convert(loop, page, '[{"a": null, "b": 1}]', "json", "toml")
    assert page.losses.text().startswith("Perda: ") and "Aviso" not in page.losses.text()
    assert page.warnings.text().startswith("Aviso: ") and "Perda" not in page.warnings.text()
    assert not page.accept.isHidden() and not page.accept.isChecked()
    assert not page.save_button.isEnabled() and not page.copy_button.isEnabled()
    page.save_button.save()  # nem por chamada direta
    page.copy()
    assert not target.exists() and clipboard.text() == "antes"

    page.accept.setChecked(True)
    assert page.save_button.isEnabled() and page.copy_button.isEnabled()
    page.copy()
    assert clipboard.text() == page.result.text
    assert page.save_button.save() == target


def test_any_change_drops_the_result_and_the_consent(page, loop):
    changes = (
        lambda: page.input.appendPlainText(" "),
        lambda: _pick(page.nulls, "vazio"),
        lambda: page.types.toggle(),
        lambda: _pick(page.target, "xml"),
    )
    for change in changes:
        _convert(loop, page, '{"a": null}', "json", "toml")
        page.accept.setChecked(True)
        change()
        assert page.result is None and page.output.toPlainText() == ""
        assert not page.accept.isChecked() and page.changes.isHidden()
        assert not page.save_button.isEnabled() and not page.copy_button.isEnabled()
    _convert(loop, page, '{"a": null}', "json", "toml")
    page.accept.setChecked(True)
    _convert(loop, page)  # mesmo sem mudar nada, o aceite é de cada conversão
    assert page.result.has_loss and not page.save_button.isEnabled()


def test_error_selects_the_line(page, loop):
    _convert(loop, page, '{\n  "a": 1,\n  "b": }', "json", "yaml")
    assert "linha 3" in page.status.text() and page.status.property("level") == "error"
    assert page.input.textCursor().selectedText() == '  "b": }'
    assert page.result is None and page.convert_button.isEnabled()


def test_hostile_yaml_and_shape_that_is_not_a_table(page, loop):
    _convert(loop, page, "!!python/object/apply:os.system [dir]", "yaml", "json")
    assert page.status.property("level") == "error" and page.result is None
    _convert(loop, page, '{"loja": {"nome": "Sol"}}', "json", "csv")
    assert '[{"nome": "Ana"}, {"nome": "Bia"}]' in page.status.text()
    assert not page.csv_hint.isHidden()


def test_formula_in_csv_warns(page, loop):
    _convert(loop, page, '[{"a": "=1+1"}]', "json", "csv")
    assert "fórmula" in page.warnings.text() and page.save_button.isEnabled()


def test_file_is_read_in_bytes_and_never_overwritten(page, loop, save_as, tmp_path):
    path = tmp_path / "dados.csv"
    original = "a;b\r\n1;\u00a0x\r\n".encode("utf-16")
    path.write_bytes(original)
    page.load(path)
    assert page.source.currentData() == "csv" and page.input.toPlainText().startswith("a;b")
    _convert(loop, page, target="csv")
    errors = save_as(path)
    assert page.save_button.save() is None and "nunca é alterado" in errors[0][1]
    assert path.read_bytes() == original and page.ctx.files.pending() == []

    page.input.appendPlainText("2;y")  # editado: vale o texto, sem trocar o espaço especial
    _convert(loop, page, target="json")
    assert '"\u00a0x"' in page.result.text and '"y"' in page.result.text


def test_text_the_box_cannot_show_is_read_only(page, loop, tmp_path, monkeypatch):
    path = tmp_path / "a.xml"
    path.write_bytes('<?xml version="1.0" encoding="ISO-8859-1"?><a>é</a>'.encode("latin-1"))
    page.load(path)
    assert page.input.isReadOnly() and "só leitura" in page.input_note.text()
    _convert(loop, page, target="json")
    assert "é" in page.result.text

    monkeypatch.setattr("featherbox.tools.conversor_dados.ui.MAX_SHOWN", 20)
    path = tmp_path / "b.json"
    path.write_text('["' + "x" * 50 + '"]')
    page.load(path)
    assert page.input.isReadOnly() and "só o começo" in page.input_note.text()
    _convert(loop, page, target="yaml")
    assert "x" * 50 in page.result.text and len(page.output.toPlainText()) == 20
    assert "arquivo salvo é completo" in page.output_note.text()
    path.write_text("[1]")
    page.load(path)
    assert not page.input.isReadOnly()


def test_too_big_or_missing_file(page, tmp_path):
    path = tmp_path / "a.json"
    page.load(path)
    assert "Não foi possível abrir" in page.status.text()
    path.write_bytes(b" " * (logic.MAX_BYTES + 1))
    page.load(path)
    assert "5 MB" in page.status.text() and page.input.toPlainText() == ""


def test_heavy_conversion_keeps_the_screen_alive_and_stops(page, loop):
    heavy = "[" + ",".join(['"0123"'] * 199_000) + "]"
    page.input.setPlainText(heavy)
    _pick(page.source, "json")
    page.convert()
    assert page.cancel_button.isEnabled() and not page.convert_button.isEnabled()

    async def longest_pause():
        worst = 0.0
        for _ in range(50):
            start = time.monotonic()
            await asyncio.sleep(0.02)
            worst = max(worst, time.monotonic() - start)
        return worst

    assert loop.run_until_complete(longest_pause()) < 2
    assert not page.task.done()
    page.cancel()
    assert page.status.text() == "Conversão cancelada." and page.convert_button.isEnabled()
    start = time.monotonic()
    _wait(loop, page)
    assert time.monotonic() - start < 10
    assert page.result is None and page.status.text() == "Conversão cancelada."


def test_old_request_is_ignored(page, loop):
    page.input.setPlainText('{"velho": 1}')
    page.convert()
    old = page.task
    page.input.setPlainText('{"novo": 1}')
    page.convert()
    loop.run_until_complete(asyncio.wait([old, page.task]))
    loop.run_until_complete(asyncio.sleep(0))
    assert "novo" in page.output.toPlainText()


def test_params_only_fill_the_formats(page):
    page.apply_params({"de": "csv", "para": "xml", "outro": 1})
    assert (page.source.currentData(), page.target.currentData()) == ("csv", "xml")
    assert page.task is None
    page.apply_params({"de": "exe"})
    assert page.source.currentData() == "csv"


def test_only_options_that_apply_are_shown(page):
    page.apply_params({"de": "csv", "para": "toml"})
    assert [page.options.isRowVisible(w) for w in _options(page)] == [
        False,
        True,
        True,
        False,
        True,
    ]
    page.apply_params({"de": "json", "para": "csv"})
    assert [page.options.isRowVisible(w) for w in _options(page)] == [
        *(True, False, False, True, False)
    ]


def _options(page):
    return page.duplicates, page.types, page.read_delimiter, page.write_delimiter, page.nulls
