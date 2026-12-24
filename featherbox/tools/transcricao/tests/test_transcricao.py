"""Testes sem modelo e sem rede externa. Os que precisam de numpy ou ffmpeg são pulados sem eles.

Teste com o modelo real (opcional): defina FEATHERBOX_TEST_WHISPER_MODEL com a pasta do modelo e
FEATHERBOX_TEST_WHISPER_AUDIO com um arquivo de fala.
"""

import asyncio
import hashlib
import io
import os
import subprocess
import sys
import threading
import tracemalloc
import wave
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from featherbox.tools.transcricao import audio, cuda, logic, model, system

FFMPEG = system.find_program("ffmpeg")
needs_ffmpeg = pytest.mark.skipif(not FFMPEG, reason="ffmpeg não instalado")


# -- formatos e ambiente ------------------------------------------------------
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


def test_device_choice():
    gpu = system.parse_gpu("NVIDIA GeForce X, 8188, 7000\n")
    assert gpu == system.Gpu("NVIDIA GeForce X", 8188, 7000)
    assert system.parse_gpu("NVIDIA-SMI falhou") is None
    assert system.choose_device("auto", gpu, True).compute_type == "float16"
    tight = system.Gpu("X", 8188, 4000)
    assert system.choose_device("auto", tight, True).compute_type == "int8_float16"
    assert system.choose_device("auto", system.Gpu("X", 4096, 900), True).device == "cpu"
    without = system.choose_device("auto", gpu, False)
    assert without.device == "cpu" and "opcionais" in without.note
    assert system.choose_device("cpu", gpu, True).device == "cpu"
    with pytest.raises(system.DeviceError):
        system.choose_device("cuda", None, True)


def test_find_program_uses_winget_links(tmp_path):
    link = tmp_path / "Microsoft" / "WinGet" / "Links" / "ffmpeg.exe"
    link.parent.mkdir(parents=True)
    link.write_bytes(b"x")
    assert system.find_program("ffmpeg", {"PATH": "", "LOCALAPPDATA": str(tmp_path)}) == str(link)
    assert system.find_program("ffmpeg", {"PATH": ""}) is None


def test_find_program_ignores_current_folder(tmp_path, monkeypatch):
    """Um .exe deixado na pasta atual não pode ser executado no lugar do programa instalado."""
    (tmp_path / "ffmpeg.exe").write_bytes(b"x")  # nunca é executado
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)
    empty = tmp_path / "vazia"
    empty.mkdir()
    assert system.find_program("ffmpeg", {"PATH": str(empty)}) is None
    assert system.find_program("ffmpeg", {"PATH": f".{os.pathsep}{empty}"}) is None
    installed = tmp_path / "instalado"
    installed.mkdir()
    (installed / "ffmpeg.exe").write_bytes(b"x")
    found = system.find_program("ffmpeg", {"PATH": f"{empty}{os.pathsep}{installed}"})
    assert found and Path(found).is_absolute() and Path(found).parent == installed


# -- modelo -------------------------------------------------------------------
CONTENT = {"config.json": b"{}", "model.bin": bytes(range(256)) * 12000}
FILES = tuple(
    model.ModelFile(name, len(data), hashlib.sha256(data).hexdigest())
    for name, data in CONTENT.items()
)


@pytest.fixture
def mirror():
    ranges: list[str] = []
    served = dict(CONTENT)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            data = served.get(self.path.rsplit("/", 1)[-1])
            if data is None:
                self.send_error(404)
                return
            wanted = self.headers.get("Range")
            start = int(wanted.split("=")[1].rstrip("-")) if wanted else 0
            ranges.append(wanted or "")
            self.send_response(206 if wanted else 200)
            self.send_header("Content-Length", str(len(data) - start))
            self.end_headers()
            self.wfile.write(data[start:])

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield SimpleNamespace(
        url=f"http://127.0.0.1:{server.server_address[1]}", ranges=ranges, served=served
    )
    server.shutdown()
    server.server_close()


