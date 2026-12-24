"""Tela com o motor falso. Nada é baixado, tocado ou mostrado.

``CHOSEN`` é sempre trocado: a escolha do modelo não pode mudar nenhum destes casos.
"""

from __future__ import annotations

import asyncio
import functools
import multiprocessing
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import QTime
from PySide6.QtWidgets import QApplication, QLabel

from featherbox_kit import media
from featherbox_kit.qt import dialogs
from featherbox_kit.qt.host import StandaloneContext

from .. import audio, catalog, logic, ui
from . import test_logic
from .test_logic import DATA, MODEL, needs_ffmpeg

PACKAGE = ui.__package__
no_ffmpeg, inline = test_logic.no_ffmpeg, test_logic.inline
song = test_logic.source  # fixture: um segundo de ruído em "Canção.wav"


@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    loop.run_until_complete(loop.shutdown_default_executor())
    asyncio.set_event_loop(None)
    loop.close()


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(catalog, "CHOSEN", MODEL)
    monkeypatch.setattr(catalog, "download", lambda *_: pytest.fail("baixou sem pedido"))
    for name in ("LOCALAPPDATA", "XDG_DATA_HOME", "HF_HUB_CACHE"):
        monkeypatch.setenv(name, str(tmp_path / "dados"))
    (tmp_path / "temporaria").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "temporaria"))


@pytest.fixture(autouse=True)
def heard(monkeypatch):
    """O que seria tocado: as amostras de cada som, e None a cada parada."""
    sounds = []

    def play(path):
        with wave.open(str(path)) as file:
            sounds.append(np.frombuffer(file.readframes(file.getnframes()), "<i2").astype(int))

    monkeypatch.setattr(ui, "_can_play", lambda: True)
    monkeypatch.setattr(ui, "_play", play)
    monkeypatch.setattr(ui, "_stop_playing", lambda: sounds.append(None))
    return sounds


@pytest.fixture
def context(tmp_path, loop):
    context = StandaloneContext("separar_voz", models_dir=tmp_path / "modelos")
    yield context
    loop.run_until_complete(context.cancel_tasks())
    context.close()


@pytest.fixture
def make_page(qtbot, context):
    pages = []

    def make():
        page = ui.SeparationPage(context)
        qtbot.addWidget(page)
        pages.append(page)
        return page

    yield make
    for page in pages:
        page.shutdown()


@pytest.fixture
def ready(context):
    """O modelo de mentira já no lugar."""
    file = context.models_dir / MODEL.folder / MODEL.file.name
    file.parent.mkdir(parents=True)
    file.write_bytes(DATA)


@pytest.fixture
def info(monkeypatch):
    """Duração e faixas informadas, sem o ffmpeg. Troque ``streams`` e ``duration``."""
    values = {"duration": 180.0, "streams": (stream(2),)}

    def read_info(path, *, cancel=None):
        return media.Info(path, "wav", 0.0, values["duration"], 1, values["streams"])

    monkeypatch.setattr(audio, "read_info", read_info)
    return values


def stream(channels, language="", index=0):
    fields = {"width": 0, "height": 0, "rotation": 0, "pix_fmt": "", "hdr": False}
    return media.Stream(
        index=index,
        kind="audio",
        codec="pcm_s16le",
        start=0.0,
        attached_pic=False,
        channels=channels,
        sample_rate=44_100,
        language=language,
        **fields,
    )


def wait(loop, condition, limit=20.0):
    async def until():
        end = time.monotonic() + limit
        while not condition():
            assert time.monotonic() < end, "não terminou"
            QApplication.processEvents()
            await asyncio.sleep(0.005)

    loop.run_until_complete(until())


def choose(loop, page, path):
    page.open_file(path)
    wait(loop, lambda: page._reading is None)


@pytest.fixture
def work(tmp_path):
    """Onde as pastas de trabalho aparecem."""
    return tmp_path / "temporaria"


@pytest.fixture
def loaded(make_page, loop, info, song, ready, no_ffmpeg):
    """A tela com o modelo e a música, pronta para separar sem ffmpeg nem outro processo."""
    page = make_page()
    choose(loop, page, song)
    return page


