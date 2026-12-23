"""Testes do contrato da limpeza: relatório, nomes, tipos aceitos e proteção do original."""

import base64
import json
import threading
from pathlib import Path

import pytest

from .. import logic
from ..report import MAX_DETAIL, Cancelled, CleanError, Finding, NeedsConsent


@pytest.fixture(scope="module")
def images():
    text = Path(__file__).with_name("imagens.json").read_text("utf-8")
    return {name: base64.b64decode(data) for name, data in json.loads(text).items()}


def test_suggested_name():
    assert logic.suggested_name(Path("pasta/foto.jpg")) == "foto-sem-metadados.jpg"
    assert logic.suggested_name(Path("viagem.2024.PNG")) == "viagem.2024-sem-metadados.PNG"


def test_finding_detail_is_short_and_has_no_control_characters():
    assert Finding("Autor", "Fulana\r\n\x1b[31m\u202eTeste\x00").detail == "Fulana [31m Teste"
    assert Finding("Bloco a\x1b\nb").name == "Bloco a b"
    long = Finding("Comentário", "a" * 5000).detail
    assert len(long) == MAX_DETAIL and long.endswith("…")


def test_consent_is_a_clean_error_with_the_reason():
    with pytest.raises(CleanError, match="assinatura") as caught:
        raise NeedsConsent("A assinatura digital será perdida.")
    assert isinstance(caught.value, NeedsConsent)
    assert caught.value.reason == "A assinatura digital será perdida."


def test_origin_is_never_changed_and_never_the_destination(tmp_path, images):
    source = tmp_path / "foto.jpg"
    source.write_bytes(images["jpeg_simples"])
    before = source.read_bytes(), source.stat().st_mtime_ns
    logic.clean(source, tmp_path / "copia.jpg")
    with pytest.raises(CleanError, match="próprio original"):
        logic.clean(source, source)
    (tmp_path / "outra.jpg").write_bytes(b"de outra pessoa")
    with pytest.raises(CleanError, match="já existe"):
        logic.clean(source, tmp_path / "outra.jpg")
    assert (tmp_path / "outra.jpg").read_bytes() == b"de outra pessoa"
    assert (source.read_bytes(), source.stat().st_mtime_ns) == before


@pytest.mark.parametrize(
    ("name", "content", "message"),
    [
        ("foto.jpg", b"", "vazio"),
        ("foto.jpg", b"texto comum", "corrompido ou a extensão foi trocada"),
        ("foto.heic", b"\0\0\0\x18ftypheic", "Aceitos: JPEG"),
        ("sem-extensao", b"nada", "Aceitos: JPEG"),
    ],
)
def test_refused_files(tmp_path, name, content, message):
    source = tmp_path / name
    source.write_bytes(content)
    with pytest.raises(CleanError, match=message):
        logic.clean(source, tmp_path / "copia")
    assert [p.name for p in tmp_path.iterdir()] == [name]


def test_wrong_extension_says_the_right_one(tmp_path, images):
    source = tmp_path / "foto.png"
    source.write_bytes(images["jpeg_simples"])
    with pytest.raises(CleanError, match=r"é JPEG, mas a extensão é \.png.*\.jpg"):
        logic.clean(source, tmp_path / "copia.png")


def test_missing_file_folder_and_huge_file(tmp_path, monkeypatch, images):
    for path in (tmp_path / "nada.jpg", tmp_path):
        with pytest.raises(CleanError, match="não existe ou não é"):
            logic.clean(path, tmp_path / "copia.jpg")
    source = tmp_path / "foto.jpg"
    source.write_bytes(images["jpeg_simples"])
    with pytest.raises(CleanError, match="ler foto.jpg ou gravar"):
        logic.clean(source, tmp_path / "sem-pasta" / "copia.jpg")
    monkeypatch.setattr(logic.images, "MAX_BYTES", 100)
    with pytest.raises(CleanError, match="500 MB"):
        logic.clean(source, tmp_path / "copia.jpg")
    assert not (tmp_path / "copia.jpg").exists()


def test_cancel_and_failure_leave_nothing(tmp_path, monkeypatch, images):
    source, partial = tmp_path / "foto.jpg", tmp_path / "copia.jpg"
    source.write_bytes(images["jpeg_simples"])
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(Cancelled):
        logic.clean(source, partial, cancel=cancel)

    def full_disk(_handle):
        raise OSError(28, "disco cheio")

    monkeypatch.setattr(logic.images.os, "fsync", full_disk)
    with pytest.raises(CleanError, match="disco cheio"):
        logic.clean(source, partial)
    assert not partial.exists()