def test_download_resumes_and_verifies(tmp_path, mirror):
    folder = tmp_path / "m"
    folder.mkdir()
    (folder / "model.bin.part").write_bytes(CONTENT["model.bin"][:1000])
    progress = model.Progress()
    model.download(folder, progress, threading.Event(), files=FILES, base_url=mirror.url)
    assert model.is_complete(folder, FILES)
    assert (folder / "model.bin").read_bytes() == CONTENT["model.bin"]
    assert "bytes=1000-" in mirror.ranges
    assert progress.fraction == 1.0
    assert not list(folder.glob("*.part"))


def test_download_rejects_corrupted_file(tmp_path, mirror):
    mirror.served["model.bin"] = b"\0" * len(CONTENT["model.bin"])
    with pytest.raises(model.ModelError, match="SHA-256"):
        model.download(
            tmp_path / "m", model.Progress(), threading.Event(), files=FILES, base_url=mirror.url
        )
    assert not (tmp_path / "m" / "model.bin").exists()
    assert not list((tmp_path / "m").glob("*.part"))


def test_download_errors(tmp_path, mirror, monkeypatch):
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(model.DownloadCancelled):
        model.download(tmp_path / "a", model.Progress(), cancel, files=FILES, base_url=mirror.url)
    with pytest.raises(model.ModelError, match="conexão"):
        model.download(
            tmp_path / "b",
            model.Progress(),
            threading.Event(),
            files=FILES,
            base_url="http://127.0.0.1:9",
        )
    monkeypatch.setattr(model.shutil, "disk_usage", lambda _: SimpleNamespace(free=10))
    with pytest.raises(model.ModelError, match="Espaço"):
        model.download(
            tmp_path / "c", model.Progress(), threading.Event(), files=FILES, base_url=mirror.url
        )


def test_manifest_is_well_formed():
    assert all(len(f.sha256) == 64 and int(f.sha256, 16) >= 0 for f in model.FILES)
    assert 2.8e9 < model.total_size() < 3.3e9


def test_locate_prefers_app_copy_then_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(model, "is_complete", lambda folder: (folder / "ok").is_file())
    env = {"HF_HUB_CACHE": str(tmp_path / "hub")}
    assert model.locate(tmp_path / "models", env) is None
    cached = model.huggingface_snapshot(env)
    cached.mkdir(parents=True)
    (cached / "ok").touch()
    assert model.locate(tmp_path / "models", env) == (cached, "cache")
    own = tmp_path / "models" / model.FOLDER
    own.mkdir(parents=True)
    (own / "ok").touch()
    assert model.locate(tmp_path / "models", env) == (own, "app")
    model.remove(tmp_path / "models")
    assert not own.exists() and cached.exists()


# -- bibliotecas NVIDIA opcionais ----------------------------------------------
def _fake_wheel(names) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in names:
            archive.writestr(name, name.encode())
    return buffer.getvalue()


def test_nvidia_libraries_are_not_a_dependency():
    folder = Path(__file__).resolve().parents[1]
    lines = (folder / "requirements.txt").read_text("utf-8").splitlines()
    assert not any(line.startswith("nvidia") for line in lines)
    assert len(cuda.WHEEL.sha256) == 64 and cuda.URL.endswith(cuda.WHEEL.name)


def test_install_gpu_libraries(tmp_path, mirror):
    data = _fake_wheel(
        [f"nvidia/cublas/bin/{n}" for n in (*cuda.LIBRARIES, "nvblas64_12.dll")]
        + ["x.dist-info/License.txt", "../fora.dll"]
    )
    wheel = model.ModelFile("p.whl", len(data), hashlib.sha256(data).hexdigest())
    mirror.served["p.whl"] = data
    models = tmp_path / "models"
    assert not cuda.is_installed(models)
    cuda.install(
        cuda.folder(models),
        model.Progress(),
        threading.Event(),
        url=f"{mirror.url}/p.whl",
        wheel=wheel,
    )
    assert cuda.is_installed(models)
    assert sorted(f.name for f in cuda.folder(models).iterdir()) == ["License.txt", *cuda.LIBRARIES]
    assert not (models / "fora.dll").exists()
    assert system.has_cuda_libraries((cuda.folder(models),), env={"PATH": ""})
    cuda.remove(models)
    assert not cuda.folder(models).exists()


