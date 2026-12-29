"""As provas do autoteste em processo separado, pelo código-fonte e com os processos de verdade."""

from __future__ import annotations

import multiprocessing
import os
import re
import subprocess
import sys
import time
from multiprocessing.process import BaseProcess
from pathlib import Path

import pytest

from featherbox import selftest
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
CARD = "placa_de_video"  # duas ferramentas, com o complemento
VOICE = ("transcricao", "ata_reuniao", "interview_simulator")


@pytest.mark.parametrize("tool_id", WITH_MODEL)
def test_proof_with_the_real_model(tmp_path, started, tool_id):
    if not os.environ.get(processos.MODELS_VARIABLE):
        pytest.skip(f"sem {processos.MODELS_VARIABLE}")
    result = prove(tool_id, tmp_path)
    if not result["testado"]:
        pytest.skip(result["detalhe"])
    assert result["ok"], result["detalhe"]
    assert started == [WITH_MODEL[tool_id]]


def test_card_with_the_real_models(tmp_path, started):
    if not os.environ.get(processos.MODELS_VARIABLE):
        pytest.skip(f"sem {processos.MODELS_VARIABLE}")
    result = prove(CARD, tmp_path)
    if not result["testado"]:
        pytest.skip(result["detalhe"])
    assert result["ok"], result["detalhe"]
    assert started == [WITH_MODEL["ampliar_imagem"], WITH_MODEL["image_batch"]]


@pytest.mark.parametrize("tool_id", VOICE)
def test_voice_with_the_real_models(tmp_path, monkeypatch, tool_id):
    for name in (processos.MODELS_VARIABLE, processos.AUDIO_VARIABLE):
        if not os.environ.get(name):
            pytest.skip(f"sem {name}")
    opened = []
    original = BaseProcess.start
    # O alvo da entrevista é um partial, sem nome: aqui basta saber que houve um processo.
    monkeypatch.setattr(BaseProcess, "start", lambda self: opened.append(self) or original(self))
    result = prove(tool_id, tmp_path)
    if not result["testado"]:
        pytest.skip(result["detalhe"])
    assert result["ok"], result["detalhe"]
    assert len(opened) == 1


@pytest.mark.parametrize("tool_id", [*WITH_MODEL, *VOICE, CARD])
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


@pytest.fixture
def speech(tmp_path, monkeypatch):
    """Tudo o que as provas de voz pedem, sem modelo: a fala é um tom, e nada a ouve."""
    from featherbox_kit import download

    try:
        media.find_tools()
    except media.MediaError as error:
        pytest.skip(str(error))
    file = processos._sound(tmp_path / "fala.wav", 1, 22_050, 1)
    monkeypatch.setenv(processos.AUDIO_VARIABLE, str(file))
    monkeypatch.setattr(download, "is_complete", lambda *_: True)
    return file


def answer_with(monkeypatch, text: str) -> None:
    """Põe ``text`` no lugar do que cada ferramenta transcreveria."""
    from featherbox.tools.ata_reuniao import audio as meeting
    from featherbox.tools.ata_reuniao.transcript import from_segments
    from featherbox.tools.interview_simulator import voice
    from featherbox.tools.transcricao import logic

    segments = [(0.0, 1.0, text)]
    heard = logic.Result(segments, "pt", 1.0, "cpu")
    monkeypatch.setattr(logic, "transcribe", lambda *_, **__: heard)
    noted = meeting.AudioResult(from_segments(segments), True, 1.0, 1.0)
    monkeypatch.setattr(meeting, "transcribe", lambda *_: noted)

    async def answer(recording, _models):
        assert recording.has_speech and recording.seconds == pytest.approx(1, abs=0.05)
        assert len(voice._samples(recording.wav)) == pytest.approx(16_000, abs=800)
        return text

    class Detector:
        def probability(self, frame):
            assert 0 < len(frame) <= voice.FRAME_BYTES
            return 0.95

    monkeypatch.setattr(voice, "locate_model", lambda models: models)
    monkeypatch.setattr(voice, "load_detector", lambda _models: Detector())
    monkeypatch.setattr(voice, "transcribe_answer", answer)


@pytest.mark.parametrize("tool_id", VOICE)
def test_spoken_words_are_checked(tmp_path, monkeypatch, speech, tool_id):
    answer_with(monkeypatch, "A REUNIÃO começa cedo.")
    result = prove(tool_id, tmp_path / "certo", tmp_path)
    assert result["ok"] and "começa, reunião" in result["detalhe"], result["detalhe"]

    speech.with_suffix(".txt").write_text("O relatório chegou.", "utf-8")
    result = prove(tool_id, tmp_path / "errado", tmp_path)
    assert not result["ok"] and result["testado"]
    assert "nenhuma palavra esperada" in result["detalhe"]


@pytest.mark.parametrize("tool_id", VOICE)
def test_without_speech_the_voice_is_not_tested(tmp_path, monkeypatch, speech, tool_id):
    monkeypatch.delenv(processos.AUDIO_VARIABLE)
    result = prove(tool_id, tmp_path / "a", tmp_path)
    assert (result["ok"], result["testado"]) == (False, False)
    assert processos.AUDIO_VARIABLE in result["detalhe"]


def test_proofs_never_reach_microphone_speaker_or_clipboard():
    source = Path(processos.__file__).read_text("utf-8")
    forbidden = r"\brecord\b|microphone|winsound|sounddevice|playsound|QtMultimedia|clipboard"
    assert re.findall(forbidden, source, re.IGNORECASE) == []


def test_every_tool_with_a_separate_process_has_a_proof():
    tools = ROOT / "featherbox" / "tools"
    pattern = re.compile(r"\brun_process\(|\brunner\.transcribe\(|kit\.\w+\.runner import")
    using = {
        file.relative_to(tools).parts[0]
        for file in tools.rglob("*.py")
        if "tests" not in file.parts and pattern.search(file.read_text("utf-8"))
    }
    # Estas duas o autoteste já exercita, também em processo separado.
    selftest = (ROOT / "featherbox" / "selftest.py").read_text("utf-8")
    assert "converter.run(converter.Job(" in selftest and "ocr.extract(" in selftest
    assert len(processos.PROOFS) == 12
    assert (processos.PROOFS.keys() - {CARD}) | {"conversor", "ocr"} == using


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


def _found(ok: bool, tested: bool, detail: str = "motivo") -> dict:
    return {"ok": ok, "testado": tested, "detalhe": detail, "segundos": 0.1}


def test_only_a_tested_failure_fails_the_self_test():
    results = {"boa": _found(True, True), "sem_modelo": _found(False, False, "sem modelo")}
    step = selftest.process_step(results)
    assert step["ok"] and step["ferramentas"] == results
    assert step["detalhe"].untested == {"sem_modelo": "sem modelo"}
    assert "1 aprovada(s), 0 reprovada(s), 1 não testada(s)" in step["detalhe"]

    step = selftest.process_step({**results, "ruim": _found(False, True)})
    assert not step["ok"] and "reprovadas: ruim" in step["detalhe"]
    assert "ruim" not in step["detalhe"].untested


def test_no_proof_at_all_is_not_an_approval():
    assert not selftest.process_step({})["ok"]


def test_missing_video_tools_are_listed_as_not_tested(tmp_path, without_ffmpeg):
    assert set(selftest._video(tmp_path, None).untested) == {"cortar_video", "queimar_legenda"}
