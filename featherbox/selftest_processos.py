"""Provas das ferramentas que trabalham em processo separado, para o autoteste.

No executável, o processo filho é o próprio Featherbox.exe: só ali estas provas dizem tudo. Cada
uma chama a função pública da ferramenta, com o alvo de verdade, e confere o resultado.

Modelos (opcionais, nada é baixado): FEATHERBOX_TESTE_MODELOS é uma pasta com uma subpasta por
modelo, com os nomes que as próprias ferramentas usam. Sem ela, a prova diz que não testou.
"""

from __future__ import annotations

import json
import multiprocessing
import os
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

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


PROOFS: dict[str, Proof] = {
    "conversor_dados": _data_converter,
    "limpa_metadados": _metadata_cleaner,
    "pdf_summary": _pdf_summary,
    "regex_sql_review": _regex,
}