def test_install_gpu_libraries_rejects_wrong_package(tmp_path, mirror):
    data = _fake_wheel(["outro.txt"])
    wheel = model.ModelFile("p.whl", len(data), hashlib.sha256(data).hexdigest())
    mirror.served["p.whl"] = data
    with pytest.raises(model.ModelError, match="não contém"):
        cuda.install(
            tmp_path / "c",
            model.Progress(),
            threading.Event(),
            url=f"{mirror.url}/p.whl",
            wheel=wheel,
        )


# -- motor ---------------------------------------------------------------------
class FakeTokenizer:
    SPECIAL = {
        "<|endoftext|>": 900,
        "<|startoftranscript|>": 901,
        "<|pt|>": 902,
        "<|en|>": 903,
        "<|transcribe|>": 904,
        "<|translate|>": 905,
        "<|startofprev|>": 906,
        "<|notimestamps|>": 999,
    }

    def token_to_id(self, token):
        return self.SPECIAL.get(token)

    def decode(self, ids):
        return " ".join(f"p{i}" for i in ids)


def at(seconds):
    return 1000 + round(seconds / 0.02)


class FakeModel:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = []

    def detect_language(self, features):
        return [[("<|pt|>", 0.9), ("<|en|>", 0.1)]]

    def generate(self, features, prompts, **options):
        self.calls.append((prompts[0], options))
        tokens, score = self.outputs.pop(0)
        return [SimpleNamespace(sequences_ids=[tokens], scores=[score], no_speech_prob=0.01)]


def test_split_segments():
    engine = pytest.importorskip("featherbox.tools.transcricao.engine")
    window = 30 * 16000
    # Dois trechos fechados e um terceiro cortado: a próxima janela começa em 12 s.
    tokens = [at(0), 1, 2, at(5), at(6), 3, at(12), at(12), 4]
    pieces, advance = engine.split_segments(tokens, 1000, window)
    assert pieces == [(0.0, 5.0, [1, 2]), (6.0, 12.0, [3])]
    assert advance == 12 * 16000
    pieces, advance = engine.split_segments([at(0), 1, at(4)], 1000, window)
    assert pieces == [(0.0, 4.0, [1])] and advance == window
    pieces, _ = engine.split_segments([1, 2], 1000, window)
    assert pieces == [(0.0, 30.0, [1, 2])]


def test_transcriber_skips_silence_and_retries():
    engine = pytest.importorskip("featherbox.tools.transcricao.engine")
    np = pytest.importorskip("numpy")
    tone = 0.2 * np.sin(np.arange(4 * 16000) / 8).astype(np.float32)
    samples = np.concatenate([np.zeros(10 * 16000, np.float32), tone])
    fake = FakeModel([([at(0), 1, at(2)], -3.0), ([at(0), 7, at(4)], -0.2)])
    transcriber = engine.Transcriber(fake, FakeTokenizer())
    fractions = []
    segments, language = transcriber.transcribe(samples, on_progress=fractions.append)
    assert language == "pt"
    assert [s.text for s in segments] == ["p7"]
    assert 9.5 < segments[0].start < 10.0  # os 10 s de silêncio foram pulados
    assert fake.calls[0][1]["beam_size"] == 5
    assert fake.calls[1][1]["sampling_temperature"] == 0.2  # baixa confiança: nova tentativa
    assert fake.calls[0][0] == [901, 902, 904]
    assert fractions[-1] == 1.0
    assert transcriber.transcribe(np.zeros(16000, np.float32), language="pt") == ([], "pt")