@pytest.fixture
def held(monkeypatch):
    """``hold()`` faz a próxima separação parar no bloco 3 de 12 até ser cancelada."""
    real, calls = logic.separate, []

    def separate(source, folder, *, status, cancel, **options):
        calls.append(options)
        (folder / "musica-00000000.f32").write_bytes(b"pela metade")
        status.start("Separando a voz")
        status.block, status.blocks, status.fraction, status.remaining = 2, 12, 2 / 12, 95.0
        assert cancel.wait(20)
        raise logic.Cancelled("Operação cancelada.")

    def hold(active=True):
        monkeypatch.setattr(logic, "separate", separate if active else real)
        return calls

    return hold


@pytest.fixture
def separated(loaded, loop):
    """A tela com a música inteira separada."""
    try_excerpt(loop, loaded)
    loaded.whole_button.click()
    finish(loop, loaded)
    return loaded


@pytest.fixture
def output(tmp_path, monkeypatch):
    """A pasta escolhida ao salvar; ``fake_save`` grava sem o ffmpeg."""
    folder = tmp_path / "saida"
    folder.mkdir()
    monkeypatch.setattr(dialogs, "ask_directory", lambda *_: str(folder))
    monkeypatch.setattr(dialogs, "confirm", lambda *_: pytest.fail("perguntou sem motivo"))

    def fake_save(_song, _vocals, voice, rest, format, *, excerpt, on_progress, cancel):
        assert not excerpt
        voice.write_text(f"voz {format}")
        rest.write_text(f"instrumental {format}")
        on_progress(1.0)
        return ("Aviso da gravação.",)

    monkeypatch.setattr(audio, "save", fake_save)
    return folder


def stuck_process(messages, _task):
    """Avisa que começou e nunca termina: só o cancelamento o encerra."""
    messages.put(("progress", (1, 12)))
    time.sleep(600)


def finish(loop, page):
    wait(loop, lambda: page.job is None)


def try_excerpt(loop, page):
    page.test_button.click()
    finish(loop, page)
    assert page.result is not None, page.separation.message.text()


def texts(widget):
    return [label.text() for label in widget.findChildren(QLabel)]


# -- modelo --------------------------------------------------------------------
def test_everything_about_the_model_comes_before_the_download_button(make_page):
    card = make_page().model_card
    text = "\n".join(texts(card))
    for part in (MODEL.license_note, MODEL.data_note, MODEL.quality_note, MODEL.repository):
        assert part in text
    notes = next(label for label in card.findChildren(QLabel) if MODEL.data_note in label.text())
    buttons = next(
        index
        for index in range(card.body.count())
        if (line := card.body.itemAt(index).layout()) and line.indexOf(card.download_button) >= 0
    )
    assert card.body.indexOf(notes) < buttons
    assert not card.download_button.isHidden()


def test_opening_and_choosing_neither_downloads_nor_separates(
    make_page, loop, info, song, monkeypatch, tmp_path
):
    monkeypatch.setattr(logic, "separate", lambda *_a, **_k: pytest.fail("separou sem pedido"))
    page = make_page()
    page.on_show()
    choose(loop, page, song)
    assert "Canção.wav" in page.file_label.text() and "00:03:00" in page.file_label.text()
    assert "Falta o modelo" in page.hint.text() and not page.test_button.isEnabled()
    assert page.quality.text() == logic.QUALITY_NOTE and not page.quality.isHidden()
    assert not list((tmp_path / "temporaria").iterdir())


def test_downloads_only_on_click(make_page, loop, info, song, context, monkeypatch):
    calls = []

    def download(model, folder, progress, cancel):
        calls.append(model)
        file = folder / model.folder / model.file.name
        file.parent.mkdir(parents=True)
        file.write_bytes(DATA)

    monkeypatch.setattr(catalog, "download", download)
    page = make_page()
    choose(loop, page, song)
    assert not calls
    page.model_card.download_button.click()
    wait(loop, lambda: page.model_card.ready)
    assert calls == [MODEL] and page.test_button.isEnabled()


