"""As seis ferramentas de IA da fase 7 no app: nada sai sem prévia e clique, nada vai para o log.

A IA, o microfone e o texto das imagens são falsos, e qualquer uso da rede falha. O texto de
entrada traz um token, um CPF, um marcador único e uma frase que tenta dar ordens; tudo inventado.
"""

from __future__ import annotations

import asyncio
import importlib
import io
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest
from PIL import Image
from PySide6.QtWidgets import QLabel

from featherbox.core.context import ToolContext
from featherbox.services.backup import BackupManager
from featherbox.tools.interview_simulator import logic as interview
from featherbox.tools.interview_simulator import microphone, voice
from featherbox.tools.ocr import logic as ocr
from featherbox.tools.paleta_site import fetch
from featherbox.tools.paleta_site import logic as colors
from featherbox.tools.pdf_summary import digest_ui
from featherbox.tools.pdf_summary.saving import DROP
from featherbox.tools.renomear_lote.ui import RenamePage
from featherbox_kit import cli_ai
from featherbox_kit.ocr.layout import Item
from featherbox_kit.transcription import model as whisper
from tests.test_ia_fase6 import (
    BACKUP,
    CPF,
    MARK,
    ORDER,
    PASSWORD,
    REASONS,
    TEXT,
    TOKEN,
    App,
    Case,
    FakeAI,
    assert_private,
    contents,
    page_text,
)
from tests.test_ia_fase6 import app as opened_app  # noqa: F401  (fixture)

ROOT = Path(__file__).parents[1]
# Um nome de arquivo do Windows não aceita dois-pontos.
FILE_NAME = f"{MARK} {ORDER} CPF {CPF} token {TOKEN}.txt"


def _entry(page) -> Path:
    """Pasta temporária com um arquivo de texto cujo nome também traz os dados."""
    folder = page.ctx.app.paths.root.parent / "entrada"
    folder.mkdir(exist_ok=True)
    (folder / FILE_NAME).write_text(TEXT, "utf-8")
    return folder


def _read_document(page) -> None:
    page.set_file(_entry(page) / FILE_NAME)


def _recognized(page) -> None:
    page.text.setPlainText(TEXT)
    if page.improve.content.isHidden():
        page.improve.toggle.click()
    page.improve.mode.setCurrentIndex(0)


def _recognized_fields(page) -> None:
    _recognized(page)
    page.improve.mode.setCurrentIndex(1)


def _interview(page) -> None:
    page.reset()
    page.apply_params({"tema": "Suporte", "contexto": TEXT})


def _names(page) -> None:
    page.set_folder(_entry(page))
    page.read_names()


def _meeting(page) -> None:
    page.paste.setPlainText(TEXT)
    page.use_pasted()
    page.reviewed.setChecked(True)


def _files(page) -> None:
    page.clear()
    page.add_paths([_entry(page)])
    page.instruction.setPlainText(TEXT)


def _same_text(messages) -> dict:
    """A correção que não muda nada."""
    found = re.search(r"<texto-(\w+)>\n(.*)\n</texto-\1>", messages[-1]["content"], re.DOTALL)
    return {"texto_corrigido": found[2]}


def _new_names(messages) -> dict:
    lines = re.search(r"<arquivos-\w+>\n(.*)\n</arquivos-", messages[-1]["content"], re.DOTALL)[1]
    return {"nomes": [{"id": line["id"], "nome": line["nome"]} for line in json.loads(lines)]}