def test_features_shape():
    engine = pytest.importorskip("featherbox.tools.transcricao.engine")
    np = pytest.importorskip("numpy")
    filters = engine.mel_filters(128)
    assert filters.shape == (128, 201) and (filters >= 0).all() and filters.any(axis=1).all()
    spec = engine.log_mel(np.random.default_rng(0).normal(0, 0.1, 8000).astype(np.float32), filters)
    assert spec.shape == (128, 3000) and np.isfinite(spec).all()


# -- processo separado ---------------------------------------------------------
def fake_worker(queue, options):
    queue.put(("stage", "Transcrevendo…"))
    queue.put(("progress", 0.5))
    queue.put(("segment", (0.0, 1.0, "olá")))
    queue.put(
        (
            "done",
            {
                "segments": [(0.0, 1.0, "olá")],
                "language": "pt",
                "duration": 1.0,
                "device": options["device"],
            },
        )
    )


def slow_worker(queue, options):
    import time

    time.sleep(60)


def dying_worker(queue, options):
    os._exit(3)


def _run(target, **kwargs):
    return logic.transcribe(Path("a.wav"), Path("m"), ffmpeg="ffmpeg", target=target, **kwargs)


def test_process_returns_result():
    status = logic.Status()
    result = _run(fake_worker, status=status)
    assert result.segments == [(0.0, 1.0, "olá")]
    assert status.fraction == 0.5 and status.segments


def test_process_cancel_and_crash():
    cancel = threading.Event()
    threading.Timer(1.0, cancel.set).start()
    with pytest.raises(logic.Cancelled):
        _run(slow_worker, cancel=cancel)
    with pytest.raises(logic.TranscriptionError, match="código 3"):
        _run(dying_worker)


@needs_ffmpeg
def test_real_worker_reports_bad_audio(tmp_path):
    pytest.importorskip("numpy")
    broken = tmp_path / "quebrado.mp3"
    broken.write_bytes(b"isto nao e audio")
    with pytest.raises(logic.TranscriptionError, match="ffmpeg"):
        logic.transcribe(broken, tmp_path, ffmpeg=FFMPEG)


def _write_wav(path: Path, seconds: float = 1.0):
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(8000)
        out.writeframes(b"\x10\x00" * int(8000 * seconds))


@needs_ffmpeg
def test_decode(tmp_path):
    pytest.importorskip("numpy")
    source = tmp_path / "á é.wav"
    _write_wav(source)
    assert len(audio.decode(FFMPEG, source)) == pytest.approx(16000, abs=100)
    video = tmp_path / "mudo.mp4"
    subprocess.run(
        [FFMPEG, "-loglevel", "error", "-f", "lavfi", "-i", "color=d=1:s=64x64", str(video)],
        check=True,
    )
    with pytest.raises(audio.AudioError, match="faixa de áudio"):
        audio.decode(FFMPEG, video)
    with pytest.raises(audio.AudioError):
        audio.decode(FFMPEG, tmp_path / "nao-existe.wav")


# O que se grava de costume em cada extensão; as que faltam usam o padrão do ffmpeg.
RECORDED = {
    "amr": "-c:a libopencore_amrnb -ar 8000 -b:a 12.2k",
    "flv": "-ar 44100",
    "m4v": "-f mp4",
    "3gp": "-c:a aac",
}


@needs_ffmpeg
@pytest.mark.parametrize("ext", audio.EXTENSIONS)
def test_every_extension_is_decoded(tmp_path, ext):
    pytest.importorskip("numpy")
    source = tmp_path / f"fala.{ext}"
    tone = ["-f", "lavfi", "-i", "sine=duration=1", *RECORDED.get(ext, "").split()]
    subprocess.run([FFMPEG, "-loglevel", "error", *tone, str(source)], check=True)
    assert len(audio.decode(FFMPEG, source)) == pytest.approx(16000, abs=3000)


