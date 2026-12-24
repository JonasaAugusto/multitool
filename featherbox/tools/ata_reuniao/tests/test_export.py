"""A ata em Markdown e em texto."""

import dataclasses
import re

from .. import edits, export, minutes, transcript, verify

TALK = """[00:00:05 | Ana] Fica decidido, vamos fechar com a Acme.
[00:12:05 | Bia] O João manda o contrato até sexta.
[00:13:00 | Ana] <b>Olha</b> *isso* [aqui](http://mau.exemplo) # www.mau.exemplo & fim
"""


def build(raws, text=TALK, missing=(), summary="Conversa.", notes=()):
    read = transcript.parse(text, "reuniao_1.txt")
    source = verify.Source(read)
    items = tuple(verify.check_item(raw, source, 1, len(read.lines)) for raw in raws)
    parts = (minutes.PartSummary(1, "00:00:05 a 00:13:00", summary, notes),)
    return minutes.Minutes(parts, items, tuple(missing)), read


def raw(kind, text, quote, line, **more):
    return {"tipo": kind, "texto": text, "trecho": quote, "fala": line} | more


RAWS = [
    raw("decisao", "Fechar com a Acme", "vamos fechar com a Acme", 1),
    raw("tarefa", "Mandar o contrato", "O João manda o contrato até sexta", 2, responsavel="João")
    | {"prazo": "sexta"},
    raw("pendencia", "Rever o preço", "o preço ainda precisa ser revisto", 2, responsavel="Bia"),
]


def section(text, name):
    return text.partition(f"## {name}\n")[2].partition("\n## ")[0]


def test_sections_time_and_quote():
    text = export.to_markdown(*build(RAWS))
    heads = ["Resumo por parte", "Decisões", "Tarefas", "Pendências", export.NO_PROOF]
    assert re.findall(r"^## (.+)$", text, re.M) == heads
    assert r"\[00:00:05\] Fechar com a Acme" in section(text, "Decisões")
    assert "Trecho (Ana): “vamos fechar com a Acme”" in section(text, "Decisões")
    task = section(text, "Tarefas")
    assert r"\[00:12:05\]" in task and "Responsável: João" in task
    assert "Prazo, como foi dito: sexta" in task and "“O João manda o contrato até sexta”" in task
    assert "Nada registrado." in section(text, "Pendências")
    lost = section(text, export.NO_PROOF)
    assert r"\[não conferido\] (pendência) Rever o preço" in lost and "sem prova: “Bia”" in lost
    assert "INCOMPLETA" not in text and "Gerada por IA" in text and "busca literal" in text


def test_missing_part_comes_first():
    missing = [("00:13:00 a 00:20:00", "A resposta foi cortada.")]
    for render in (export.to_markdown, export.to_text):
        text = render(*build([], missing=missing))
        assert text.index("ATA INCOMPLETA: 1 de 2 partes") < text.index("Gerada por IA")
        assert "00:13:00 a 00:20:00: A resposta foi cortada." in text
        assert "Nada registrado" not in text and "Nada nas partes recebidas." in text


def test_transcript_and_summary_warnings_are_shown():
    made, read = build(
        [], text=TALK + "[99:99:99] Ops, este horário não existe.\n", notes=("olhe",)
    )
    assert read.warnings
    text = export.to_text(made, read)
    assert read.warnings[0] in text and "Atenção: olhe" in text


def test_markup_in_the_lines_stays_text():
    line = transcript.parse(TALK).lines[2].text
    text = export.to_markdown(*build([raw("decisao", line, line, 3)], summary=line))
    assert (
        "<b>" not in text
        and not re.search(r"(?<!\\)\]\(", text)
        and "http://" not in text
        and "www." not in text
    )
    assert r"\<b\>Olha\</b\> \*isso\* \[aqui\](http\://mau.exemplo) \# www\.mau" in text
    assert export.to_text(*build([raw("decisao", line, line, 3)])).count(line) == 2


def test_without_time_or_confirmed_speaker():
    made, read = build(
        [raw("decisao", "Fechar", "vamos fechar com a Acme", 1)], "vamos fechar com a Acme"
    )
    text = export.to_text(made, read)
    assert "[sem horário, fala 1] Fechar" in text and "Trecho: “vamos" in text


def test_what_the_user_changed_is_marked_and_the_quote_stays():
    done, read = build(RAWS)
    pairs = edits.keyed(done.items)
    changes = {
        pairs[1][0]: edits.Edit("Mandar o contrato assinado", "Marta", "dia 12"),
        pairs[2][0]: edits.Edit("Rever o preço", "Bia", "logo"),
    }
    done = dataclasses.replace(done, items=edits.kept(done.items, changes))
    for render in (export.to_markdown, export.to_text):
        text = render(done, read)
        assert "Mandar o contrato assinado" in text and "Prazo: dia 12" in text
        assert text.count("Atenção: editado por você") == 2 and "como foi dito" not in text
        assert "“O João manda o contrato até sexta”" in text
        assert "Responsável: Bia" in text and "Prazo: logo" in text


def test_single_summary_is_plain_text_and_says_when_it_is_old():
    done, read = build(RAWS)
    old = edits.Overview("- Um *dois*\n\n1. Três", ("número que não está nos itens: 3",), True)
    text = export.to_markdown(done, read, old)
    part = section(text, "Resumo único, escrito pela IA, sem prova")
    assert "\n\\- Um \\*dois\\*\n" in part and "\n1\\. Três\n" in part
    assert "Atenção: número que não está nos itens: 3" in part and export.STALE in part
    assert "Resumo único" not in export.to_markdown(done, read)
    assert "\n- Um *dois*\n" in export.to_text(done, read, old)