def test_without_a_chosen_model_the_screen_explains(make_page, loop, info, song, monkeypatch):
    monkeypatch.setattr(catalog, "CHOSEN", None)
    page = make_page()
    page.on_show()
    assert logic.NOT_CHOSEN in texts(page) and page.model_card is None
    choose(loop, page, song)
    for control in (page.drop, page.test_button, page.whole_button):
        assert not control.isEnabled()


def test_opening_imports_nothing_heavy():
    code = (
        f"import sys, {PACKAGE}.ui\n"
        "print([m for m in ('numpy', 'onnxruntime', 'httpx') if m in sys.modules])"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert done.stdout.strip() == "[]", done.stderr


# -- arquivo -------------------------------------------------------------------
def test_offers_the_track_only_when_there_is_a_choice(make_page, loop, info, song, ready):
    page = make_page()
    choose(loop, page, song)
    assert page.track.isHidden() and page.start.maximumTime() == QTime(0, 2, 59)
    info["streams"] = (stream(2, "por"), stream(1, index=1))
    choose(loop, page, song)
    assert not page.track.isHidden() and not page.track_note.isHidden()
    assert [page.track.itemText(i) for i in range(2)] == [
        "Faixa 1, por, 2 canais",
        "Faixa 2, 1 canal",
    ]


def test_unreadable_file_is_explained(make_page, loop, song, ready, monkeypatch, caplog):
    def fail(error):
        def read_info(_path, *, cancel=None):
            raise error

        monkeypatch.setattr(audio, "read_info", read_info)

    page = make_page()
    fail(audio.AudioError("O arquivo não tem som."))
    choose(loop, page, song)
    assert page.file_status.text() == "O arquivo não tem som." and not page.test_button.isEnabled()
    fail(ValueError("segredo Canção.wav"))
    choose(loop, page, song)
    assert "Erro inesperado" in page.file_status.text()
    assert "ValueError" in caplog.text and "Canção" not in caplog.text


def test_a_second_file_replaces_the_one_being_read(make_page, loop, info, song, monkeypatch):
    read_info, cancelled = audio.read_info, []

    def slow(path, *, cancel):
        if path.name == "lenta.wav":
            cancelled.append(cancel.wait(10))
        return read_info(path)

    monkeypatch.setattr(audio, "read_info", slow)
    page = make_page()
    page.open_file(Path("lenta.wav"))
    choose(loop, page, song)
    wait(loop, lambda: cancelled)
    loop.run_until_complete(asyncio.sleep(0.05))
    assert cancelled == [True] and "Canção.wav" in page.file_label.text()
    assert page.info.path == song


# -- separação -----------------------------------------------------------------
def test_excerpt_comes_first_and_brings_the_estimate(loaded, loop, work, context, monkeypatch):
    calls, separate = [], logic.separate
    monkeypatch.setattr(
        logic,
        "separate",
        lambda *a, **k: calls.append((k["start"], k["seconds"])) or separate(*a, **k),
    )
    monkeypatch.setattr(logic, "estimate", lambda _result, seconds: seconds * 2)
    assert not loaded.whole_button.isEnabled() and "Teste um trecho antes" in loaded.hint.text()
    loaded.start.setTime(QTime(0, 1, 5))
    loaded.test_button.click()
    assert context.signal == ("busy", "Separando um trecho")
    finish(loop, loaded)
    assert calls == [(65.0, 20.0)] and context.signal is None
    assert "cerca de 6 min neste computador" in loaded.hint.text()
    assert (
        "00:01:05" in loaded.result_label.text()
        and "Trecho separado" in loaded.separation.message.text()
    )
    assert loaded.whole_button.isEnabled() and not loaded.test_button.isEnabled()
    assert len(list(work.glob("separar_voz-*"))) == 1
    loaded.start.setTime(QTime(0, 0, 10))  # outro ponto: dá para testar de novo
    assert loaded.test_button.isEnabled() and "Nada separado" in loaded.result_label.text()


def test_whole_song_replaces_the_excerpt(loaded, loop, work):
    try_excerpt(loop, loaded)
    excerpt = loaded.result.separated.vocals
    loaded.whole_button.click()
    assert excerpt.exists()  # continua disponível durante a separação
    finish(loop, loaded)
    assert loaded.result.start is None and not loaded.result.separated.song.excerpt
    assert not excerpt.parent.exists() and len(list(work.glob("separar_voz-*"))) == 1
    assert not loaded.whole_button.isEnabled() and not loaded.test_button.isEnabled()
    assert "ainda não foram salvas" in loaded.separation.message.text()


def test_shows_progress_and_cancel_frees_the_screen(loaded, loop, held, work):
    held()
    loaded.test_button.click()
    wait(loop, lambda: "bloco" in loaded.separation.message.text())
    message = loaded.separation.message.text()
    assert "bloco 3 de 12" in message and "Falta cerca de 2 min" in message
    assert loaded.separation.bar.value() == 167 and not loaded.separation.bar.isHidden()
    assert not loaded.track.isEnabled() and not loaded.start.isEnabled()
    loaded.separation.cancel_button.click()
    finish(loop, loaded)
    assert loaded.separation.message.text().startswith("Cancelado")
    assert loaded.test_button.isEnabled() and loaded.separation.bar.isHidden()
    assert loaded.separation.cancel_button.isHidden() and not list(work.iterdir())


def test_cancelling_the_whole_song_keeps_the_excerpt(loaded, loop, held):
    try_excerpt(loop, loaded)
    held()
    loaded.whole_button.click()
    loaded.cancel()
    finish(loop, loaded)
    assert loaded.result.start == 0 and loaded.result.separated.vocals.exists()
    assert loaded.whole_button.isEnabled()


def test_double_click_starts_only_one(loaded, loop, held):
    calls = held()
    loaded.test_button.click()
    loaded.test_button.click()
    loaded.test()
    loaded.separate_whole()
    wait(loop, lambda: calls)
    loaded.cancel()
    finish(loop, loaded)
    assert len(calls) == 1


def test_changing_the_file_cancels_the_work(loaded, loop, held, song, work):
    held()
    loaded.test_button.click()
    wait(loop, lambda: list(work.glob("separar_voz-*/*.f32")))
    choose(loop, loaded, song)
    assert loaded.job is None and loaded.separation.message.isHidden()
    wait(loop, lambda: not list(work.iterdir()))
    held(False)
    try_excerpt(loop, loaded)  # a tela segue usável
    choose(loop, loaded, song)
    assert not list(work.iterdir()) and loaded.result is None
    assert not loaded.whole_button.isEnabled()  # outra música: teste de novo


def test_late_result_of_an_abandoned_work_is_thrown_away(loaded, loop, song, work, monkeypatch):
    separate, go, done = logic.separate, threading.Event(), []

    def stubborn(*arguments, cancel, **options):
        go.wait(20)
        done.append(separate(*arguments, **options))  # não percebeu o cancelamento
        return done[0]

    monkeypatch.setattr(logic, "separate", stubborn)
    loaded.test_button.click()
    choose(loop, loaded, song)
    go.set()
    wait(loop, lambda: done and not list(work.iterdir()))
    assert loaded.result is None


def test_the_chosen_track_is_the_one_separated(loaded, loop, info, song, held):
    info["streams"] = (stream(2), stream(2, index=1))
    choose(loop, loaded, song)
    try_excerpt(loop, loaded)
    loaded.track.setCurrentIndex(1)
    assert not loaded.whole_button.isEnabled()  # cada faixa é outra música
    calls = held()
    loaded.test_button.click()
    wait(loop, lambda: calls)
    assert calls[0]["track"] == 1
    loaded.cancel()
    finish(loop, loaded)


def test_song_over_the_limit_can_only_be_tested(loaded, loop, info, song):
    info["duration"] = audio.MAX_SECONDS + 1.0
    choose(loop, loaded, song)
    try_excerpt(loop, loaded)
    assert not loaded.whole_button.isEnabled() and "mais de 1 hora" in loaded.hint.text()


def test_failure_is_explained_and_leaves_nothing(loaded, loop, work, monkeypatch, caplog):
    def fail(error):
        def separate(_source, folder, **_options):
            (folder / "voz-00000000.f32").write_bytes(b"resto")
            raise error

        monkeypatch.setattr(logic, "separate", separate)
        loaded.test_button.click()
        finish(loop, loaded)
        assert not list(work.iterdir()) and loaded.test_button.isEnabled()
        return loaded.separation.message.text()

    assert fail(logic.SeparationError("Faltou memória.")) == "Faltou memória."
    assert "espaço em disco" in fail(OSError(28, "cheio", "C:/Canção.wav"))
    assert "OSError" in caplog.text and "Canção" not in caplog.text


# -- som -----------------------------------------------------------------------
def play(loop, page, which):
    page.listen_buttons[which].click()
    wait(loop, lambda: page._playing is not None)


def test_the_three_sounds_are_the_same_moment(loaded, loop, heard, work):
    assert not any(control.isEnabled() for control in loaded.listen_buttons.values())
    try_excerpt(loop, loaded)
    for which in audio.SOUNDS:
        play(loop, loaded, which)
    music, stop, voice, stop_again, rest = heard  # um para o outro
    assert stop is None and stop_again is None
    assert np.abs(music - voice - rest).max() <= 2 and np.abs(music - 2 * voice).max() <= 2
    assert loaded.sound_message.text() == "Tocando: instrumental."
    loaded.stop_button.click()
    assert heard[-1] is None and not loaded.stop_button.isEnabled()
    assert not list(work.glob("*/ouvir-*"))


def test_the_whole_song_plays_from_the_chosen_point(loaded, loop, heard, monkeypatch):
    calls, sample = [], logic.sample

    def recorded(result, which, *, start, seconds):
        calls.append((start, seconds))
        return sample(result, which, start=0.0, seconds=seconds)

    monkeypatch.setattr(logic, "sample", recorded)
    loaded.start.setTime(QTime(0, 0, 40))
    try_excerpt(loop, loaded)
    play(loop, loaded, "voz")
    loaded.whole_button.click()
    finish(loop, loaded)
    play(loop, loaded, "voz")
    assert calls == [(0.0, 20.0), (40.0, 20.0)]
    loaded.start.setTime(QTime(0, 0, 41))
    assert heard[-1] is None and loaded._playing is None


def test_sound_ends_by_itself(loaded, loop):
    try_excerpt(loop, loaded)
    play(loop, loaded, "musica")
    assert 0 < loaded._sound_end.remainingTime() <= 1000  # a música de teste tem 1 s
    loaded._sound_end.start(0)
    wait(loop, lambda: loaded._playing is None)
    assert loaded.sound_message.isHidden()


def test_leaving_the_tool_stops_the_sound(loaded, loop, heard):
    try_excerpt(loop, loaded)
    loaded.show()  # plataforma offscreen: nada aparece
    play(loop, loaded, "voz")
    loaded.hide()
    assert heard[-1] is None and loaded._playing is None
    loaded.show()
    loaded.listen("voz")
    loaded.hide()  # antes de o som ficar pronto
    loop.run_until_complete(asyncio.sleep(0.2))
    assert len(heard) == 2 and loaded._playing is None


def test_sound_failure_is_explained(loaded, loop, monkeypatch):
    def refuse(_path):
        raise RuntimeError("Failed to play sound")

    try_excerpt(loop, loaded)
    monkeypatch.setattr(ui, "_play", refuse)
    loaded.listen("voz")
    wait(loop, lambda: loaded._request is None)
    assert "não conseguiu tocar" in loaded.sound_message.text()


def test_without_winsound_the_buttons_disappear(loaded, loop, monkeypatch):
    monkeypatch.setattr(ui, "_can_play", lambda: False)
    try_excerpt(loop, loaded)
    assert all(control.isHidden() for control in loaded.listen_buttons.values())
    assert loaded.stop_button.isHidden() and "só funciona no Windows" in loaded.result_label.text()
    assert loaded.whole_button.isEnabled()


def test_windows_plays_without_blocking(monkeypatch):
    monkeypatch.undo()
    calls = []
    fake = SimpleNamespace(
        SND_FILENAME=1, SND_ASYNC=2, SND_NODEFAULT=4, PlaySound=lambda *call: calls.append(call)
    )
    monkeypatch.setitem(sys.modules, "winsound", fake)
    ui._play(Path("a.wav"))
    ui._stop_playing()
    assert calls == [("a.wav", 7), (None, 0)]


# -- gravação ------------------------------------------------------------------
VOICE, REST = "Canção - voz.wav", "Canção - instrumental.wav"


def contents(folder):
    return {path.name: path.read_text() for path in folder.iterdir()}


def test_saves_both_tracks_with_the_names_shown_before(separated, loop, output, song):
    original = song.read_bytes()
    assert VOICE in separated.names_label.text() and REST in separated.names_label.text()
    separated.save_button.click()
    finish(loop, separated)
    assert contents(output) == {VOICE: "voz wav", REST: "instrumental wav"}
    message = separated.saving.message.text()
    assert separated.separation.message.isHidden()  # dizia que faltava salvar
    assert str(output) in message and "Aviso da gravação." in message and test_logic.NOTE in message
    separated.format.setCurrentIndex(separated.format.findData("flac"))
    assert "Canção - voz.flac" in separated.names_label.text()
    separated.save_button.click()
    finish(loop, separated)
    assert contents(output)["Canção - voz.flac"] == "voz flac"
    assert song.read_bytes() == original


def test_an_excerpt_cannot_be_saved(loaded, loop, output):
    assert (
        loaded.save_button.text() == "Salvar as duas faixas" and not loaded.save_button.isEnabled()
    )
    try_excerpt(loop, loaded)
    assert loaded.save_button.text() == "Para salvar, separe a música inteira"
    assert not loaded.save_button.isEnabled() and loaded.names_label.isHidden()
    loaded.save()
    assert loaded.job is None and not contents(output)


def test_asks_before_replacing(separated, loop, output, monkeypatch):
    (output / REST).write_text("de antes")
    questions, answers = [], [False, True]

    def confirm(_parent, _title, text, _action):
        questions.append(text)
        return answers.pop(0)

    monkeypatch.setattr(dialogs, "confirm", confirm)
    separated.save()
    assert separated.job is None and contents(output) == {REST: "de antes"}
    separated.save()
    finish(loop, separated)
    assert contents(output) == {VOICE: "voz wav", REST: "instrumental wav"}
    assert REST in questions[0] and VOICE not in questions[0]


def test_never_writes_over_the_original(separated, loop, output, monkeypatch):
    (output / VOICE).write_text("a música")
    separated.info = media.Info(output / VOICE, "wav", 0.0, 1.0, 1, (stream(2),))
    monkeypatch.setattr(audio, "names", lambda *_: (VOICE, REST))
    separated.save()
    assert separated.job is None and "original nunca" in separated.saving.message.text()
    assert contents(output) == {VOICE: "a música"}


def test_giving_up_on_the_folder_saves_nothing(separated, monkeypatch):
    monkeypatch.setattr(dialogs, "ask_directory", lambda *_: "")
    separated.save()
    assert separated.job is None and separated.saving.message.isHidden()


def test_tells_which_track_was_saved_when_the_second_fails(separated, loop, output, monkeypatch):
    save = audio.save

    def intruder(*arguments, **options):
        (output / REST).write_text("chegou depois")  # outro programa, durante a gravação
        return save(*arguments, **options)

    monkeypatch.setattr(audio, "save", intruder)
    separated.save()
    finish(loop, separated)
    assert f"A voz foi salva em {VOICE}, mas o instrumental não" in separated.saving.message.text()
    assert contents(output) == {VOICE: "voz wav", REST: "chegou depois"}
    assert separated.save_button.isEnabled()  # dá para tentar em outra pasta


def test_cancelling_the_recording_leaves_nothing(separated, loop, output, monkeypatch):
    def slow(_song, _vocals, voice, _rest, _format, *, cancel, **_options):
        voice.write_text("pela metade")
        assert cancel.wait(20)
        raise audio.Cancelled("Operação cancelada.")

    monkeypatch.setattr(audio, "save", slow)
    separated.save()
    wait(loop, lambda: list(output.iterdir()))
    separated.saving.cancel_button.click()
    finish(loop, separated)
    assert not list(output.iterdir()) and separated.saving.message.text().startswith("Cancelado")
    assert separated.save_button.isEnabled()


# -- encerramento --------------------------------------------------------------
def close(loop, page, context):
    page.shutdown()
    loop.run_until_complete(context.cancel_tasks())


def test_closing_while_reading(make_page, loop, song, context, monkeypatch):
    cancelled = []
    monkeypatch.setattr(audio, "read_info", lambda _path, cancel: cancelled.append(cancel.wait(20)))
    page = make_page()
    page.open_file(song)
    loop.run_until_complete(asyncio.sleep(0.05))
    close(loop, page, context)
    assert cancelled == [True]


def test_closing_while_separating(loaded, loop, context, held, work):
    held()
    loaded.test_button.click()
    wait(loop, lambda: list(work.glob("separar_voz-*/*.f32")))
    close(loop, loaded, context)
    assert not list(work.iterdir()) and context.signal is None


def test_closing_while_listening(separated, loop, context, heard, work):
    play(loop, separated, "voz")
    close(loop, separated, context)
    assert heard[-1] is None and not list(work.iterdir())


def test_closing_while_the_sound_is_prepared(separated, loop, context, heard, work, monkeypatch):
    sample, started = logic.sample, threading.Event()

    def slow(*arguments, **options):
        started.set()
        time.sleep(0.1)
        return sample(*arguments, **options)

    monkeypatch.setattr(logic, "sample", slow)
    separated.listen("voz")
    wait(loop, started.is_set)
    close(loop, separated, context)
    assert not heard and not list(work.iterdir())


def test_closing_while_saving(separated, loop, context, output, work, monkeypatch):
    def slow(_song, vocals, voice, _rest, _format, *, cancel, **_options):
        with vocals.open("rb"):  # aberto: a pasta só pode sair depois
            voice.write_text("pela metade")
            assert cancel.wait(20)
        raise audio.Cancelled("Operação cancelada.")

    monkeypatch.setattr(audio, "save", slow)
    separated.save()
    wait(loop, lambda: list(output.iterdir()))
    close(loop, separated, context)
    assert not list(output.iterdir()) and not list(work.iterdir())


# -- de verdade, com o ffmpeg e o outro processo -------------------------------
@needs_ffmpeg
def test_whole_flow_with_ffmpeg_and_the_other_process(
    make_page, loop, song, ready, context, output, heard, work, monkeypatch
):
    monkeypatch.undo()  # volta a gravação de verdade; o que toca som continua trocado abaixo
    monkeypatch.setattr(catalog, "CHOSEN", MODEL)
    monkeypatch.setattr(tempfile, "tempdir", str(work))
    monkeypatch.setattr(dialogs, "ask_directory", lambda *_: str(output))
    for name in ("_play", "_stop_playing"):
        monkeypatch.setattr(ui, name, lambda *_: None)
    page = make_page()
    choose(loop, page, song)
    try_excerpt(loop, page)
    page.whole_button.click()
    finish(loop, page)
    page.save_button.click()
    finish(loop, page)
    assert sorted(path.name for path in output.iterdir()) == [REST, VOICE]
    separate = functools.partial(logic.separate, target=stuck_process)
    monkeypatch.setattr(logic, "separate", separate)
    choose(loop, page, song)
    page.test_button.click()
    wait(loop, lambda: page.job.status.block == 1)
    assert multiprocessing.active_children()
    close(loop, page, context)
    assert not multiprocessing.active_children() and not list(work.iterdir())
