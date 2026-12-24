"""Texto revisado: horários, avisos e pessoas."""

import dataclasses

import pytest

from .. import logic, transcript

CUT = "Transcrição incompleta: vai só até 00:00:20."
TALK = "[00:00:01.250] Ana: oi.\n[00:00:20] Ana: tchau."


@pytest.fixture
def original():
    return dataclasses.replace(transcript.parse(TALK, "a.txt"), warnings=(CUT,))


def test_review_keeps_the_exact_times_and_the_warning(original):
    text = transcript.to_editable(original).replace("tchau", "até logo")
    found = logic.reviewed(text, original)
    assert found.lines[0].start == 1.25 and found.lines[1].text == "Ana: até logo."
    assert found.warnings == (CUT,) and found.source == "a.txt"
    assert not logic.reviewed("", original).lines


@pytest.mark.parametrize(
    ("confirmed", "speaker"), [((), ""), (("Ana",), "Ana"), (("Bia",), ""), (("Ana", "Bia"), "")]
)
def test_only_the_confirmed_names_count(original, confirmed, speaker):
    found = logic.reviewed(TALK, original, confirmed)
    assert found.lines[0].speaker == speaker and found.speakers == ("Ana",)
    assert found.speakers_confirmed is bool(speaker)


def test_name_marked_in_the_text_needs_no_confirmation(original):
    found = logic.reviewed("[00:00:01 | Bia] oi.", original)
    assert found.lines[0].speaker == "Bia" and found.speakers_confirmed


def test_models_dir_is_not_created(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert logic.default_models_dir() == tmp_path / "ata_reuniao" / "modelos"
    assert not list(tmp_path.iterdir())