CASES = {
    "pdf_summary, resumir": Case(
        "pdf_summary",
        {
            "titulo": "Recado",
            "resumo": "Um recado.",
            "pontos": [
                {
                    "tipo": "pontos_principais",
                    "texto": "Recado.",
                    "citacoes": [{"pagina": 1, "trecho": MARK}],
                }
            ],
        },
        fill=_read_document,
        panel=lambda page: page.digest.panel,
        argv=lambda path: [path],
    ),
    "pdf_summary, perguntar": Case(
        "pdf_summary",
        {
            "encontrado": True,
            "afirmacoes": [{"texto": "Sim.", "citacoes": [{"pagina": 1, "trecho": MARK}]}],
        },
        {"pergunta": f"O que diz {MARK}?"},
        fill=_read_document,
        panel=lambda page: page.questions.panel,
        argv=lambda path: [path, "--pergunta", f"O que diz {MARK}?"],
    ),
    "ocr, corrigir": Case(
        "ocr",
        _same_text,
        fill=_recognized,
        panel=lambda page: page.improve.ai,
        argv=lambda path: [path, "--corrigir"],
    ),
    "ocr, campos": Case(
        "ocr",
        {"campos": [{"nome": "recado", "valor": MARK, "trecho": MARK}]},
        fill=_recognized_fields,
        panel=lambda page: page.improve.ai,
        argv=lambda path: [path, "--estruturar"],
    ),
    "interview_simulator": Case(
        "interview_simulator",
        {"feedback": "", "pergunta": "Fale sobre você."},
        {"tema": "Suporte", "contexto": TEXT},
        fill=_interview,
        argv=lambda path: ["Suporte", "--contexto", path],
    ),
    "project_diagram, descrição": Case(
        "project_diagram",
        {"direction": "LR", "nodes": [{"id": "a", "label": "API"}], "edges": []},
        {"descricao": TEXT},
        panel=lambda page: page.text_ai,
        argv=lambda path: ["descricao", path],
    ),
    "project_diagram, nomes": Case(
        "project_diagram",
        {"nodes": [{"id": "a", "label": "Textos", "nomes": [FILE_NAME]}], "edges": []},
        {"modo": "pasta-ia"},
        fill=_names,
        panel=lambda page: page.names_ai,
        argv=lambda path: ["pasta-ia", str(Path(path).parent)],
    ),
    "ata_reuniao": Case(
        "ata_reuniao",
        {
            "resumo": "Um recado.",
            "itens": [{"tipo": "decisao", "texto": "Recado", "trecho": MARK, "fala": 1}],
        },
        fill=_meeting,
    ),
    "renomear_lote": Case(
        "renomear_lote",
        _new_names,
        fill=_files,
        argv=lambda path: [path, "--pedir", TEXT],
    ),
}
TOOLS = sorted({case.tool for case in CASES.values()})


class Desk(App):
    """O app aberto, que espera também a thread de disco do renomeador."""

    def settle(self) -> None:
        limit = time.monotonic() + 60
        while True:
            super().settle()
            workers = [page._worker for page in self.window.findChildren(RenamePage)]
            if not any(worker.waiting and not worker._closed for worker in workers):
                return
            assert time.monotonic() < limit, "a thread de disco não terminou em 60 s"
            time.sleep(0.005)


@pytest.fixture
def microphones(monkeypatch):
    """Os microfones abertos. Nenhum pode ser: o teste falha se a lista não ficar vazia."""
    opened = []

    class Never:
        def __init__(self, device=None):
            opened.append(device)
            raise microphone.MicrophoneError("o teste não tem microfone")

    monkeypatch.setattr(microphone, "Microphone", Never)
    monkeypatch.setattr(microphone, "devices", lambda: [microphone.Device(0, "Mesa")])
    return opened


@pytest.fixture
def app(monkeypatch, tmp_path, microphones, opened_app):  # noqa: F811
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "sem-cache"))
    monkeypatch.setattr(digest_ui, "ask_unsaved", lambda *a, **k: DROP)
    old = opened_app
    return Desk(old.window, old.services, old.loop, old.ai, old.log)


def typed(text: str) -> io.TextIOWrapper:
    return io.TextIOWrapper(io.BytesIO(text.encode()), "utf-8")


def good_news(page) -> set[str]:
    """O que a tela diz em verde."""
    return {
        label.text()
        for label in page.findChildren(QLabel)
        if label.text() and label.property("level") == "ok"
    }


# -- envio e log -----------------------------------------------------------------
def test_opening_filling_and_restoring_sends_nothing(app, microphones):
    for tool in TOOLS:
        app.window.open_tool(tool)
        for case in CASES.values():
            if case.tool == tool:
                case.fill(app.window.open_tool(tool, case.params))
                app.settle()
    BackupManager(app.services).restore(BACKUP.read_bytes(), PASSWORD)  # com as telas abertas
    app.settle()
    assert app.ai.requests == [] and microphones == [] and len(TOOLS) == 6


