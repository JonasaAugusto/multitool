import pytest

from featherbox.tools.qr_code import logic
from featherbox.ui import dialogs


def test_png_and_svg():
    assert logic.generate("https://example.com").startswith(b"\x89PNG")
    assert b"<svg" in logic.generate("olá", fmt="svg")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"text": "   "},
        {"text": "x" * 8000},
        {"text": "x", "fmt": "gif"},
        {"text": "x", "dark": "preto"},
        {"text": "x", "dark": "#ffffff"},
    ],
)
def test_invalid_input(kwargs):
    with pytest.raises(logic.QrError):
        logic.generate(**kwargs)


@pytest.mark.parametrize("fmt", ["png", "svg"])
def test_page_generates_into_staging_and_saves(qtbot, tool_context, tmp_path, monkeypatch, fmt):
    ctx = tool_context("qr_code")
    page = ctx.app.registry.page_class("qr_code")(ctx)
    qtbot.addWidget(page)
    page.apply_params({"texto": "https://example.com", "formato": fmt})
    page.generate()
    assert ctx.app.trash.count_pending() == 1
    assert not page.preview.pixmap().isNull()

    target = tmp_path / "saida" / f"qr.{fmt}"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    assert page.save_button.save() == target
    assert target.is_file()
    assert ctx.app.trash.count_pending() == 0


def test_page_shows_error_without_creating_file(qtbot, tool_context):
    ctx = tool_context("qr_code")
    page = ctx.app.registry.page_class("qr_code")(ctx)
    qtbot.addWidget(page)
    page.generate()
    assert ctx.app.trash.count_pending() == 0
    assert "Digite" in page.status.text()
