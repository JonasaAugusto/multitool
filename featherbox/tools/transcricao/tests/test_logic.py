"""Formatos de saída. O motor é testado em tests/test_kit_transcricao.py, no Featherbox."""

import pytest

from featherbox_kit.download import ModelFile

from .. import logic

SEGMENTS = [(0.0, 1.5, "Olá."), (1.6, 3.0, "Tudo bem?"), (3700.25, 3701.0, "a --> b")]


def test_formats():
    assert logic.to_text(SEGMENTS) == "Olá. Tudo bem?\n\na --> b\n"
    srt = logic.to_srt(SEGMENTS)
    assert srt.startswith("1\n00:00:00,000 --> 00:00:01,500\nOlá.\n\n2\n")
    assert "01:01:40,250 --> 01:01:41,000" in srt
    vtt = logic.render(SEGMENTS, "vtt")
    assert vtt.startswith("WEBVTT\n\n00:00:00.000 --> 00:00:01.500")
    assert "a -> b" in vtt
    assert logic.to_text([]) == ""
    with pytest.raises(logic.TranscriptionError):
        logic.render(SEGMENTS, "doc")


def test_default_models_dir(tmp_path):
    env = {"LOCALAPPDATA": str(tmp_path)}
    own = tmp_path / "transcricao" / "modelos"
    app = tmp_path / "Featherbox" / "models" / "transcricao"
    assert logic.default_models_dir(env) == own
    app.mkdir(parents=True)
    assert logic.default_models_dir(env) == app


def test_default_models_dir_prefers_the_one_with_the_model(tmp_path, monkeypatch):
    env = {"LOCALAPPDATA": str(tmp_path)}
    monkeypatch.setattr(logic.model, "FILES", (ModelFile("model.bin", 1, "0" * 64),))
    (tmp_path / "Featherbox" / "models" / "transcricao").mkdir(parents=True)
    own = tmp_path / "transcricao" / "modelos"
    (own / "large-v3").mkdir(parents=True)
    (own / "large-v3" / "model.bin").write_bytes(b"x")
    assert logic.default_models_dir(env) == own