@pytest.mark.parametrize("name", CASES)
def test_what_leaves_is_the_preview_and_needs_a_click(app, name):
    case = CASES[name]
    app.ai.reply = case.reply
    page, panel = app.preview(case)
    assert app.ai.requests == []
    shown, instructions = panel.preview.toPlainText(), panel.instructions.toPlainText()
    app.send(page, panel)
    (request,) = app.ai.requests
    assert "\n\n".join(contents(request, "user")) == shown
    assert "\n\n".join(contents(request, "system")) == instructions
    assert_private(request)
    assert not any(reason in page_text(page) for reason in REASONS.values()), "estava inteira"


@pytest.mark.parametrize("finish", REASONS)
@pytest.mark.parametrize("name", CASES)
def test_interrupted_reply_is_never_a_success(app, name, finish):
    """O conteúdo está no formato certo: só o motivo diz que falta um pedaço."""
    case = CASES[name]
    app.ai.reply, app.ai.finish = case.reply, finish
    page, panel = app.preview(case)
    before = good_news(page)
    app.send(page, panel)
    assert len(app.ai.requests) == 1  # nem pedido de novo sozinho
    assert REASONS[finish] in page_text(page)
    assert good_news(page) <= before


@pytest.mark.parametrize("name", CASES)
def test_cancelling_and_closing_stop_the_request(app, name):
    case = CASES[name]
    app.ai.stuck = True
    page, panel = app.preview(case)
    before = good_news(page)
    panel.send_button.click()
    app.loop.run_until_complete(asyncio.sleep(0.05))
    assert len(app.ai.requests) == 1 and app.services.running_tasks()
    panel.cancel_button.click()
    app.settle()
    assert app.ai.cancelled == 1 and good_news(page) <= before
    page, panel = app.preview(case)
    panel.send_button.click()
    app.loop.run_until_complete(asyncio.sleep(0.05))
    page.shutdown()
    app.settle()
    assert app.ai.cancelled == len(app.ai.requests) == 2


def test_every_step_of_an_interview_has_its_own_preview(app):
    """Começo, resposta e avaliação: três envios, três prévias, três cliques."""
    page, panel = app.preview(CASES["interview_simulator"])
    answer = f"Reduzi o tempo em 30%. {TEXT}"
    scores = [
        {"criterio": name, "nota": 7, "motivo": "Direta.", "trecho": "Reduzi o tempo em 30%"}
        for name, _ in interview.CRITERIA
    ]
    turn = {"feedback": "Bom.", "pergunta": "Cite um projeto.", "notas": scores}
    final = {"resumo": "Bom.", "pontos_fortes": [], "melhorias": [], "notas": scores}
    steps = [
        (CASES["interview_simulator"].reply, lambda: None),
        (turn, lambda: (page.answer.setPlainText(answer), page.send())),
        (final, page.finish),
    ]
    for count, (reply, ask) in enumerate(steps):
        ask()
        app.settle()
        assert len(app.ai.requests) == count and not panel.preview_box.isHidden()
        shown, app.ai.reply = panel.preview.toPlainText(), reply
        app.send(page, panel)
        assert "\n\n".join(contents(app.ai.requests[count], "user")) == shown
        assert_private(app.ai.requests[count])
    assert len(app.ai.requests) == 3 and page.summary is not None


def test_the_single_summary_of_the_minutes_is_another_request(app):
    app.ai.reply = CASES["ata_reuniao"].reply
    page, panel = app.preview(CASES["ata_reuniao"])
    app.send(page, panel)
    page.overview_ai.run_button.click()
    app.settle()
    assert len(app.ai.requests) == 1 and not page.overview_ai.preview_box.isHidden()
    shown, app.ai.reply = page.overview_ai.preview.toPlainText(), {"resumo": "Um recado."}
    app.send(page, page.overview_ai)
    assert "\n\n".join(contents(app.ai.requests[1], "user")) == shown
    assert TOKEN not in shown and CPF not in shown


