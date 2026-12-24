"""Tela do download dentro do app; o yt-dlp é o cliente falso dos testes de lógica."""

import asyncio

import pytest

from featherbox_kit.handoff import HandoffError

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


# --- Envio para quem transcreve ---


class Receiver:
    """No lugar da janela do app: guarda o que recebeu ou recusa."""

    def __init__(self) -> None:
        self.offers = []
        self.refusal = ""

    def __call__(self, tool_id, offer) -> None:
        if self.refusal:
            raise HandoffError(self.refusal)
        self.offers.append(offer)


@pytest.fixture
def receiver(page, monkeypatch):
    """Um destino disponível, sem depender de qual ferramenta do app recebe áudio."""
    target = Receiver()
    page.ctx.app.set_file_delivery(target)
    monkeypatch.setattr(page.ctx.app, "file_receiver", lambda kind, origin: "destino")

    def run_async(coroutine, on_done, on_error):
        try:
            result = asyncio.run(coroutine)
        except Exception as error:
            on_error(error)
        else:
            on_done(result)

    monkeypatch.setattr(page.ctx, "run_async", run_async)
    page.on_show()
    page.url.setText(URL)
    page.show()
    return target


def test_sound_is_delivered_once_and_not_saved(page, fake_client, receiver, tmp_path):
    before = sorted(tmp_path.iterdir())
    page.sound_button.click()
    (offer,) = receiver.offers
    assert offer.name == "Título teste.webm" and offer.path.is_file()
    assert fake_client.downloads == 1 and sorted(tmp_path.iterdir()) == before
    assert [item.path for item in page.ctx.files.pending()] == [offer.path]
    # Salvar moveria o arquivo que a outra tela vai ler.
    assert page.save_button.isHidden() and page.open_button.isHidden()
    assert page.ctx.unsaved_note in page.result_label.text()
    assert "Nada é enviado" in page.sound_note.text()


def test_nothing_appears_without_a_receiver(page, fake_client, monkeypatch):
    monkeypatch.setattr(page.ctx, "can_send", lambda kind: False)
    page.url.setText(URL)
    page.on_show()
    hidden = (page.sound_button, page.sound_note, page.send_button)
    assert all(widget.isHidden() for widget in hidden)
    page.transcribe()
    assert page.task is None and not fake_client.downloads
    _download(page, monkeypatch)
    assert all(widget.isHidden() for widget in hidden)
    monkeypatch.setattr(page.ctx, "can_send", lambda kind: True)
    page.on_show()  # o destino pode aparecer depois
    assert not page.sound_button.isHidden()


def test_refusal_keeps_the_file_to_try_again(page, fake_client, receiver):
    receiver.refusal = "Já há um trabalho em andamento."
    page.transcribe()
    assert page.status.text() == receiver.refusal and not receiver.offers
    assert page.send_button.text() == "Tentar de novo" and not page.send_button.isHidden()
    assert page.save_button.isEnabled() and not page.save_button.isHidden()
    receiver.refusal = ""
    page.send_button.click()
    assert len(receiver.offers) == 1 and fake_client.downloads == 1
    assert receiver.offers[0].path.is_file() and page.save_button.isHidden()


def test_refused_sound_can_be_saved_and_sent(page, fake_client, receiver, monkeypatch, tmp_path):
    from featherbox_kit.qt import dialogs

    receiver.refusal = "Ocupada."
    page.transcribe()
    target = tmp_path / "guardado.webm"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *args, **kwargs: str(target))
    page.save_button.click()
    receiver.refusal = ""
    page.send_button.click()
    assert receiver.offers[0].path == target
    page.transcribe()
    page.transcribe()
    assert target.is_file()  # o que o usuário salvou nunca é apagado


def test_previous_sound_is_removed_only_after_the_next_is_accepted(page, fake_client, receiver):
    page.transcribe()
    first = receiver.offers[0].path
    receiver.refusal = "Já há um trabalho em andamento."
    page.transcribe()
    assert first.is_file()  # o destino ainda pode estar lendo
    receiver.refusal = ""
    page.send()
    assert not first.exists() and receiver.offers[1].path.is_file()
    page.send()  # enviar o mesmo de novo não o apaga
    assert receiver.offers[2].path.is_file()


