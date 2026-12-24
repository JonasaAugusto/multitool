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
