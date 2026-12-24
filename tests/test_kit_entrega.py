"""Entrega de um arquivo de uma tela para outra. Sem internet e sem janela."""

import subprocess
import sys
import traceback
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from featherbox_kit.handoff import KINDS, FileOffer, HandoffError
from featherbox_kit.qt.host import StandaloneContext


@pytest.fixture
def audio(tmp_path):
    path = tmp_path / "pasta-secreta" / "original.m4a"
    path.parent.mkdir()
    path.write_bytes(b"audio")
    return path


def test_valid_offer_keeps_what_was_given(audio):
    offer = FileOffer("audio", audio, "Aula 1.m4a")
    assert KINDS == ("audio",)
    assert (offer.kind, offer.path, offer.name) == ("audio", audio, "Aula 1.m4a")
    assert audio.read_bytes() == b"audio"
    with pytest.raises(FrozenInstanceError):
        offer.path = audio.parent


def test_path_given_as_text_becomes_path(audio):
    assert FileOffer("audio", str(audio), "a.m4a").path == audio


@pytest.mark.parametrize("kind", ["video", "", "AUDIO", None, ["audio"]])
def test_unknown_kind_is_refused(audio, kind):
    with pytest.raises(HandoffError, match="tipo de arquivo"):
        FileOffer(kind, audio, "a.m4a")


def test_relative_path_is_refused_even_if_the_file_exists(audio, monkeypatch):
    monkeypatch.chdir(audio.parent)
    with pytest.raises(HandoffError, match="caminho completo"):
        FileOffer("audio", Path(audio.name), "a.m4a")


@pytest.mark.parametrize(
    ("make", "message"),
    [
        (lambda folder: folder / "sumiu.m4a", "não existe mais"),
        (lambda folder: folder / "com\x00nulo.m4a", "não existe mais"),
        (lambda folder: folder, "não é um arquivo"),
        (lambda folder: folder / "vazio.m4a", "está vazio"),
    ],
)
def test_unusable_file_is_refused_without_showing_the_path(audio, make, message):
    folder = audio.parent
    (folder / "vazio.m4a").touch()
    with pytest.raises(HandoffError, match=message) as caught:
        FileOffer("audio", make(folder), "a.m4a")
    # Nem a mensagem nem a causa encadeada, que iria junto para o log.
    assert "pasta-secreta" not in "".join(traceback.format_exception_only(caught.value))
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__ or caught.value.__context__ is None


@pytest.mark.parametrize(
    ("given", "shown"),
    [
        (r"C:\Users\fulano\aula.m4a", "aula.m4a"),
        ("../../fora/aula.m4a", "aula.m4a"),
        ("au\x00la\r\n\x7f.m4a", "aula.m4a"),
        ("aula\u202e4pm.m4a", "aula4pm.m4a"),
        ("Título: parte 1?.m4a", "Título_ parte 1_.m4a"),
        ("CON.m4a", "_CON.m4a"),
        ("", "arquivo"),
        (" .. ", "arquivo"),
        ("pasta/", "arquivo"),
        ("\n\t", "arquivo"),
    ],
)
def test_name_becomes_a_simple_name(audio, given, shown):
    assert FileOffer("audio", audio, given).name == shown


def test_long_name_is_cut_and_keeps_the_extension(audio):
    name = FileOffer("audio", audio, "a" * 500 + ".m4a").name
    assert len(name) == 150
    assert name.endswith(".m4a")


def test_repr_shows_only_the_kind(audio):
    text = repr(FileOffer("audio", audio, "Título particular.m4a"))
    assert text == "FileOffer(kind='audio')"


def test_contract_does_not_load_qt():
    code = "import sys, featherbox_kit.handoff; sys.exit('PySide6' in sys.modules)"
    root = Path(__file__).resolve().parents[1]
    assert subprocess.run([sys.executable, "-c", code], cwd=root, timeout=60).returncode == 0


@pytest.fixture
def context():
    result = StandaloneContext("exemplo")
    yield result
    result.close()


def test_alone_there_is_nobody_to_receive(context, audio):
    assert context.can_send("audio") is False
    with pytest.raises(HandoffError, match="Não há outra tela"):
        context.send_file("audio", audio, "a.m4a")


def test_on_file_receives_the_offer(context, audio):
    received = []
    context.on_file = received.append
    assert context.can_send("audio") is True
    assert context.can_send("video") is False
    assert context.send_file("audio", audio, "Aula.m4a") is None
    assert received == [FileOffer("audio", audio, "Aula.m4a")]


def test_invalid_offer_never_reaches_the_destination(context, audio):
    received = []
    context.on_file = received.append
    with pytest.raises(HandoffError):
        context.send_file("video", audio, "a.m4a")
    with pytest.raises(HandoffError):
        context.send_file("audio", audio.parent / "sumiu.m4a", "a.m4a")
    assert received == []


def test_refusal_goes_back_to_who_offered(context, audio):
    def refuse(offer):
        raise HandoffError("Ocupada com outro arquivo.")

    context.on_file = refuse
    with pytest.raises(HandoffError, match="Ocupada"):
        context.send_file("audio", audio, "a.m4a")
    assert audio.read_bytes() == b"audio"