def test_cancelled_sound_is_not_delivered(page, fake_client, receiver):
    fake_client.during = page.cancel
    page.transcribe()
    assert not receiver.offers and not page.ctx.files.pending()
    assert page.status.text() == "Cancelado." and page.send_button.isHidden()


def test_cancelling_at_the_last_moment(page, fake_client, receiver, monkeypatch):
    done = page._sound_done
    monkeypatch.setattr(page, "_sound_done", lambda result: (page.cancel(), done(result)))
    page.transcribe()
    assert not receiver.offers and not page.ctx.files.pending()
    assert page.status.text() == "Cancelado."


def test_leaving_the_page_does_not_deliver(page, fake_client, receiver):
    fake_client.during = page.hide
    page.transcribe()
    assert not receiver.offers and "pronto" in page.status.text()
    page.show()
    page.send_button.click()
    assert len(receiver.offers) == 1 and fake_client.downloads == 1


def test_closed_page_does_not_deliver(page, fake_client, receiver):
    fake_client.during = page.shutdown
    page.transcribe()
    assert not receiver.offers and not page.ctx.files.pending()


def test_params_and_enter_never_send(page, fake_client, receiver):
    page.apply_params({"url": URL, "modo": "som"})
    assert not fake_client.downloads
    page.url.returnPressed.emit()
    assert fake_client.downloads == 1 and not receiver.offers


@pytest.mark.parametrize("audio", [True, False])
def test_saved_file_is_sent_without_another_download(page, fake_client, receiver, tmp_path, audio):
    page.audio.setChecked(audio)
    page.start()
    assert not receiver.offers and page.send_button.text() == "Transcrever este arquivo"
    page.send_button.click()
    saved = tmp_path / ("Título teste.mp3" if audio else "Título teste.mp4")
    assert [(offer.path, offer.name) for offer in receiver.offers] == [(saved, saved.name)]
    page.transcribe()  # o destino trocou de arquivo, mas o do usuário fica
    assert saved.is_file() and fake_client.downloads == 2


def test_saved_file_deleted_by_the_user(page, fake_client, receiver, tmp_path):
    page.audio.setChecked(True)
    page.start()
    (tmp_path / "Título teste.mp3").unlink()
    page.send_button.click()
    assert not receiver.offers and "não existe mais" in page.status.text()
    assert page.save_button.isHidden()


def test_file_that_could_not_be_saved_is_sent_after_saving(
    page, fake_client, receiver, monkeypatch, tmp_path
):
    from featherbox_kit.qt import dialogs

    blocked = tmp_path / "arquivo"
    blocked.write_text("não é pasta")
    page.folder = blocked
    page.audio.setChecked(True)
    page.start()
    assert page.send_button.isHidden()  # salvar tiraria o arquivo do lugar
    target = tmp_path / "outro.mp3"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *args, **kwargs: str(target))
    page.save_button.click()
    page.send_button.click()
    assert receiver.offers[0].path == target


def test_outside_the_app_on_file_receives(qtbot, tmp_path, local_video, monkeypatch):
    from featherbox_kit.qt.host import StandaloneContext

    from ..ui import YoutubePage

    context = StandaloneContext("youtube")
    widget = YoutubePage(context)
    qtbot.addWidget(widget)
    assert widget.sound_button.isHidden()
    offers = []
    context.on_file = offers.append
    widget.on_show()
    monkeypatch.setattr(context, "run_async", lambda work, done, failed: done(asyncio.run(work)))
    widget.folder = tmp_path
    widget.url.setText(URL)
    widget.show()
    widget.sound_button.click()
    assert offers[0].name == "clipe.mp4"
    assert offers[0].path.read_bytes() == (local_video.folder / "clipe.mp4").read_bytes()
    widget.shutdown()
    context.close()
    assert not offers[0].path.exists()