@needs_ffmpeg
def test_long_audio_is_never_held_twice_in_memory(tmp_path, monkeypatch):
    """Duas horas de áudio são 460 MB; guardadas em três cópias, passavam de 1,4 GB."""
    np = pytest.importorskip("numpy")

    count = 6_000_000  # 24 MB
    monkeypatch.setattr(audio, "_PART", 1024 * 1024)
    edge = audio._PART // 4  # a primeira amostra da segunda parte
    code = (
        "import array, sys\n"
        f"data = array.array('f', [0.25]) * {count}\n"
        f"data[0], data[{edge - 1}], data[{edge}], data[-1] = "
        "float('nan'), float('inf'), float('nan'), 0.5\n"
        "sys.stdout.buffer.write(data.tobytes() + b'xyz')\n"  # sobra de uma amostra incompleta
    )
    monkeypatch.setattr(audio, "command", lambda ffmpeg, source: [sys.executable, "-c", code])
    source = tmp_path / "a.wav"
    source.write_bytes(b"x")
    tracemalloc.start()
    try:
        samples = audio.decode("ffmpeg", source)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert samples.dtype == np.float32 and len(samples) == count
    assert samples[0] == 0 and samples[edge] == 0 and np.isfinite(samples[edge - 1])
    assert samples[1] == 0.25 and samples[-1] == 0.5 and np.isfinite(samples).all()
    # O vetor final e a saída ainda não copiada: duas vezes o tamanho, no máximo. Eram três.
    assert peak < 2.5 * samples.nbytes


def test_empty_output_is_not_audio(tmp_path, monkeypatch):
    pytest.importorskip("numpy")

    monkeypatch.setattr(audio, "command", lambda ffmpeg, source: [sys.executable, "-c", "pass"])
    source = tmp_path / "a.wav"
    source.write_bytes(b"x")
    with pytest.raises(audio.AudioError, match="não tem áudio"):
        audio.decode("ffmpeg", source)


def test_decode_opens_only_the_chosen_file(tmp_path):
    pytest.importorskip("numpy")
    tone = ["-f", "lavfi", "-i", "sine=duration=1", "-c:a", "aac"]
    subprocess.run([FFMPEG, "-loglevel", "error", *tone, str(tmp_path / "outro.ts")], check=True)
    source = tmp_path / "reuniao.mp4"
    source.write_text("ffconcat version 1.0\nfile outro.ts\n", "utf-8", newline="\n")
    with pytest.raises(audio.AudioError, match="corrompido"):
        audio.decode(FFMPEG, source)


# -- tela ------------------------------------------------------------------------
@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    loop.close()
    asyncio.set_event_loop(None)


def _finish(loop, task):
    loop.run_until_complete(asyncio.wait([task], timeout=60))
    loop.run_until_complete(asyncio.sleep(0))


def test_page_without_model(qtbot, tool_context, tmp_path, monkeypatch):
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "vazio"))
    ctx = tool_context("transcricao")
    page = ctx.app.registry.page_class("transcricao")(ctx)
    qtbot.addWidget(page)
    assert "ainda não baixado" in page.model_status.text()
    page.apply_params({"idioma": "pt", "formato": "srt", "tarefa": "traduzir", "x": 1})
    assert page.language.currentData() == "pt"
    assert page.format.currentData() == "srt"
    assert not page.run_button.isEnabled()
    page.start()
    assert "Baixe o modelo" in page.status.text()


def test_page_transcribes_and_saves(qtbot, tool_context, tmp_path, monkeypatch, loop):
    from featherbox.tools.transcricao import ui
    from featherbox.ui import dialogs

    monkeypatch.setattr(ui.model, "locate", lambda *a: (tmp_path, "app"))
    monkeypatch.setattr(ui.system, "find_program", lambda name: "ffmpeg")
    monkeypatch.setattr(ui.system, "detect_gpu", lambda: None)
    ctx = tool_context("transcricao")
    page = ctx.app.registry.page_class("transcricao")(ctx)
    qtbot.addWidget(page)

    original = logic.transcribe
    monkeypatch.setattr(
        ui.logic, "transcribe", lambda *a, **k: original(*a, **{**k, "target": fake_worker})
    )
    source = tmp_path / "reunião.wav"
    source.write_bytes(b"x")
    page.set_source(source)
    page.start()
    _finish(loop, page.task or asyncio.all_tasks(loop).pop())
    assert "olá" in page.preview.toPlainText()
    assert ctx.app.trash.count_pending() == 1
    page.format.setCurrentIndex(page.format.findData("srt"))
    assert ctx.app.trash.count_pending() == 1  # o formato anterior foi substituído
    assert page.save_button.artifact.name == "reunião.srt"
    target = tmp_path / "saida" / "r.srt"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    assert page.save_button.save() == target
    assert "-->" in target.read_text("utf-8")
    assert not ctx.app.hub.signals


