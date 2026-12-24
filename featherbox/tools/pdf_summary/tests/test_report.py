import asyncio
import json

from featherbox_kit.ai import Usage

from .. import digest, logic, report
from .test_blocks import make_document
from .test_digest import FACTS, Scripted, honest, reply, run


def test_digest_in_markdown_keeps_origin_and_doubts():
    document = make_document(FACTS[0], warnings=("Páginas que não puderam ser lidas: 2.",))
    client = Scripted(
        lambda text: reply(
            ("prazos_e_datas", "Prazo de 11 dias.", 1, FACTS[0]),
            ("requisitos", "Multa de R$ 5.000.", 77, "Multa de R$ 5.000 por atraso"),
        )
    )
    text = report.to_markdown(run(client, digest.prepare_digest(document)), "edital.pdf")
    assert text.startswith("# Contrato\n\nFonte: edital.pdf\n\n- Aviso: Páginas que não puderam")
    assert f"- Prazo de 11 dias.\n  - página 1: “{FACTS[0]}”\n" in text
    assert "  - não conferida, página 77: “Multa de R$ 5.000 por atraso”" in text
    assert "  - Aviso: sem trecho que comprove\n" in text and "## Página 1\n" in text


def test_text_from_outside_does_not_become_link_image_or_heading():
    hostile = "![x](http://mau.test/a) <img src=x> `c`\n# Título falso"
    for text in (hostile, "# Título", "- item", "> citação"):
        found = report.plain(text)
        assert "\n" not in found and found[0] not in "#->"
        assert "![" not in found and " <" not in found and " `" not in found
    client = Scripted(lambda text: json.dumps({"resumo": hostile, "pontos": []}))
    text = report.to_markdown(run(client, digest.prepare_digest(make_document("a"))), "a")
    assert "\n# Título" not in text and "![" not in text


def test_long_text_is_summarized_whole_by_the_old_function(monkeypatch):
    text = "\n\n".join(f"Parágrafo {n}. " + "palavra " * 700 for n in range(30))
    client = Scripted(lambda text: reply())
    summary = asyncio.run(logic.summarize(client, None, logic.Document("a.txt", text)))
    assert len(client.calls) == 3 and summary.usage == Usage(30, 15, 45)
    assert "Partes 1 a " in summary.summary
    broken = Scripted(lambda text: "ruim" if len(broken.calls) == 2 else reply())
    summary = asyncio.run(logic.summarize(broken, None, logic.Document("a.txt", text)))
    assert "Resumo incompleto" in logic.render(summary, logic.Document("a.txt", text))


def test_old_function_marks_what_has_no_proof():
    document = logic.Document("a.txt", FACTS[0])
    client = Scripted(
        lambda text: reply(
            ("requisitos", "Prazo de 11 dias.", 1, FACTS[0]),
            ("requisitos", "Há garantia.", 1, "Garantia de dois anos completos"),
        )
    )
    text = logic.render(asyncio.run(logic.summarize(client, None, document)), document)
    assert "- Prazo de 11 dias.\n- Há garantia. (sem trecho que comprove)\n" in text
    assert "Aviso: confira no documento" in text


def test_honest_reply_has_no_warning():
    text = report.to_markdown(
        run(Scripted(honest), digest.prepare_digest(make_document(FACTS[0]))), "a.pdf"
    )
    assert "Aviso" not in text and "não conferida" not in text