def test_nothing_of_the_user_goes_to_the_log(app):
    """Resposta certa, resposta sem sentido e falha inesperada com o texto na mensagem."""
    for case in CASES.values():
        for app.ai.reply in (case.reply, f"{TEXT} não é JSON"):
            app.send(*app.preview(case))
        app.ai.failure = RuntimeError(TEXT)
        app.send(*app.preview(case))
        app.ai.failure = None
    assert len(app.ai.requests) == 3 * len(CASES)
    app.window.shutdown()
    logs = app.log.read_bytes() + app.log.with_name("app.log").read_bytes()
    logs += b"".join(path.read_bytes() for path in app.services.paths.logs.rglob("*.log"))
    assert logs.count(b"RuntimeError") >= len(CASES)  # as falhas foram registradas, só pelo tipo
    for secret in (MARK, TOKEN, CPF, ORDER):
        for encoding in ("utf-8", "utf-16-le"):
            assert secret.encode(encoding) not in logs
        assert json.dumps(secret)[1:-1].encode() not in logs


@pytest.mark.parametrize("name", CASES)
def test_the_command_line_also_waits_for_a_yes(monkeypatch, tmp_path, capsys, name):
    case = CASES[name]
    main = importlib.import_module(f"featherbox.tools.{case.tool}.cli").main
    folder = tmp_path / "entrada"
    folder.mkdir()
    file = folder / FILE_NAME
    file.write_text(TEXT, "utf-8")
    if case.tool == "ocr":
        file = file.with_suffix(".png")
        Image.new("RGB", (8, 8)).save(file)
        page = ocr.Page([Item(TEXT, 0.99, 0, 0, 90, 12)])
        monkeypatch.setattr(ocr, "extract", lambda *a, **k: [ocr.Document("a.png", [page])])
    argv = case.argv(str(file))
    if case.tool == "renomear_lote":
        argv += ["--historico", str(tmp_path / "historico.json")]
    ai = FakeAI()
    ai.reply = case.reply
    assert main([*argv, "--ver-envio"], ai) == 0
    monkeypatch.setattr(cli_ai, "someone_is_there", lambda: False)
    assert main(argv, ai) == 1 and "--sim" in capsys.readouterr().err
    monkeypatch.setattr(cli_ai, "someone_is_there", lambda: True)
    for answer in ("\n", "n\n"):
        monkeypatch.setattr(sys, "stdin", typed(answer))
        assert main(argv, ai) == 1
    assert ai.requests == []
    capsys.readouterr()
    monkeypatch.setattr(sys, "stdin", typed("s\n"))
    main(argv, ai)  # o código depende da resposta; aqui interessa o que saiu
    (request,) = ai.requests
    err = capsys.readouterr().err
    assert all(message["content"] in err for message in request)
    assert_private(request)


# -- microfone e arquivos ----------------------------------------------------------
def test_the_microphone_only_opens_after_a_click(app, microphones, monkeypatch, tmp_path):
    """Abrir, preencher, fazer a entrevista e restaurar não ligam nada; o clique liga."""
    case = CASES["interview_simulator"]
    app.ai.reply = case.reply
    page, panel = app.preview(case)
    app.send(page, panel)
    page.answer.setPlainText("Uma resposta escrita.")
    page.on_show()
    BackupManager(app.services).restore(BACKUP.read_bytes(), PASSWORD)
    app.settle()
    assert microphones == [] and not page.voice.busy
    monkeypatch.setattr(voice, "locate_model", lambda *a: tmp_path)
    monkeypatch.setattr(whisper, "locate", lambda *a: (tmp_path, tmp_path))
    monkeypatch.setattr(voice, "load_detector", lambda folder: object())
    page.voice.speak()
    app.settle()
    assert len(microphones) == 1  # o substituto está mesmo no caminho


@pytest.mark.parametrize("tool", ["image_batch", "paleta_site"])
def test_these_tools_never_call_the_ai(app, monkeypatch, tool):
    """Só esta tela recebe uma IA que falha ao ser tocada; o trabalho termina mesmo assim."""
    touched = []

    def refuse(self):
        touched.append(self.tool_id)
        raise AssertionError("a ferramenta procurou a IA")

    page = app.window.open_tool(tool)
    monkeypatch.setattr(ToolContext, "ai", property(refuse))
    if tool == "image_batch":
        picture = _entry(page) / "foto.png"
        Image.new("RGB", (40, 20), "red").save(picture)
        page.add_files([picture])
        page.apply_params({"largura": 20, "formato": "jpg"})
        page.process_all()
    else:

        async def styles(url):
            return colors.analyze(["body{background:#fff} a{color:#123456}"])

        monkeypatch.setattr(fetch, "extract", styles)
        page.apply_params({"url": "exemplo.test"})
        page.extract()
    app.settle()
    if tool == "image_batch":
        assert page.save.artifact.name == "foto_editado.jpg"
    else:
        assert page.colors.rowCount() == 2
    assert touched == [] and app.ai.requests == []


