"""As provas do autoteste em processo separado, pelo código-fonte e com os processos de verdade."""

from __future__ import annotations

import multiprocessing
import os
import subprocess
import sys
import time
from multiprocessing.process import BaseProcess
from pathlib import Path

import pytest

from featherbox import selftest_processos as processos
from featherbox_kit import media

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def started(monkeypatch):
    """Nome do alvo de cada processo que abriu de verdade."""
    names = []
    original = BaseProcess.start

    def start(self):
        target = self._target  # some depois que o processo abre
        original(self)
        assert self.pid != os.getpid()
        names.append(f"{target.__module__}.{target.__qualname__}")

    monkeypatch.setattr(BaseProcess, "start", start)
    return names


def prove(tool_id: str, folder: Path, models: Path | None = None) -> dict:
    result = processos.run(folder, models, {tool_id: processos.PROOFS[tool_id]})[tool_id]
    print(tool_id, result)
    return result


# -- sem modelo ----------------------------------------------------------------
@pytest.mark.parametrize(
    ("tool_id", "targets"),
    [
        ("conversor_dados", ["featherbox.tools.conversor_dados.worker.run"] * 2),
        ("limpa_metadados", ["featherbox.tools.limpa_metadados.pdf._work"]),
        ("pdf_summary", ["featherbox.tools.pdf_summary.pages._work"]),
        ("regex_sql_review", ["featherbox.tools.regex_sql_review.tester._worker"] * 2),
    ],
)
def test_proof_passes_in_the_real_process(tmp_path, started, tool_id, targets):
    result = prove(tool_id, tmp_path)
    assert result["ok"] and result["testado"], result["detalhe"]
    assert started == targets
    assert result["segundos"] > 0


@pytest.fixture
def without_ffmpeg(monkeypatch):
    def fails():
        raise media.MediaError("O ffmpeg não foi encontrado.")

    monkeypatch.setattr(media, "find_tools", fails)


def test_voice_separation_uses_a_declared_fake_engine(tmp_path, started):
    result = prove("separar_voz", tmp_path)
    if not result["testado"]:
        pytest.skip(result["detalhe"])
    assert result["ok"], result["detalhe"]
    assert result["detalhe"].startswith("motor falso; modelo ainda não escolhido")
    assert started == ["featherbox.tools.separar_voz.logic._run"]


def test_without_ffmpeg_the_voice_separation_is_not_tested(tmp_path, started, without_ffmpeg):
    result = prove("separar_voz", tmp_path)
    assert (result["ok"], result["testado"]) == (False, False)
    assert "ffmpeg" in result["detalhe"] and started == []


# -- com modelo ----------------------------------------------------------------
WITH_MODEL = {
    "ampliar_imagem": "featherbox.tools.ampliar_imagem.worker.run",
    "reduzir_ruido": "featherbox.tools.reduzir_ruido.worker.run",
    "image_batch": "featherbox.tools.image_batch.background.worker",
}


@pytest.mark.parametrize("tool_id", WITH_MODEL)
def test_proof_with_the_real_model(tmp_path, started, tool_id):
    if not os.environ.get(processos.MODELS_VARIABLE):
        pytest.skip(f"sem {processos.MODELS_VARIABLE}")
    result = prove(tool_id, tmp_path)
    if not result["testado"]:
        pytest.skip(result["detalhe"])
    assert result["ok"], result["detalhe"]
    assert started == [WITH_MODEL[tool_id]]


@pytest.mark.parametrize("tool_id", WITH_MODEL)
def test_without_the_model_nothing_is_approved(tmp_path, monkeypatch, started, tool_id):
    monkeypatch.delenv(processos.MODELS_VARIABLE, raising=False)
    for name, models in (("sem", None), ("vazia", tmp_path)):
        result = prove(tool_id, tmp_path / name, models)
        assert (result["ok"], result["testado"]) == (False, False)
        assert "modelo" in result["detalhe"]
    assert started == []


