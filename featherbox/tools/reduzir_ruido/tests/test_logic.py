"""Limites, erros, modelo em processo separado e mistura, sem ffmpeg."""

import os
import threading
import time
import wave
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from featherbox_kit import media

from .. import logic

TOOLS = media.Tools("ffmpeg", "ffprobe")


def track(kind: str = "audio", **changes) -> media.Stream:
    values = {
        **{"index": 0, "kind": kind, "codec": "aac", "start": 0.0, "width": 0, "height": 0},
        **{"rotation": 0, "pix_fmt": "", "hdr": False, "attached_pic": False},
        **{"channels": 2, "sample_rate": 48_000, "language": ""},
    }
    return media.Stream(**(values | changes))


def info(name: str = "a.mp4", container: str = "mov,mp4,m4a", *streams, duration: float = 60.0):
    return media.Info(Path(name), container, 0.0, duration, 1000, streams or (track(),))


@pytest.fixture
def no_ffmpeg(monkeypatch):
    monkeypatch.setattr(media, "run", lambda *_args, **_options: pytest.fail("chamou o ffmpeg"))
    return monkeypatch


# -- limites da extração --
@pytest.mark.parametrize(
    "found, reason",
    [
        (info(duration=3 * 3600 + 1), "3 horas"),
        (info("a.mp4", "mp4", track(channels=9)), "9 canais"),
        (info("a.mp4", "mp4", track(channels=0)), "corrompida"),
        (info("a.mp4", "mp4", track("video")), "não tem som"),
    ],
)
def test_limits_come_before_the_work(no_ffmpeg, tmp_path, found, reason):
    no_ffmpeg.setattr(media, "probe", lambda *_args: found)
    with pytest.raises(logic.NoiseError, match=reason):
        logic.extract(Path("a.mp4"), tmp_path, tools=TOOLS)


def test_space_for_three_files(no_ffmpeg, tmp_path):
    no_ffmpeg.setattr(media, "probe", lambda *_args: info(duration=3600))
    needed = 3 * 3600 * 48_000 * 2 * 4 + media.SPARE_BYTES
    no_ffmpeg.setattr(media.shutil, "disk_usage", lambda _path: SimpleNamespace(free=needed - 1))
    with pytest.raises(logic.NoiseError, match="espaço em disco"):
        logic.extract(Path("a.mp4"), tmp_path, tools=TOOLS)


def test_a_false_duration_does_not_pass_the_limit(monkeypatch, tmp_path):
    def run(_tools, arguments, **_options):
        assert arguments[arguments.index("-t") + 1] == "3"
        with open(arguments[-1], "wb") as file:
            file.truncate(3 * 48_000 * 2 * 4)

    monkeypatch.setattr(logic, "MAX_SECONDS", 2)
    monkeypatch.setattr(media, "probe", lambda *_args: info(duration=1))
    monkeypatch.setattr(media, "run", run)
    with pytest.raises(logic.NoiseError, match="limite"):
        logic.extract(Path("a.mp4"), tmp_path, tools=TOOLS)
    assert not list(tmp_path.iterdir())


# -- nível do chiado --
def raw(folder: Path, sound: np.ndarray, name: str = "original.f32") -> logic.Audio:
    path = folder / name
    sound.astype("<f4").tofile(path)
    return logic.Audio(path, sound.shape[1], len(sound), track(channels=sound.shape[1]), info())


