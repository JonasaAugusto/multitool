"""Complemento da placa de vídeo: instalação, conferência e volta ao processador.

O pacote de mentira segue o formato do real. Os testes com o pacote real e uma placa de verdade só
rodam com FEATHERBOX_TESTE_GPU: a pasta de um complemento já instalado.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import threading
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from featherbox_kit import gpu
from featherbox_kit.download import DownloadCancelled, ModelError, ModelFile, Progress
from featherbox_kit.processes import ProcessCancelled, ProcessError, run_process

CONTENT = {"onnxruntime/__init__.py": b"nome = 'falso'\n", "onnxruntime/capi/a.dll": b"MZ" * 900}
REAL = os.environ.get("FEATHERBOX_TESTE_GPU")


def model_file(name, data):
    return ModelFile(name, len(data), hashlib.sha256(data).hexdigest())


def wheel(content):
    import io

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in {**content, "../fora.txt": b"x", "onnxruntime/extra.py": b"x"}.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def passes(queue, _where):
    queue.put(("done", None))


def fails(queue, _where):
    queue.put(("error", "sem placa"))


def falls(_queue, _where):
    os._exit(3)


@pytest.fixture
def scene(tmp_path, monkeypatch):
    state = SimpleNamespace(data=wheel(CONTENT), downloads=0)

    def fetch(folder, sources, progress, cancel):
        state.downloads += 1
        folder.mkdir(parents=True, exist_ok=True)
        (folder / sources[0][1].name).write_bytes(state.data)
        return folder

    monkeypatch.setattr(gpu, "fetch", fetch)
    monkeypatch.setattr(gpu, "WHEEL", model_file("pacote.whl", state.data))
    monkeypatch.setattr(gpu, "FILES", tuple(model_file(n, d) for n, d in CONTENT.items()))
    monkeypatch.setattr(gpu, "unsupported", lambda: "")
    monkeypatch.setattr(gpu.time, "sleep", lambda _seconds: None)
    state.root = tmp_path / "app"
    state.models = state.root / "models" / "ferramenta"
    state.where = state.root / "models" / gpu.FOLDER

    def install(test=passes, cancel=None):
        return gpu.install(state.models, Progress(), cancel or threading.Event(), test=test)

    state.install = install
    state.disk = lambda: {
        p.relative_to(state.root).as_posix() for p in state.root.rglob("*") if p.is_file()
    }
    return state


# -- o pacote ------------------------------------------------------------------
def test_official_package_is_pinned():
    assert gpu.URL.startswith("https://files.pythonhosted.org/packages/")
    assert gpu.URL.endswith("/" + gpu.WHEEL.name) and gpu.VERSION in gpu.WHEEL.name
    names = {file.name for file in gpu.FILES}
    assert {"onnxruntime/LICENSE", "onnxruntime/capi/DirectML.dll"} <= names
    assert "onnxruntime/ThirdPartyNotices.txt" in names


def test_notice_tells_the_telemetry_and_the_license():
    for text in ("Microsoft", "coletar", "enviá-las", "proprietário", gpu.LICENSE_PAGE, "removê"):
        assert text in gpu.NOTICE


def test_import_does_not_load_the_heavy_packages():
    code = (
        "import sys, featherbox_kit.gpu\n"
        "assert not {'onnxruntime', 'numpy', 'httpx'} & set(sys.modules)"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=60)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")


@pytest.mark.parametrize(
    ("system", "machine", "version", "text"),
    [
        ("win32", "AMD64", (3, 12, 1), ""),
        ("win32", "ARM64", (3, 12, 1), "64 bits"),
        ("linux", "x86_64", (3, 12, 1), "Windows"),
        ("win32", "AMD64", (3, 13, 0), "Python 3.12"),
    ],
)
def test_unsupported_computers(monkeypatch, system, machine, version, text):
    fake = SimpleNamespace(platform=system, version_info=version)
    monkeypatch.setattr(gpu, "sys", fake)
    monkeypatch.setattr(gpu.platform, "machine", lambda: machine)
    found = gpu.unsupported()
    assert text in found and bool(found) == bool(text)


# -- pasta ---------------------------------------------------------------------
def test_folder_is_shared_inside_the_app_and_private_outside(scene, tmp_path):
    models = scene.root / "models"
    assert gpu.folder(models / "a") == gpu.folder(models / "b") == scene.where
    env = {"LOCALAPPDATA": str(tmp_path / "local")}
    alone = tmp_path / "local" / "a" / "modelos"
    assert gpu.folder(alone, env) == alone / gpu.FOLDER
    installed = tmp_path / "local" / "Featherbox" / "models" / gpu.FOLDER
    for name, data in CONTENT.items():
        (installed / name).parent.mkdir(parents=True, exist_ok=True)
        (installed / name).write_bytes(data)
    assert gpu.folder(alone, env) == installed


# -- instalação ----------------------------------------------------------------
def test_installs_only_the_expected_files(scene):
    assert gpu.locate(scene.models) is None and gpu.bytes_on_disk(scene.models) == 0
    assert scene.install() == scene.where == gpu.locate(scene.models)
    assert scene.disk() == {f"models/{gpu.FOLDER}/{name}" for name in CONTENT}
    assert gpu.bytes_on_disk(scene.models) == sum(map(len, CONTENT.values()))
    scene.install()
    assert scene.downloads == 1  # já instalado e íntegro: nada é baixado


@pytest.mark.parametrize("test", [fails, falls])
def test_card_that_fails_the_test_leaves_nothing(scene, test):
    with pytest.raises(ModelError, match="não passou no teste"):
        scene.install(test)
    assert not scene.disk() and gpu.locate(scene.models) is None


def test_altered_installation_is_replaced(scene):
    scene.install()
    (scene.where / "onnxruntime/capi/a.dll").write_bytes(b"XX" * 900)
    scene.install()
    assert scene.downloads == 2 and not gpu._damaged(scene.where)


def test_package_with_other_content_is_refused(scene):
    scene.data = wheel({**CONTENT, "onnxruntime/capi/a.dll": b"XX" * 900})
    with pytest.raises(ModelError, match="conteúdo esperado"):
        scene.install()
    assert not scene.disk()


@pytest.mark.parametrize("data", [b"nada", None])
def test_broken_package_is_refused(scene, data):
    scene.data = data or wheel({"onnxruntime/__init__.py": CONTENT["onnxruntime/__init__.py"]})
    with pytest.raises(ModelError, match="conteúdo esperado"):
        scene.install()
    assert not scene.disk()


def test_cancel_keeps_the_download(scene):
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(DownloadCancelled):
        scene.install(cancel=cancel)
    assert gpu.locate(scene.models) is None
    assert gpu.bytes_on_disk(scene.models) == gpu.WHEEL.size


def test_two_installations_at_once(scene):
    with gpu._installing, pytest.raises(ModelError, match="outra ferramenta"):
        scene.install()
    scene.install()


def test_disk_error_is_explained(scene, monkeypatch):
    def denied(_source, _target):
        raise PermissionError(13, "Acesso negado")

    monkeypatch.setattr(gpu, "_move", denied)
    with pytest.raises(ModelError, match="Acesso negado"):
        scene.install()


def test_move_waits_for_the_antivirus(tmp_path, monkeypatch):
    waits = []
    monkeypatch.setattr(gpu.time, "sleep", waits.append)

    class Busy:
        def replace(self, _target):
            if len(waits) < 2:
                raise PermissionError

    gpu._move(Busy(), tmp_path)
    assert len(waits) == 2


def test_remove(scene):
    scene.install()
    gpu.remove(scene.models)
    assert not scene.disk() and gpu.bytes_on_disk(scene.models) == 0
    gpu.remove(scene.models)


@pytest.mark.skipif(sys.platform != "win32", reason="só o Windows trava arquivo em uso")
def test_remove_in_use_keeps_it_whole(scene):
    scene.install()
    with (scene.where / "onnxruntime/capi/a.dll").open("rb"), pytest.raises(OSError):
        gpu.remove(scene.models)
    assert gpu.locate(scene.models) and not gpu._damaged(scene.where)


# -- no processo separado --------------------------------------------------------
@pytest.mark.parametrize("change", ["a mais", "alterado", "faltando", "cache"])
def test_changed_folder_is_never_loaded(scene, monkeypatch, change):
    scene.install()
    target = {
        "a mais": "numpy.py",
        "alterado": "onnxruntime/__init__.py",
        "faltando": "onnxruntime/__init__.py",
        "cache": "onnxruntime/__pycache__/__init__.cpython-312.pyc",
    }[change]
    path = scene.where / target
    path.parent.mkdir(exist_ok=True)
    path.unlink() if change == "faltando" else path.write_bytes(b"outro = 'fals'\n")
    monkeypatch.delitem(sys.modules, "onnxruntime", raising=False)
    before = list(sys.path)
    with pytest.raises(gpu.GpuError, match="incompleto ou foi alterado"):
        gpu.activate(scene.where)
    assert sys.path == before


def test_common_runtime_already_loaded(scene, monkeypatch):
    scene.install()
    monkeypatch.setitem(sys.modules, "onnxruntime", SimpleNamespace())
    with pytest.raises(gpu.GpuError, match="já está em uso"):
        gpu.activate(scene.where)


class FakeRuntime:
    """No lugar do onnxruntime do complemento."""

    ExecutionMode = SimpleNamespace(ORT_SEQUENTIAL="sequencial")
    SessionOptions = SimpleNamespace

    def __init__(self, used="DmlExecutionProvider", error=None):
        self.used, self.error, self.telemetry = used, error, True

    def disable_telemetry_events(self):
        self.telemetry = False

    def InferenceSession(self, source, **options):  # noqa: N802
        if self.error:
            raise self.error
        self.source, self.options = source, options
        return SimpleNamespace(get_providers=lambda: [self.used, "CPUExecutionProvider"])


@pytest.fixture
def runtime(monkeypatch):
    def put(**options):
        fake = FakeRuntime(**options)
        monkeypatch.setitem(sys.modules, "onnxruntime", fake)
        monkeypatch.setattr(gpu, "activate", lambda where: None)
        return fake

    return put


def test_session_follows_the_rules_of_directml(runtime):
    fake = runtime()
    gpu.open_session(Path("complemento"), Path("m.onnx"))
    options = fake.options["sess_options"]
    assert not fake.telemetry and fake.source == "m.onnx"
    assert options.enable_mem_pattern is False and options.execution_mode == "sequencial"
    assert fake.options["enable_fallback"] == 0
    assert fake.options["providers"][0][0] == "DmlExecutionProvider"


def test_cpu_in_silence_is_an_error(runtime):
    runtime(used="CPUExecutionProvider")
    with pytest.raises(gpu.GpuError, match="não foi usada"):
        gpu.open_session(Path("c"), b"m")


def test_failure_does_not_show_the_path(runtime):
    runtime(error=RuntimeError("C:/pasta/secreta"))
    with pytest.raises(gpu.GpuError) as caught:
        gpu.open_session(Path("c"), b"m")
    assert "secreta" not in str(caught.value) and caught.value.__suppress_context__


# -- uso -------------------------------------------------------------------------
def test_fallback_redoes_the_work_on_the_processor():
    calls = []

    def attempt(where):
        calls.append(where)
        if where:
            raise ProcessError("caiu")
        return "pronto"

    where = Path("complemento")
    retry = lambda: calls.append("de novo")  # noqa: E731
    assert gpu.with_fallback(attempt, where, before_retry=retry) == ("pronto", (gpu.FELL_BACK,))
    assert calls == [where, "de novo", None]
    assert gpu.with_fallback(attempt, None) == ("pronto", ())
    assert gpu.with_fallback(lambda where: where, where) == (where, ())


def test_cancel_is_never_repeated():
    calls = []

    def attempt(where):
        calls.append(where)
        raise ProcessCancelled("cancelado")

    with pytest.raises(ProcessCancelled):
        gpu.with_fallback(attempt, Path("c"))
    assert len(calls) == 1


def test_error_of_both_is_the_one_of_the_processor():
    def attempt(where):
        raise ProcessError("placa" if where else "imagem ruim")

    with pytest.raises(ProcessError, match="imagem ruim"):
        gpu.with_fallback(attempt, Path("c"))


# -- com a placa de verdade --------------------------------------------------------
@pytest.mark.skipif(not REAL, reason="defina FEATHERBOX_TESTE_GPU")
def test_real_card():
    assert not gpu._damaged(Path(REAL))
    run_process(gpu.probe, Path(REAL), name="teste da placa de vídeo")
    assert not gpu._damaged(Path(REAL)), "o uso escreveu na pasta"
