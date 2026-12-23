"""Tela do download dentro do app; o yt-dlp é o cliente falso dos testes de lógica."""

import pytest

from .. import logic
from .test_logic import URL, fake_client_fixture, local_video_fixture  # noqa: F401


@pytest.fixture
def page(qtbot, tool_context, tmp_path):
    from ..ui import YoutubePage

    widget = YoutubePage(tool_context("youtube"))
    widget.folder = tmp_path  # nunca a pasta Downloads real
    qtbot.addWidget(widget)
    return widget


@pytest.mark.parametrize("saved", [5, True, ["C:/"], {"a": 1}, "", "a\0b", "Z:/nao/existe"])
def test_opens_with_an_invalid_saved_folder(qtbot, tool_context, saved):
    from ..ui import YoutubePage, _downloads

    ctx = tool_context("youtube")
    ctx.data.set("pasta", saved)
    widget = YoutubePage(ctx)
    qtbot.addWidget(widget)
    assert widget.folder == _downloads()


def test_saved_folder_is_kept(qtbot, tool_context, tmp_path):
    from ..ui import YoutubePage

    ctx = tool_context("youtube")
    ctx.data.set("pasta", str(tmp_path))
    widget = YoutubePage(ctx)
    qtbot.addWidget(widget)
    assert widget.folder == tmp_path and str(tmp_path) in widget.folder_label.text()


def test_params_only_fill_the_form(page):
    assert not page.run_button.isEnabled()
    page.apply_params({"url": URL, "modo": "audio", "qualidade": "720", "outro": 1})
    assert page.url.text() == URL and page.audio.isChecked()
    assert page.quality.currentData() == "720" and page.quality.isHidden()
    assert page.run_button.isEnabled() and page.task is None


def test_invalid_link_does_not_start(page):
    page.url.setText("https://example.com")
    page.start()
    assert page.task is None and "Só aceito" in page.status.text()


def _download(page, monkeypatch):
    import asyncio

    def run_async(coroutine, on_done, on_error):
        on_done(asyncio.run(coroutine))

    monkeypatch.setattr(page.ctx, "run_async", run_async)
    page.url.setText(URL)
    page.audio.setChecked(True)
    page.start()


def test_page_saves_in_the_chosen_folder(page, fake_client, monkeypatch, tmp_path):
    from featherbox.ui import dialogs

    folder = tmp_path / "músicas"
    folder.mkdir()
    monkeypatch.setattr(dialogs, "ask_directory", lambda *args: str(folder))
    page.choose_folder()
    assert str(folder) in page.folder_label.text() and page.ctx.data.get("pasta") == str(folder)
    _download(page, monkeypatch)
    _download(page, monkeypatch)
    names = sorted(p.name for p in folder.iterdir())
    assert names == ["Título teste (2).mp3", "Título teste.mp3"]
    assert not page.ctx.files.pending()  # nada sobra na Lixeira
    assert not page.open_button.isHidden() and page.save_button.isHidden()
    assert page.run_button.isEnabled() and page.cancel_button.isHidden()


def test_page_keeps_the_file_when_the_folder_fails(page, fake_client, monkeypatch, tmp_path):
    blocked = tmp_path / "arquivo"
    blocked.write_text("não é pasta")
    page.folder = blocked
    _download(page, monkeypatch)
    assert len(page.ctx.files.pending()) == 1
    assert page.save_button.isEnabled() and not page.save_button.isHidden()
    assert "não consegui salvar" in page.status.text()


def test_page_shows_failure(page):
    page._failed(logic.DownloadError("Este vídeo é privado."))
    assert page.status.text() == "Este vídeo é privado." and not page.save_button.isEnabled()
    page._failed(logic.Cancelled("x"))
    assert page.status.text() == "Cancelado."


def test_page_downloads_outside_the_app(qtbot, tmp_path, local_video, monkeypatch):
    from featherbox_kit.qt.host import StandaloneContext

    from ..ui import YoutubePage

    context = StandaloneContext("youtube")
    context.data.set("pasta", str(tmp_path))
    widget = YoutubePage(context)
    qtbot.addWidget(widget)
    assert widget.folder == tmp_path
    _download(widget, monkeypatch)
    assert (tmp_path / "clipe.mp3").stat().st_size > 1000, widget.status.text()
    assert "Salvo em" in widget.status.text()
    widget.shutdown()
    context.close()


def test_unreadable_data_file_does_not_block_the_page(qtbot, tmp_path, monkeypatch):
    from featherbox_kit.data import JsonData
    from featherbox_kit.qt import dialogs
    from featherbox_kit.qt.host import StandaloneContext

    from ..ui import YoutubePage, _downloads

    file = tmp_path / "dados.json"
    file.write_text("isto não é json", "utf-8")
    context = StandaloneContext("youtube", data=JsonData(file))
    widget = YoutubePage(context)
    qtbot.addWidget(widget)
    assert widget.folder == _downloads()
    monkeypatch.setattr(dialogs, "ask_directory", lambda *args: str(tmp_path))
    widget.choose_folder()
    assert widget.folder == tmp_path and widget.status.text()
    assert file.read_text("utf-8") == "isto não é json"
    context.close()
