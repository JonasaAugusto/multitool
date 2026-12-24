"""Provas das ferramentas que trabalham em processo separado, para o autoteste.

No executável, o processo filho é o próprio Featherbox.exe: só ali estas provas dizem tudo. Cada
uma chama a função pública da ferramenta, com o alvo de verdade, e confere o resultado.

Modelos (opcionais, nada é baixado): FEATHERBOX_TESTE_MODELOS é uma pasta com uma subpasta por
modelo, com os nomes que as próprias ferramentas usam. Sem ela, a prova diz que não testou.
"""

from __future__ import annotations

import hashlib
import json
import multiprocessing
import os
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from featherbox_kit.media import Tools

MODELS_VARIABLE = "FEATHERBOX_TESTE_MODELOS"

Proof = Callable[[Path, Path | None], str]


class NotTested(Exception):
    """Falta algo para a prova. A mensagem diz o quê."""


def run(
    work: Path,
    models: Path | None = None,
    proofs: Mapping[str, Proof] | None = None,
) -> dict[str, dict[str, Any]]:
    """Roda as provas, uma por vez, e devolve ok, testado, detalhe e segundos de cada ferramenta.

    ``ok`` só é verdadeiro se a prova rodou e passou. Com ``testado`` falso, faltou algo, e
    ``detalhe`` diz o quê: não é aprovação nem defeito. Uma falha não impede as provas seguintes.
    Bloqueia: chame fora da thread da interface.
    """
    if models is None and os.environ.get(MODELS_VARIABLE):
        models = Path(os.environ[MODELS_VARIABLE])
    results = {}
    for tool_id, proof in (PROOFS if proofs is None else proofs).items():
        folder = work / tool_id
        folder.mkdir(parents=True)
        started = time.perf_counter()
        ok, tested = False, True
        try:
            detail = proof(folder, models)
            ok = True
        except NotTested as error:
            detail, tested = str(error), False
        except Exception as error:
            detail = f"{type(error).__name__}: {error}"
        if left := multiprocessing.active_children():
            ok, tested = False, True
            detail = f"sobraram {len(left)} processo(s) filho(s); {detail}"
            for process in left:  # não pode atrapalhar a prova seguinte
                process.kill()
                process.join()
        seconds = round(time.perf_counter() - started, 2)
        results[tool_id] = {"ok": ok, "testado": tested, "detalhe": detail, "segundos": seconds}
    return results


# -- sem modelo ----------------------------------------------------------------
def _data_converter(_work: Path, _models: Path | None) -> str:
    import threading

    from featherbox.tools.conversor_dados import logic, worker

    data = {"cidade": "São João", "itens": [1, 2.5, None, True], "ação": {"é": "coração"}}

    def convert(text: str, source: str, target: str) -> str:
        task = worker.Task(
            text.encode("utf-8"), source, target, logic.ReadOptions(), logic.WriteOptions()
        )
        return worker.convert(task, threading.Event()).text

    yaml = convert(json.dumps(data, ensure_ascii=False), "json", "yaml")
    assert "São João" in yaml and not yaml.lstrip().startswith("{"), yaml[:80]
    back = json.loads(convert(yaml, "yaml", "json"))
    assert back == data, f"voltou diferente: {back}"
    return "JSON com acentos virou YAML e voltou igual"


def _pdf(file: Path, pages: list[str], author: str = "") -> Path:
    from reportlab.pdfgen.canvas import Canvas

    canvas = Canvas(str(file))
    if author:
        canvas.setAuthor(author)
    for text in pages:
        canvas.drawString(72, 720, text)
        canvas.showPage()
    canvas.save()
    return file


def _metadata_cleaner(work: Path, _models: Path | None) -> str:
    from pypdf import PdfReader

    from featherbox.tools.limpa_metadados import pdf

    author = "Fulana Inventada"
    source, clean = _pdf(work / "original.pdf", ["Texto da prova"], author), work / "limpo.pdf"
    assert PdfReader(source).metadata.author == author, "o PDF de teste saiu sem autor"
    report = pdf.clean_pdf(source, clean)
    copy = PdfReader(clean)
    assert not (copy.metadata and copy.metadata.author), "o autor continua no PDF"
    assert author.encode() not in clean.read_bytes(), "o nome do autor continua no arquivo"
    assert "Texto da prova" in copy.pages[0].extract_text(), "a página perdeu o texto"
    return f"autor retirado do PDF ({len(report.removed)} item(ns) apontado(s))"