# Sem o modelo, o que dá para provar aqui é a conferência: ela aceita o certo e recusa o errado.
@pytest.mark.parametrize(("size", "ok"), [((128, 128), True), ((64, 64), False)])
def test_enlarged_image_is_checked(tmp_path, monkeypatch, size, ok):
    from PIL import Image

    from featherbox.tools.ampliar_imagem import logic, model

    def enlarge(source, partial, options, models_dir):
        assert (options.factor, options.quality, models_dir) == (4, "rapido", tmp_path)
        with Image.open(source) as image:
            image.resize(size).save(partial)

    monkeypatch.setattr(model, "locate", lambda *_: tmp_path)
    monkeypatch.setattr(logic, "memory_problem", lambda: "")
    monkeypatch.setattr(logic, "enlarge", enlarge)
    result = prove("ampliar_imagem", tmp_path, tmp_path)
    assert (result["ok"], result["testado"]) == (ok, True), result["detalhe"]


def test_lack_of_memory_is_not_a_failure(tmp_path, monkeypatch):
    from featherbox.tools.ampliar_imagem import logic, model

    monkeypatch.setattr(model, "locate", lambda *_: tmp_path)
    monkeypatch.setattr(logic, "memory_problem", lambda: "Há só 1 GB livre.")
    result = prove("ampliar_imagem", tmp_path, tmp_path)
    assert result["detalhe"] == "Há só 1 GB livre." and not result["testado"]


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (lambda sound: sound * 0.5, ""),
        (lambda sound: sound, "sem tratamento"),
        (lambda sound: sound[:-4800], "2.90 s"),
        (lambda sound: sound * float("nan"), "inválidos"),
    ],
)
def test_treated_sound_is_checked(tmp_path, monkeypatch, change, problem):
    import numpy as np

    from featherbox.tools.reduzir_ruido import logic, model

    try:
        media.find_tools()
    except media.MediaError as error:
        pytest.skip(str(error))

    def clean(audio, folder, *, models_dir):
        assert models_dir == tmp_path
        file = folder / "tratado.f32"
        change(np.fromfile(audio.path, "<f4")).tofile(file)
        return file

    monkeypatch.setattr(model, "locate", lambda *_: tmp_path)
    monkeypatch.setattr(logic, "clean", clean)
    result = prove("reduzir_ruido", tmp_path, tmp_path)
    assert result["testado"] and result["ok"] == (not problem)
    assert problem in result["detalhe"]


@pytest.mark.parametrize(
    ("data", "ok"),
    [(bytes([0, 0, 0, 0, 255, 0, 0, 0, 0]), True), (bytes([255] * 9), False), (None, False)],
)
def test_mask_is_checked(tmp_path, monkeypatch, data, ok):
    from featherbox.tools.image_batch import background

    def masks(paths, chosen, models_dir):
        assert (chosen.id, models_dir) == ("rapido", tmp_path)
        return {path: background.Mask(3, 3, data) if data else "não abriu" for path in paths}

    monkeypatch.setattr(background, "locate", lambda *_: tmp_path)
    monkeypatch.setattr(background, "masks", masks)
    result = prove("image_batch", tmp_path, tmp_path)
    assert (result["ok"], result["testado"]) == (ok, True), result["detalhe"]


# -- resultado -----------------------------------------------------------------
def test_failure_and_missing_piece_do_not_stop_the_others(tmp_path):
    def fails(_work, _models):
        raise ValueError("defeito plantado")

    def missing(_work, _models):
        raise processos.NotTested("falta o modelo")

    proofs = {"a": fails, "b": missing, "c": lambda _work, _models: "passou"}
    results = processos.run(tmp_path, None, proofs)
    assert {tool: (item["ok"], item["testado"]) for tool, item in results.items()} == {
        "a": (False, True),
        "b": (False, False),
        "c": (True, True),
    }
    assert results["a"]["detalhe"] == "ValueError: defeito plantado"
    assert results["b"]["detalhe"] == "falta o modelo"


def test_forgotten_child_fails_the_proof_and_is_ended(tmp_path):
    children = []

    def forgets(_work, _models):
        context = multiprocessing.get_context("spawn")
        child = context.Process(target=time.sleep, args=(60,), daemon=True)
        child.start()
        children.append(child)
        return "tudo certo"

    result = processos.run(tmp_path, None, {"a": forgets})["a"]
    assert not result["ok"] and result["testado"]
    assert result["detalhe"].startswith("sobraram 1 processo(s)")
    assert not children[0].is_alive()


def test_module_loads_nothing_heavy():
    code = (
        "import sys, featherbox.selftest_processos\n"
        "from featherbox.selftest import HEAVY_MODULES\n"
        "found = [name for name in HEAVY_MODULES if name in sys.modules]\n"
        "assert not found, found"
    )
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, timeout=60)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