def test_noise_level_comes_from_the_quiet_moments(tmp_path):
    sound = np.random.default_rng(3).normal(0, 0.005, (480_000, 2))  # -46 dB
    sound[:, 1] = 0
    sound[: 480_000 * 3 // 4, 0] += 0.3 * np.sin(np.arange(480_000 * 3 // 4) / 20)
    assert logic._noise_floor(raw(tmp_path, sound)) == pytest.approx(-46, abs=0.5)


@pytest.mark.parametrize("level, expected", [(0.0, -80), (1e-7, -80), (0.5, -30)])
def test_noise_level_stays_in_the_filter_range(tmp_path, level, expected):
    assert logic._noise_floor(raw(tmp_path, np.full((100, 1), level))) == expected


# -- modelo, com um processo falso --
@pytest.fixture
def fake_model(monkeypatch, tmp_path):
    monkeypatch.setattr(logic.model, "locate", lambda folder: folder / "modelo.onnx")
    return raw(tmp_path, np.random.default_rng(4).uniform(-0.5, 0.5, (10_000, 2)))


def test_model_runs_in_a_process_with_progress(fake_model, tmp_path):
    status = logic.Status()
    path = logic.clean(fake_model, tmp_path, models_dir=tmp_path, status=status, target=halve)
    np.testing.assert_array_equal(np.fromfile(path, "<f4"), np.fromfile(fake_model.path, "<f4") / 2)
    assert (status.stage, status.fraction) == ("Reduzindo o ruído", 0.5)


def test_model_failure_leaves_nothing(fake_model, tmp_path):
    with pytest.raises(logic.NoiseError, match="motivo claro"):
        logic.clean(fake_model, tmp_path, models_dir=tmp_path, target=fail)
    with pytest.raises(logic.NoiseError, match="outra duração"):
        logic.clean(fake_model, tmp_path, models_dir=tmp_path, target=shorten)
    assert os.listdir(tmp_path) == ["original.f32"]


def test_cancel_ends_the_model_and_erases_the_partial(fake_model, tmp_path):
    cancel, failures, status = threading.Event(), [], logic.Status()

    def work():
        try:
            logic.clean(
                fake_model,
                tmp_path,
                models_dir=tmp_path,
                status=status,
                cancel=cancel,
                target=write_forever,
            )
        except logic.NoiseError as error:
            failures.append(error)

    thread = threading.Thread(target=work)
    thread.start()
    deadline = time.monotonic() + 30
    while not status.fraction and time.monotonic() < deadline:
        time.sleep(0.05)
    assert (tmp_path / "tratado.f32").exists()
    cancel.set()
    thread.join(20)
    assert [type(error) for error in failures] == [logic.Cancelled]
    # No Windows, só some se o processo que o mantinha aberto terminou.
    assert os.listdir(tmp_path) == ["original.f32"]


def test_missing_model_says_what_to_do_and_downloads_nothing(monkeypatch, tmp_path):
    monkeypatch.setattr(logic.model, "download", lambda *_args: pytest.fail("baixou"))
    audio = raw(tmp_path, np.zeros((10, 1)))
    with pytest.raises(logic.NoiseError, match="Baixe-o ou use o método rápido"):
        logic.clean(audio, tmp_path, models_dir=tmp_path / "vazia")


def test_models_folder(monkeypatch, tmp_path):
    env = {"LOCALAPPDATA": str(tmp_path)}
    app = tmp_path / "Featherbox" / "models" / "reduzir_ruido"
    own = tmp_path / "reduzir_ruido" / "modelos"
    assert logic.default_models_dir(env) == own
    app.mkdir(parents=True)
    assert logic.default_models_dir(env) == app
    monkeypatch.setattr(logic.model, "locate", lambda folder: folder == own or None)
    assert logic.default_models_dir(env) == own


# -- mistura --
@pytest.fixture
def pair(tmp_path):
    """Original e tratado, mais longos que um bloco de leitura."""
    random = np.random.default_rng(5)
    before, after = random.uniform(-1, 1, (2, logic._BLOCK + 1_001, 2)).astype(np.float32)
    return raw(tmp_path, before), raw(tmp_path, after, "tratado.f32").path, before, after


@pytest.mark.parametrize("strength", [0, 50, 75, 100])
def test_strength_mixes_sample_by_sample(pair, tmp_path, strength):
    audio, treated, before, after = pair
    with logic._mixed_file(audio, treated, strength, lambda _value: None, None) as path:
        mixed = np.fromfile(path, "<f4").reshape(-1, 2)
    expected = {0: before, 50: (before + after) / 2, 75: before / 4 + after * 3 / 4, 100: after}
    if strength in (0, 100):
        np.testing.assert_array_equal(mixed, expected[strength])
    np.testing.assert_allclose(mixed, expected[strength], atol=1e-6)
    assert sorted(os.listdir(tmp_path)) == ["original.f32", "tratado.f32"]


def test_cancel_during_the_mix(pair, tmp_path):
    cancel = threading.Event()
    with pytest.raises(logic.Cancelled):
        with logic._mixed_file(*pair[:2], 50, lambda _value: cancel.set(), cancel):
            pytest.fail("continuou")
    assert sorted(os.listdir(tmp_path)) == ["original.f32", "tratado.f32"]


def test_sample_to_listen(pair, tmp_path):
    audio, treated, before, _ = pair
    path = logic.mix_sample(audio, treated, 0, 1, 2, tmp_path / "ouvir.wav")
    with wave.open(str(path)) as file:
        assert file.getparams()[:4] == (2, 2, 48_000, 96_000)
        heard = np.frombuffer(file.readframes(96_000), "<i2").reshape(-1, 2) / 32_767
    np.testing.assert_allclose(heard, before[48_000 : 48_000 * 3], atol=2e-5)
    with pytest.raises(logic.NoiseError, match="depois do final"):
        logic.mix_sample(audio, treated, 0, 11, 2, path)


def test_sample_is_short_and_fits_two_speakers(tmp_path):
    audio = raw(tmp_path, np.zeros((48_000 * 31, 6)))
    path = logic.mix_sample(audio, audio.path, 100, 0, 999, tmp_path / "ouvir.wav")
    with wave.open(str(path)) as file:
        assert (file.getnchannels(), file.getnframes()) == (1, 48_000 * 30)


@pytest.mark.parametrize("strength", [-1, 101, float("nan")])
def test_strength_out_of_range(pair, tmp_path, strength):
    with pytest.raises(logic.NoiseError, match="0 a 100"):
        logic.mix_sample(*pair[:2], strength, 0, 1, tmp_path / "ouvir.wav")


# -- conferência do resultado --
def saved(name: str, duration: float, *streams):
    audio = logic.Audio(Path("original.f32"), 2, 60 * 48_000, track(start=0.5), None)
    original = info(name, "mp4", *([track("video")] if name == "a.mp4" else []), audio.stream)
    audio = replace(audio, info=original)
    logic._check(audio, info("b", "mp4", *streams, duration=duration))


def test_good_results_pass():
    saved("a.mp4", 60.02, track("video"), track(start=0.479))
    saved("a.mp4", 60, track("video", start=1.4), track(start=1.9))
    saved("a.mp3", 60.04, track())


@pytest.mark.parametrize(
    "name, duration, streams, reason",
    [
        ("a.mp4", 60, (track("video"), track(start=0.56)), "sincronia"),
        ("a.mp4", 60, (track("video"), track(start=0.44)), "sincronia"),
        ("a.mp4", 60, (track("video"), track(start=0.5, channels=1)), "canais"),
        ("a.mp4", 60, (track(start=0.5),), "sem o vídeo"),
        ("a.mp4", 59, (track("video"), track(start=0.5)), "duração"),
        ("a.mp3", 59.8, (track(),), "duração"),
        ("a.mp3", 60.2, (track(),), "duração"),
    ],
)
def test_bad_results_are_refused(name, duration, streams, reason):
    with pytest.raises(logic.NoiseError, match=reason):
        saved(name, duration, *streams)


# -- alvos do processo separado ----------------------------------------------
def halve(messages, task):
    sound = np.fromfile(task["source"], "<f4")
    (sound / 2).tofile(task["destination"])
    messages.put(("progress", 0.5))
    messages.put(("done", None))


def shorten(messages, task):
    task["destination"].write_bytes(b"1234")
    messages.put(("done", None))


def fail(messages, _task):
    messages.put(("error", "motivo claro"))


def write_forever(messages, task):
    with task["destination"].open("wb") as file:
        messages.put(("progress", 0.1))
        while True:
            file.write(b"0")
            time.sleep(0.01)