def _pdf_summary(work: Path, _models: Path | None) -> str:
    from featherbox.tools.pdf_summary import pages

    texts = ["Primeira parte: abertura", "Segunda parte: orçamento", "Terceira parte: prazos"]
    source = _pdf(work / "relatorio.pdf", texts)
    document = pages.read_pdf(source.read_bytes(), source.name)
    found = {page.number: page.text.strip() for page in document.pages}
    assert found == dict(enumerate(texts, 1)), f"páginas trocadas ou incompletas: {found}"
    return f"texto de {len(found)} páginas lido, cada um na sua"


def _regex(_work: Path, _models: Path | None) -> str:
    from featherbox.tools.regex_sql_review import tester

    started = time.perf_counter()
    found = tester.try_regex(r"\d{2}/\d{4}", "vence em 08/2031, sem falta").matches
    opening = time.perf_counter() - started
    assert [match.text for match in found] == ["08/2031"], found

    started = time.perf_counter()
    try:
        tester.try_regex("(a+)+$", "a" * 40 + "b")
    except tester.RegexTimeout as error:
        stopping = time.perf_counter() - started
        # Sem posição, quem demorou foi o processo a abrir, e não a regex a casar.
        assert error.index == 0, f"o processo não chegou a começar: {error}"
    else:
        raise AssertionError("a regex sem fim terminou")
    assert not multiprocessing.active_children(), "o processo da regex continuou vivo"
    return f"trecho achado em {opening:.1f} s; regex sem fim encerrada em {stopping:.1f} s"


def _media_tools() -> Tools:
    from featherbox_kit import media

    try:
        return media.find_tools()
    except media.MediaError as error:
        raise NotTested(str(error)) from None


def _sound(file: Path, seconds: int, rate: int, channels: int, noise: float = 0.0) -> Path:
    """WAV sintético: um tom por canal, com ruído se pedido. Nada é tocado."""
    import wave

    import numpy as np

    moments = np.arange(seconds * rate) / rate
    tones = [np.sin(2 * np.pi * 220 * (channel + 1) * moments) for channel in range(channels)]
    samples = np.stack(tones, axis=1) * 0.3
    samples += np.random.default_rng(8).normal(0, noise, samples.shape)
    with wave.open(str(file), "wb") as stream:
        stream.setnchannels(channels)
        stream.setsampwidth(2)
        stream.setframerate(rate)
        stream.writeframes((samples * 32767).astype("<i2").tobytes())
    return file


class _HalfVoice:
    """Motor falso da separar_voz: a "voz" é metade da música. Não é um modelo."""

    def __init__(self) -> None:
        from featherbox.tools.separar_voz.engine import Layout

        self.layout = Layout(segment=44_100, step=33_075, fade=4_410)

    def vocals(self, block: Any) -> Any:
        return block * 0.5


def _open_half_voice(_file: Path) -> _HalfVoice:
    return _HalfVoice()  # função de módulo, para o outro processo a encontrar


def _voice_separation(work: Path, _models: Path | None) -> str:
    import numpy as np

    from featherbox.tools.separar_voz import catalog, logic
    from featherbox_kit import media
    from featherbox_kit.download import ModelFile

    tools = _media_tools()
    content = b"motor falso do autoteste"
    model = catalog.Model(
        id="autoteste",
        title="Motor falso do autoteste",
        folder="autoteste",
        repository="inventado/autoteste",
        revision="0" * 40,
        file=ModelFile("falso.bin", len(content), hashlib.sha256(content).hexdigest()),
        license_note="Inventado: não é um modelo.",
        data_note="Nenhum dado de treino.",
        quality_note="Só para o autoteste.",
        memory_limit=1024**3,
        load=_open_half_voice,
    )
    models_dir = work / "modelos"
    (models_dir / model.folder).mkdir(parents=True)
    (models_dir / model.folder / model.file.name).write_bytes(content)

    song = _sound(work / "musica.wav", 2, 44_100, 2)
    voice, rest = work / "voz.wav", work / "instrumental.wav"
    with logic.workspace(work) as folder:
        result = logic.separate(song, folder, model=model, models_dir=models_dir)
        logic.save(result, voice, rest)

    def samples(file: Path) -> Any:
        raw = file.with_suffix(".f32")
        media.run(tools, [*media.input_arguments(file), "-f", "f32le", str(raw)])
        return np.fromfile(raw, "<f4")

    whole, first, second = samples(song), samples(voice), samples(rest)
    assert whole.size == first.size == second.size == 2 * 2 * 44_100, "faixas de outro tamanho"
    assert np.abs(first - whole / 2).max() < 1e-3, "a voz não é a que o motor devolveu"
    assert np.abs(first + second - whole).max() < 1e-3, "as duas faixas não somam a música"
    return "motor falso; modelo ainda não escolhido; duas faixas de 2 s somam a música"