# Outro processo, com o banco cifrado do app, morto no meio: os._exit não executa "finally".
KILLED = """
import os, sys
from pathlib import Path
from conftest import FakeProtector, make_env
from featherbox.core.context import create_services
from featherbox.tools.renomear_lote import apply, journal, moves, plan

data, folder, point = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
services = create_services(data, protector=FakeProtector(), env=make_env())
book = journal.Journal(services.tool_context("renomear_lote").data)
real, count = moves.move, 0

def move(*args):
    global count
    real(*args)
    count += 1
    if count == point:
        os._exit(9)

moves.move = move
items, _ = plan.collect([folder])
names = {folder / a: b for a, b in (("a.txt", "b.txt"), ("b.txt", "c.txt"), ("c.txt", "a.txt"))}
apply.rename(plan.build(items, names), book)
"""


def born(folder: Path) -> dict[str, str]:
    """Nome atual e nome de nascença, pelo conteúdo."""
    return {path.name: path.read_text("utf-8") for path in folder.iterdir()}


@pytest.fixture
def open_renamer(qtbot, make_services, tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))

    def opened():
        services = make_services("app")
        page = RenamePage(services.tool_context("renomear_lote"))
        qtbot.addWidget(page)
        qtbot.waitUntil(lambda: page._worker.waiting == 0, timeout=20_000)
        return services, page

    return opened


@pytest.mark.parametrize("point", [1, 3, 5])
def test_a_rename_killed_halfway_is_undone_after_reopening(open_renamer, qtbot, tmp_path, point):
    folder = tmp_path / "Pasta de ação"
    folder.mkdir()
    before = {name: name for name in ("a.txt", "b.txt", "c.txt")}
    for name in before:
        (folder / name).write_text(name, "utf-8")
    done = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", KILLED, tmp_path / "app", folder, str(point)],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
        capture_output=True,
        timeout=60,
    )
    assert done.returncode == 9, done.stderr.decode("utf-8", "replace")
    assert born(folder) != before
    halfway = born(folder)
    services, page = open_renamer()
    assert born(folder) == halfway  # nada é recuperado sozinho
    assert not page.pending_card.isHidden() and page.pending is not None
    page.pending_undo.click()
    qtbot.waitUntil(lambda: page._worker.waiting == 0, timeout=20_000)
    assert born(folder) == before and page.pending_card.isHidden()
    page.shutdown()
    services.shutdown()
    stored = b"".join(p.read_bytes() for p in (tmp_path / "app").rglob("*") if p.is_file())
    for encoding in ("utf-8", "utf-16-le"):  # os nomes ficam cifrados no banco
        assert "Pasta de ação".encode(encoding) not in stored


def test_a_finished_rename_is_undone_after_reopening(open_renamer, qtbot, tmp_path):
    folder = tmp_path / "fotos"
    folder.mkdir()
    (folder / "a.txt").write_text("a.txt", "utf-8")
    services, page = open_renamer()
    page.add_paths([folder])
    qtbot.waitUntil(lambda: page._worker.waiting == 0, timeout=20_000)
    page.prefix.setText("novo ")
    page.fill_with_rules()
    qtbot.waitUntil(lambda: page._worker.waiting == 0, timeout=20_000)
    page.rename()
    qtbot.waitUntil(lambda: page._worker.waiting == 0, timeout=20_000)
    assert born(folder) == {"novo a.txt": "a.txt"}
    page.shutdown()
    services.shutdown()
    _, page = open_renamer()
    assert born(folder) == {"novo a.txt": "a.txt"}
    page.undo(page.last)
    qtbot.waitUntil(lambda: page._worker.waiting == 0, timeout=20_000)
    assert born(folder) == {"a.txt": "a.txt"}