def test_page_shows_worker_error(qtbot, tool_context, tmp_path, monkeypatch, loop):
    from featherbox.tools.transcricao import ui

    monkeypatch.setattr(ui.model, "locate", lambda *a: (tmp_path, "app"))
    monkeypatch.setattr(ui.system, "find_program", lambda name: "ffmpeg")
    monkeypatch.setattr(ui.system, "detect_gpu", lambda: None)

    def broken(*a, **k):
        raise logic.TranscriptionError("falhou de propósito")

    monkeypatch.setattr(ui.logic, "transcribe", broken)
    ctx = tool_context("transcricao")
    page = ctx.app.registry.page_class("transcricao")(ctx)
    qtbot.addWidget(page)
    source = tmp_path / "a.wav"
    source.write_bytes(b"x")
    page.set_source(source)
    page.start()
    _finish(loop, page.task)
    assert "de propósito" in page.status.text()
    assert page.run_button.isEnabled() and ctx.app.trash.count_pending() == 0


def test_gpu_libraries_only_install_after_confirmation(
    qtbot, tool_context, tmp_path, monkeypatch, loop
):
    from featherbox.tools.transcricao import ui

    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "vazio"))
    ctx = tool_context("transcricao")
    page = ctx.app.registry.page_class("transcricao")(ctx)
    qtbot.addWidget(page)
    page._show_environment(("ffmpeg", system.Gpu("GPU de teste", 8000, 7000), False, 10**12))
    assert not page.gpu_card.isHidden() and not page.install_gpu_button.isHidden()
    installed = []
    monkeypatch.setattr(ui.cuda, "install", lambda *a: installed.append(a))
    monkeypatch.setattr(ui.dialogs, "confirm", lambda *a: False)
    page.install_gpu()
    assert page.download_task is None and not installed
    monkeypatch.setattr(ui.dialogs, "confirm", lambda *a: "proprietário" in a[2])
    monkeypatch.setattr(ui.system, "detect_gpu", lambda: None)
    page.install_gpu()
    _finish(loop, page.download_task)
    assert len(installed) == 1
    assert "instaladas" in page.gpu_message.text()
    for task in asyncio.all_tasks(loop):  # nova verificação do computador
        _finish(loop, task)


def test_opening_the_page_does_not_import_heavy_libraries():
    code = (
        "import sys; import featherbox.tools.transcricao.ui; "
        "print([m for m in ('numpy','ctranslate2','tokenizers','httpx') if m in sys.modules])"
    )
    import sys

    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[4],
    )
    assert result.stdout.strip() == "[]", result.stderr


@pytest.mark.skipif(
    not os.environ.get("FEATHERBOX_TEST_WHISPER_MODEL"), reason="modelo real não informado"
)
def test_real_model():
    folder = Path(os.environ["FEATHERBOX_TEST_WHISPER_MODEL"])
    source = Path(os.environ["FEATHERBOX_TEST_WHISPER_AUDIO"])
    device = system.choose_device("auto", system.detect_gpu(), system.has_cuda_libraries())
    result = logic.transcribe(
        source,
        folder,
        ffmpeg=FFMPEG,
        device=device.device,
        compute_type=device.compute_type,
        cpu_fallback=True,
    )
    assert result.segments and result.language
    print(result.device, result.language, logic.to_text(result.segments))