# -- com modelo ----------------------------------------------------------------
def _need_models(models: Path | None) -> Path:
    if models is None:
        raise NotTested(f"sem modelos: {MODELS_VARIABLE} não foi definida")
    return models


def _need_file(file: Path | None, name: str) -> None:
    if file is None:
        raise NotTested(f"o modelo {name} não está na pasta de modelos")


def _enlarge(work: Path, models: Path | None) -> str:
    from PIL import Image

    from featherbox.tools.ampliar_imagem import logic, model

    models = _need_models(models)
    _need_file(model.locate(models, "rapido"), model.MODELS["rapido"].file.name)
    if problem := logic.memory_problem():
        raise NotTested(problem)
    source, large = work / "pequena.png", work / "ampliada.png"
    Image.radial_gradient("L").resize((32, 32)).convert("RGB").save(source)
    logic.enlarge(source, large, logic.Options(factor=4, quality="rapido"), models)
    with Image.open(large) as image:
        assert image.size == (128, 128), f"saiu com {image.size}"
        low, high = image.convert("L").getextrema()
    assert high - low > 50, "a imagem ampliada saiu lisa"
    return "imagem de 32x32 ampliada para 128x128"


def _noise(work: Path, models: Path | None) -> str:
    import numpy as np

    from featherbox.tools.reduzir_ruido import dsp, logic, model

    models = _need_models(models)
    _need_file(model.locate(models), model.FILE.name)
    _media_tools()
    source = _sound(work / "ruidoso.wav", 3, dsp.RATE, 1, noise=0.05)
    audio = logic.extract(source, work)
    treated = np.fromfile(logic.clean(audio, work, models_dir=models), "<f4")
    assert treated.size == 3 * dsp.RATE, f"saiu com {treated.size / dsp.RATE:.2f} s"
    assert np.isfinite(treated).all(), "o som tratado tem valores inválidos"
    change = np.abs(treated - np.fromfile(audio.path, "<f4")).max()
    assert change > 1e-3, "o som voltou sem tratamento"
    return "som sintético de 3 s tratado, com a mesma duração"


def _background(work: Path, models: Path | None) -> str:
    from PIL import Image, ImageDraw

    from featherbox.tools.image_batch import background

    models, chosen = _need_models(models), background.MODELS["rapido"]
    _need_file(background.locate(models, chosen), chosen.file.name)
    source = work / "forma.png"
    image = Image.new("RGB", (320, 320), (235, 235, 230))
    ImageDraw.Draw(image).ellipse((90, 70, 230, 250), fill=(170, 40, 30))
    image.save(source)
    mask = background.masks([source], chosen, models)[source]
    assert isinstance(mask, background.Mask), mask
    full = mask.image(image.size)
    center, corner = full.getpixel((160, 160)), full.getpixel((5, 5))
    assert center > 128 > corner, f"centro {center} e canto {corner}, de 0 a 255"
    return f"a máscara cobre a forma ({center} de 255) e não o canto ({corner})"


PROOFS: dict[str, Proof] = {
    "conversor_dados": _data_converter,
    "limpa_metadados": _metadata_cleaner,
    "pdf_summary": _pdf_summary,
    "regex_sql_review": _regex,
    "separar_voz": _voice_separation,
    "ampliar_imagem": _enlarge,
    "reduzir_ruido": _noise,
    "image_batch": _background,
}
