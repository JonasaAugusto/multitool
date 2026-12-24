import asyncio
import json
import subprocess
import sys
import time
from dataclasses import replace

import pytest
from PySide6.QtCore import Qt, QUrl
from PySide6.QtWidgets import QMessageBox

from featherbox.ui import dialogs
from featherbox_kit.ai import Usage
from featherbox_kit.outgoing import sending
from featherbox_kit.qt.host import StandaloneContext

from .. import ai_card, digest, digest_ui, page_view, pages, reading_ui, saving, spending, ui
from ..logic import SummaryError
from ..proof import Citation, Point
from ..result_view import ResultView
from ..saving import CANCEL, DROP, SAVE
from .test_blocks import make_document
from .test_digest import FACTS, Scripted, honest
from .test_logic import REPLY, ChatOnly, make_pdf
from .test_ocr import FakeOcr
from .test_pages import SCAN, lines, pdf


@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    for task in asyncio.all_tasks(loop):
        task.cancel()
    loop.run_until_complete(asyncio.sleep(0))
    loop.run_until_complete(loop.shutdown_default_executor())
    loop.close()
    asyncio.set_event_loop(None)


@pytest.fixture(autouse=True)
def asked(monkeypatch):
    """Respostas ao aviso de andamento não salvo, sem abrir janela; guarda o que foi perguntado."""

    class Asked(list):
        answers = ()

        def __call__(self, _parent, ready, total, *, can_cancel):
            self.append((ready, total, can_cancel))
            return self.answers.pop(0) if self.answers else DROP

    state = Asked()
    monkeypatch.setattr(digest_ui, "ask_unsaved", state)
    return state


@pytest.fixture
def until(loop):
    """Roda o laço até a condição valer."""

    def wait(condition, seconds=30):
        async def poll():
            limit = time.monotonic() + seconds
            while not condition():
                assert time.monotonic() < limit, "a condição não chegou"
                await asyncio.sleep(0.01)
            await asyncio.sleep(0)

        loop.run_until_complete(poll())

    return wait


@pytest.fixture
def make_page(loop, qtbot, make_services, fake_deepseek):
    pages = []

    def factory(key: str = "chave-de-teste"):
        services = make_services(deepseek_base_url=fake_deepseek.url, deepseek_api_key=key)
        page = services.registry.page_class("pdf_summary")(services.tool_context("pdf_summary"))
        qtbot.addWidget(page)
        pages.append(page)
        return page

    yield factory
    for page in pages:
        page.shutdown()


@pytest.fixture
def make_standalone(loop, qtbot):
    """A tela fora do app, com a IA falsa do teste."""
    created = []

    def factory(client=None):
        context = StandaloneContext("pdf_summary", ai=client, ai_model="deepseek-flash")
        page = ui.PdfSummaryPage(context)
        qtbot.addWidget(page)
        created.append((page, context))
        return page

    yield factory
    for page, context in created:
        page.shutdown()
        loop.run_until_complete(context.cancel_tasks())
        context.close()


@pytest.fixture
def five(monkeypatch):
    """Documento de cinco páginas, uma por pedido."""
    split = digest.split_blocks
    monkeypatch.setattr(digest, "split_blocks", lambda pages: split(pages, 200))
    return make_document(*FACTS)


def write(folder, data, name="edital.pdf"):
    (folder / name).write_bytes(data)
    return folder / name


def open_file(page, until, path):
    page.set_file(path)
    until(lambda: not page.reading.busy)


def preview(page, until):
    """Clica em Resumir e espera a prévia."""
    page.digest.panel.run_button.click()
    until(lambda: not page.digest.panel.preview_box.isHidden())


def send(page, until):
    page.digest.panel.send_button.click()
    until(lambda: page.digest._sending is None and page.digest.panel.run_button.isEnabled())


def test_reading_and_preview_send_nothing(make_page, until, fake_deepseek, tmp_path):
    page = make_page()
    open_file(page, until, write(tmp_path, make_pdf()))
    assert page.reading.status.text() == "1 página."
    preview(page, until)
    panel = page.digest.panel
    assert "documento de teste" in panel.preview.toPlainText()
    assert "1 pedido" in panel.summary.text()
    assert "Custo máximo estimado: até US$ 0,0" in panel.summary.text()
    page.digest.focus.setText("prazos")  # a prévia ficou velha
    assert panel.preview_box.isHidden() and panel.send_now() is None
    assert fake_deepseek.requests == []


def test_summarizes_and_saves(make_page, until, fake_deepseek, tmp_path, monkeypatch):
    page = make_page()
    open_file(page, until, write(tmp_path, make_pdf()))
    fake_deepseek.reply = REPLY
    preview(page, until)
    shown = page.digest.panel.preview.toPlainText()
    send(page, until)
    text = page.digest.output.toPlainText()
    assert text.startswith("Edital de exemplo\n") and "Sem prova: um só" in text
    assert "Requisitos" not in text
    (request,) = fake_deepseek.requests
    assert request["messages"][1]["content"] == shown
    assert request["model"] == "deepseek-flash" and request["max_tokens"] == spending.MAX_REPLY
    target = tmp_path / "saida" / "resumo.md"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    assert page.digest.save_button.save() == target
    assert "ponto A" in target.read_text("utf-8")


@pytest.mark.parametrize("masked", [True, False])
def test_every_request_is_in_the_preview(make_standalone, until, five, masked):
    secret = "Abc" + "12345!"
    document = make_document(*FACTS, f"Contato ana@exemplo.com.br e senha: {secret} no portal.")
    client = Scripted(honest_or_empty)
    page = make_standalone(client)
    page.digest.set_document(document)
    page.digest.panel.mask_box.setChecked(masked)
    preview(page, until)
    panel = page.digest.panel
    shown, rules = panel.preview.toPlainText(), panel.instructions.toPlainText()
    assert f"{len(document.pages)} pedidos" in panel.summary.text() and not client.calls
    send(page, until)
    assert len(client.calls) == 6
    assert sending(client.calls).text == shown
    assert sending(client.calls).instructions == rules
    assert secret not in shown and ("ana@exemplo.com.br" in shown) == (not masked)


def honest_or_empty(text):
    return REPLY if "portal" in text else honest(text)


def test_cancel_keeps_what_arrived_and_resumes_the_rest(make_standalone, until, five):
    client = Slow(honest, stop_at=3)
    page = make_standalone(client)
    card = page.digest
    card.set_document(five)
    preview(page, until)
    card.panel.send_button.click()
    until(lambda: len(client.calls) == 3)
    assert card.panel.status.text() == "2 de 5 partes prontas…"
    card.panel.cancel_button.click()
    until(lambda: card.result is not None)
    assert "Cancelado" in card.panel.status.text() and "página 3" in card.panel.status.text()
    assert card.output.toPlainText().count("\nPágina ") == 2 and card.save_button.isEnabled()

    client.stop_at = 0
    preview(page, until)
    assert "2 de 5 partes já chegaram" in card.panel.summary.text()
    assert "3 pedidos" in card.panel.summary.text()
    assert FACTS[0] not in card.panel.preview.toPlainText()
    send(page, until)
    assert len(client.calls) == 6 and card.result.complete
    assert card.output.toPlainText().count("\nPágina ") == 5


class Slow(Scripted):
    """Prende o pedido ``stop_at`` até ser cancelado."""

    def __init__(self, answer, stop_at):
        super().__init__(answer)
        self.stop_at = stop_at

    async def chat(self, messages, **options):
        result = await super().chat(messages, **options)
        if len(self.calls) == self.stop_at:
            await asyncio.Event().wait()
        return result


def test_new_file_drops_everything(make_standalone, until, five, tmp_path):
    client = Slow(honest, stop_at=2)
    page = make_standalone(client)
    open_file(page, until, write(tmp_path, pdf(*[lines(fact) for fact in FACTS])))
    preview(page, until)
    page.digest.panel.send_button.click()
    until(lambda: len(client.calls) == 2)
    page.set_file(write(tmp_path, make_pdf(), "outro.pdf"))
    until(lambda: not page.reading.busy)
    assert page.digest.result is None and page.digest.output.toPlainText() == ""
    assert page.digest.document.source == "outro.pdf" and len(client.calls) == 2


def test_blocks_local_link_before_anything(make_page, fake_deepseek):
    page = make_page()
    page.apply_params({"url": "http://localhost/admin", "foco": "prazos", "pergunta": "Qual?"})
    assert page.questions.question.text() == "Qual?"
    assert page.reading.task is None and page.digest.focus.text() == "prazos"
    page.reading.read_button.click()
    assert page.reading.task is None and "bloqueados" in page.reading.status.text()
    assert fake_deepseek.requests == []


def test_without_source_or_key(make_page, until, fake_deepseek, tmp_path):
    page = make_page(key="")
    page.reading.read_button.click()
    assert "Escolha" in page.reading.status.text()
    page.digest.panel.run_button.click()
    assert "Escolha e leia" in page.digest.panel.status.text()
    open_file(page, until, write(tmp_path, make_pdf()))
    page.digest.panel.run_button.click()
    assert "chave" in page.digest.panel.status.text()
    assert fake_deepseek.requests == []


@pytest.mark.parametrize("status,expected", [(401, "inválida"), (200, "JSON")])
def test_ai_errors(make_page, until, fake_deepseek, tmp_path, status, expected):
    page = make_page()
    fake_deepseek.status, fake_deepseek.reply = status, "não é json"
    open_file(page, until, write(tmp_path, make_pdf()))
    preview(page, until)
    send(page, until)
    assert expected in page.digest.panel.status.text()
    assert page.digest.output.toPlainText() == ""
    assert page.ctx.app.trash.count_pending() == 0
    assert len(fake_deepseek.requests) == 1


def test_unreadable_file(make_page, until, tmp_path):
    page = make_page()
    open_file(page, until, write(tmp_path, b"lixo"))
    assert "ler o PDF" in page.reading.status.text() and page.digest.document is None


def test_libraries_are_imported_lazily():
    code = (
        f"import sys, {ui.__name__}; print([m for m in ('pypdf', 'pypdfium2') if m in sys.modules])"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.stdout.strip() == "[]", result.stderr


def test_page_outside_the_app(make_standalone, until, tmp_path):
    source = write(tmp_path, make_pdf())
    page = make_standalone()
    open_file(page, until, source)
    page.digest.panel.run_button.click()
    assert "Nenhuma IA configurada" in page.digest.panel.status.text()

    page = make_standalone(ChatOnly())
    open_file(page, until, source)
    preview(page, until)
    send(page, until)
    assert "Edital de exemplo" in page.digest.output.toPlainText()
    assert page.ctx.ai.calls[0][1] == "deepseek-flash" and page.digest.save_button.isEnabled()


@pytest.fixture
def ocr(monkeypatch):
    """OCR falso, que responde "Texto da folha N"; ``ocr[0]`` é o que está em uso."""
    used = [FakeOcr()]

    def read(*args, **options):
        return pages.read_scans(*args, **options, extract=lambda *a, **k: used[0](*a, **k))

    monkeypatch.setattr(reading_ui, "read_scans", read)
    return used


def test_scans_are_read_here_and_only_on_click(make_standalone, until, tmp_path, ocr):
    page = make_standalone(ChatOnly())
    card = page.reading
    open_file(page, until, write(tmp_path, pdf(lines("Capa"), SCAN, SCAN)))
    assert card.status.text() == "3 páginas, 2 digitalizadas." and not ocr[0].calls
    assert card.ocr_button.text() == "Ler as 2 páginas digitalizadas neste computador"
    assert "ainda sem reconhecimento: 2 a 3" in card.notes.text()
    preview(page, until)
    assert "ainda sem reconhecimento: 2 a 3" in page.digest.panel.summary.text()
    card.ocr_button.click()
    until(lambda: not card.busy)
    assert page.digest.panel.preview_box.isHidden()  # era do texto sem as digitalizadas
    assert ocr[0].calls == [[2, 3]] and card.ocr_button.isHidden() and not card.notes.text()
    preview(page, until)
    assert "Texto da folha 3" in page.digest.panel.preview.toPlainText()
    assert not page.ctx.ai.calls


def test_cancelled_ocr_keeps_the_ready_pages(make_standalone, until, tmp_path, ocr):
    ocr[0] = FakeOcr(cancel_at=2)
    page = make_standalone()
    card = page.reading
    open_file(page, until, write(tmp_path, pdf(*[SCAN] * 12)))
    card.ocr_button.click()
    until(lambda: ocr[0].calls)
    card.cancel_button.click()
    until(lambda: not card.busy)
    done = [p.number for p in card.document.pages if p.origin == "ocr"]
    assert done in ([], list(range(1, 11))) and "guardadas" in card.status.text()
    ocr[0] = FakeOcr()
    card.ocr_button.click()
    until(lambda: not card.busy)
    assert pages.pages_to_ocr(card.document) == ()
    assert sum(map(len, ocr[0].calls)) == 12 - len(done)


def test_new_file_during_ocr_wins(make_standalone, until, tmp_path, ocr):
    page = make_standalone()
    open_file(page, until, write(tmp_path, pdf(*[SCAN] * 3)))
    page.reading.ocr_button.click()
    page.set_file(write(tmp_path, make_pdf(), "outro.pdf"))
    until(lambda: not page.reading.busy and not page.ctx._tasks)
    assert page.reading.document.source == "outro.pdf" and len(page.reading.document.pages) == 1


def test_text_is_shown_and_saved_without_ai(make_page, until, tmp_path, monkeypatch):
    page = make_page(key="")
    card = page.reading
    open_file(page, until, write(tmp_path, pdf(lines("Prazo de dez dias"), SCAN)))
    card.text_button.click()
    text = card.text.toPlainText()
    assert text.startswith("--- Página 1 ---\nPrazo de dez dias")
    assert "--- Página 2 (digitalizada, sem reconhecimento) ---" in text
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: "")
    assert card.save_button.save() is None and page.ctx.app.trash.count_pending() == 0
    target = tmp_path / "texto.txt"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    assert card.save_button.save() == target
    assert "Prazo de dez dias" in target.read_text("utf-8")


def test_long_text_shows_only_the_start(make_standalone, monkeypatch):
    monkeypatch.setattr(reading_ui, "SHOWN_CHARS", 50)
    page = make_standalone()
    page.reading._read(reading_ui.source.Source(make_document("a" * 500)))
    page.reading._show_state()
    page.reading.text_button.click()
    text = page.reading.text.toPlainText()
    assert len(text) < 150 and "só o começo" in text and "a" * 500 in page.reading._text_file()[1]


def test_citation_opens_its_page(make_standalone, until, tmp_path):
    page = make_standalone(Scripted(honest))
    open_file(page, until, write(tmp_path, pdf(*[lines(fact) for fact in FACTS])))
    preview(page, until)
    send(page, until)
    page.digest.output.anchorClicked.emit(QUrl("citacao:0"))
    until(lambda: not page.viewer._drawing)
    assert page.viewer.windowTitle() == "Página 1" and not page.viewer.image.pixmap().isNull()
    assert "amarelo" in page.viewer.status.text() and FACTS[0] in page.viewer.quote.text()
    page.set_file(None)
    assert page.viewer.isHidden()


def links(view):
    """Os links do texto mostrado: (endereço, texto)."""
    found = []
    block = view.document().begin()
    while block.isValid():
        for part in block:
            fragment = part.fragment()
            if fragment.charFormat().isAnchor():
                found.append((fragment.charFormat().anchorHref(), fragment.text()))
        block = block.next()
    return found


GOOD = Citation(14, "pagar em dez dias", True, "", "página 14")
BAD = Citation(3, "não existe aqui", False, "trecho não encontrado", "página 3")


def shown(qtbot, *points, paged=True):
    part = digest.PartDigest(1, 1, 20, "páginas 1 a 20", "Contrato", "Resumo.", points)
    view = ResultView("Resumo", "")
    qtbot.addWidget(view)
    view.show_digest(digest.Digest((part,), (), Usage(), False, paged=paged))
    return view


def test_unproven_is_marked_in_words_and_has_no_page_link(qtbot):
    proven = Point("Paga em dez dias.", (GOOD,), True, (), "prazos_e_datas")
    unproven = Point("Multa de 5%.", (BAD,), False, ("sem trecho que comprove",), "requisitos")
    view = shown(qtbot, proven, unproven)
    text = view.toPlainText()
    assert "• Paga em dez dias.\npágina 14: “pagar em dez dias”" in text
    assert "Sem prova: Multa de 5%.\nNão conferida, página 3: “não existe aqui”" in text
    assert "Aviso: sem trecho que comprove" in text
    assert links(view) == [("citacao:0", "página 14")]
    opened = []
    view.opened.connect(opened.append)
    for address in ("citacao:0", "citacao:9", "citacao:x", "https://exemplo.com"):
        view.anchorClicked.emit(QUrl(address))
    assert opened == [GOOD]


def test_page_without_numbers_has_no_link(qtbot):
    cited = replace(GOOD, place="parte 14")
    view = shown(qtbot, Point("Paga.", (cited,), True, (), "requisitos"), paged=False)
    assert "parte 14: “pagar" in view.toPlainText() and links(view) == []


def test_document_text_is_never_interpreted(qtbot):
    hostile = '<a href="https://mau.test">clique</a> <img src="file:///c:/x.png"> [x](http://y)'
    cited = replace(GOOD, quote=hostile)
    view = shown(qtbot, Point(hostile, (cited,), True, (), "requisitos"))
    assert view.toPlainText().count(hostile) == 2
    assert links(view) == [("citacao:0", "página 14")]


def test_page_from_ocr_says_so(make_standalone, until, tmp_path, ocr):
    page = make_standalone()
    open_file(page, until, write(tmp_path, pdf(SCAN)))
    page.reading.ocr_button.click()
    until(lambda: not page.reading.busy)
    page.show_page(replace(GOOD, page=1, place="página 1"))
    until(lambda: not page.viewer._drawing)
    assert "reconhecido por OCR" in page.viewer.status.text()
    assert not page.viewer.image.pixmap().isNull()


def test_only_the_last_page_asked_is_shown(make_standalone, until, monkeypatch):
    drawn = []

    def render(data, number, quote, *, width):
        drawn.append(number)
        if number == 9:
            raise SummaryError("Não foi possível desenhar a página 9.")
        return data, False

    monkeypatch.setattr(page_view, "render_page", render)
    page = make_standalone()
    for number in (1, 2, 3, 9):
        page.viewer.show_citation(b"", replace(GOOD, page=number), False)
    until(lambda: not page.viewer._drawing)
    assert drawn == [1, 9] and "página 9" in page.viewer.status.text()


def test_failed_part_is_asked_again_alone(make_standalone, until, five):
    broken = [True]

    def answer(text):
        return "ruim" if broken[0] and "cláusula 3 " in text else honest(text)

    page = make_standalone(Scripted(answer))
    card, client = page.digest, page.ctx.ai
    card.set_document(five)
    assert card.retry_button.isHidden() and card.join_button.isHidden()
    preview(page, until)
    send(page, until)
    assert len(client.calls) == 5 and "Ficaram de fora: página 3" in card.panel.status.text()
    assert card.retry_button.text() == "Tentar de novo a página 3"
    broken[0] = False
    card.focus.setText("outro foco")  # não muda o que falta no resumo mostrado
    card.retry_button.click()
    until(lambda: not card.panel.preview_box.isHidden())
    assert "1 pedido" in card.panel.summary.text() and len(client.calls) == 5
    shown = card.panel.preview.toPlainText()
    send(page, until)
    assert client.calls[5][1]["content"] == shown and "outro foco" not in shown
    assert card.result.complete and card.retry_button.isHidden()


def test_joining_has_its_own_preview(make_standalone, until, five):
    joined = json.dumps(
        {
            "titulo": "Contrato",
            "resumo": "Tudo junto.",
            "pontos": [{"tipo": "prazos_e_datas", "texto": "Prazo de 11 dias.", "citacoes": [1]}],
        }
    )

    def answer(text):
        return joined if "Junte as partes" in text else honest(text)

    page = make_standalone(Scripted(answer))
    card, client = page.digest, page.ctx.ai
    card.set_document(five)
    preview(page, until)
    send(page, until)
    card.join_button.click()
    until(lambda: not card.panel.preview_box.isHidden())
    assert len(client.calls) == 5 and "1 pedido" in card.panel.summary.text()
    card.panel.back_button.click()
    assert card.panel.send_now() is None and card.merged is None
    card.join_button.click()
    until(lambda: not card.panel.preview_box.isHidden())
    shown = card.panel.preview.toPlainText()
    card.panel.send_button.click()
    until(lambda: card.merged is not None)
    assert len(client.calls) == 6 and client.calls[5][1]["content"] == shown
    assert card.join_button.isEnabled()
    text = card.output.toPlainText()
    assert "Resumo único\n" in text and "Tudo junto." in text
    assert text.count("\nPágina ") == 5
    assert "Resumo único" in card._text


def test_complete_summary_warns_before_paying_again(make_standalone, until, five):
    page = make_standalone(Scripted(honest))
    page.digest.set_document(five)
    preview(page, until)
    send(page, until)
    preview(page, until)
    assert "cobra tudo outra vez" in page.digest.panel.summary.text()
    assert "5 pedidos" in page.digest.panel.summary.text()


def ask(page, until, question, scope=0):
    card = page.questions
    card.question.setText(question)
    card.scope.setCurrentIndex(scope)
    card.panel.run_button.click()
    until(lambda: not card._preparing)
    return card


def answered(text):
    page = 2 if "cláusula 2 " in text else 1
    quote = FACTS[page - 1]
    good = {"texto": "São 12 dias.", "citacoes": [{"pagina": page, "trecho": quote}]}
    bad = {"texto": "Há multa.", "citacoes": []}
    return json.dumps({"encontrado": True, "afirmacoes": [good, bad]})


@pytest.mark.parametrize("masked", [True, False])
def test_question_shows_the_pages_and_the_exact_text(make_standalone, until, masked):
    page = make_standalone(Scripted(answered))
    page.questions.set_document(make_document(*FACTS, "Contato: ana@exemplo.com.br, sem prazo."))
    page.questions.panel.mask_box.setChecked(masked)
    card = ask(page, until, "Qual o contato e a cláusula 2?", scope=1)
    client = page.ctx.ai
    summary, shown = card.panel.summary.text(), card.panel.preview.toPlainText()
    assert "Vai para a IA: páginas 1 a 6." in summary and "Custo máximo estimado" in summary
    assert ("ana@exemplo.com.br" in shown) == (not masked) and not client.calls
    card.panel.send_button.click()
    until(lambda: card.answer is not None)
    assert client.calls[0][1]["content"] == shown
    text = card.output.toPlainText()
    assert "• São 12 dias.\npágina 2: “" in text and "Sem prova: Há multa." in text
    assert links(card.output) == [("citacao:0", "página 2")] and card.save_button.isEnabled()


def test_question_picks_pages_and_enter_does_not_send(make_standalone, until, qtbot):
    page = make_standalone(Scripted(answered))
    filler = [f"Assunto diverso número {n} do anexo." for n in range(30)]
    page.questions.set_document(make_document(*filler, "A rescisão exige aviso prévio."))
    card = ask(page, until, "Como é a rescisão?")
    assert "Vai para a IA: páginas 30 a 31." in card.panel.summary.text()
    card.question.setText("Outra coisa")
    assert card.panel.preview_box.isHidden()  # mudou a pergunta
    qtbot.keyClick(card.question, Qt.Key.Key_Return)
    assert card.panel.preview_box.isHidden() and not page.ctx.ai.calls
    ask(page, until, "Zebra?")
    assert "Nenhuma página" in card.panel.status.text()
    card.pages.setText("2, 40")
    ask(page, until, "Zebra?", scope=2)
    assert "não tem a página 40" in card.panel.status.text() and not card.pages.isHidden()
    card.pages.setText("2-3")
    ask(page, until, "Zebra?", scope=2)
    assert "páginas 2 a 3." in card.panel.summary.text() and not page.ctx.ai.calls


def test_changing_the_input_while_preparing_drops_the_preview(make_standalone, until, five):
    page = make_standalone(Scripted(honest))
    card = page.digest
    card.set_document(five)
    card.panel.run_button.click()
    assert "Preparando" in card.panel.status.text()
    card.focus.setText("multas")
    assert card.panel.status.text() == ""
    until(lambda: not page.ctx._tasks)
    assert card.panel.preview_box.isHidden() and card.panel.send_now() is None


@pytest.fixture
def partial(make_standalone, until, tmp_path, monkeypatch):
    """Um PDF de cinco páginas com a terceira sem resposta."""
    split = digest.split_blocks
    monkeypatch.setattr(digest, "split_blocks", lambda pages: split(pages, 200))
    broken = [True]

    def answer(text):
        return "ruim" if broken[0] and "cláusula 3 " in text else honest(text)

    page = make_standalone(Scripted(answer))
    open_file(page, until, write(tmp_path, pdf(*[lines(fact) for fact in FACTS])))
    page.digest.focus.setText("prazos")
    preview(page, until)
    send(page, until)
    broken[0] = False
    return page


def save_to(monkeypatch, *targets):
    chosen = [str(target) if target else "" for target in targets]
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: chosen.pop(0))


def test_partial_says_so_on_screen_copy_and_file(partial, tmp_path, monkeypatch):
    card = partial.digest
    copied = []

    class Clipboard:
        setText = staticmethod(copied.append)  # noqa: N815

    monkeypatch.setattr(
        ai_card, "QGuiApplication", type("Gui", (), {"clipboard": staticmethod(Clipboard)})
    )
    card.copy_button.click()
    save_to(monkeypatch, tmp_path / "r.md")
    assert card.save_button.artifact.name.startswith("resumo-parcial-")
    card.save_button.save()
    for text in (card.output.toPlainText(), *copied, (tmp_path / "r.md").read_text("utf-8")):
        assert "Resumo incompleto. Ficaram de fora: página 3" in text


def test_changing_the_file_asks_about_paid_parts(partial, until, tmp_path, monkeypatch, asked):
    other = write(tmp_path, make_pdf(), "outro.pdf")
    card = partial.digest
    asked.answers = [CANCEL, SAVE, CANCEL, CANCEL]
    save_to(monkeypatch, None)  # desiste ao escolher onde salvar
    partial.set_file(other)
    partial.set_file(other)
    partial.apply_params({"url": "https://site.test"})
    qt_url = partial.reading.url
    qt_url.setText("h")
    qt_url.textEdited.emit("h")
    assert asked == [(4, 5, True)] * 4 and qt_url.text() == ""
    assert partial.reading.path.name == "edital.pdf" and card.result is not None
    assert not list(tmp_path.glob("*.json"))
    asked.answers = [SAVE]
    save_to(monkeypatch, tmp_path / "a.json")
    partial.set_file(other)
    until(lambda: not partial.reading.busy)
    assert partial.reading.document.source == "outro.pdf" and card.result is None
    assert len(json.loads((tmp_path / "a.json").read_text("utf-8"))["replies"]) == 4


def test_answers_that_arrive_during_the_sending_count(make_standalone, until, five, asked):
    page = make_standalone(Slow(honest, stop_at=3))
    page.digest.set_document(five)
    preview(page, until)
    page.digest.panel.send_button.click()
    until(lambda: len(page.ctx.ai.calls) == 3)
    page.shutdown()
    assert asked == [(2, 5, False)]
    page.shutdown()
    assert len(asked) == 1


def test_closing_asks_again_until_saved_or_dropped(partial, tmp_path, monkeypatch, asked):
    asked.answers = [SAVE, SAVE]
    save_to(monkeypatch, None, tmp_path / "a.json")
    partial.shutdown()
    assert asked == [(4, 5, False)] * 2 and (tmp_path / "a.json").exists()


def test_saved_or_empty_does_not_ask(partial, until, tmp_path, monkeypatch, asked):
    card = partial.digest
    save_to(monkeypatch, tmp_path / "a.json", tmp_path / "r.md")
    card.keep_button.click()
    assert "Andamento salvo" in card.panel.status.text() and card.may_forget()
    card.retry_button.click()
    until(lambda: not card.panel.preview_box.isHidden())
    send(partial, until)
    assert card.result.complete and card._unsaved()  # chegou mais uma depois de salvar
    card.save_button.save()  # completo e salvo: nada a perder
    partial.set_file(None)
    partial.shutdown()
    assert asked == []


def test_saved_progress_opens_and_asks_only_for_the_rest(
    partial, make_standalone, until, tmp_path, monkeypatch, asked
):
    save_to(monkeypatch, tmp_path / "a.json")
    partial.digest.keep()
    page = make_standalone(Scripted(honest))
    card, client = page.digest, page.ctx.ai
    card.open_button.click()
    assert "Escolha e leia" in card.panel.status.text()
    open_file(page, until, tmp_path / "edital.pdf")
    monkeypatch.setattr(dialogs, "ask_open_paths", lambda *a, **k: [tmp_path / "a.json"])
    card.open_button.click()
    until(lambda: card.result is not None)
    assert "4 de 5 partes" in card.panel.status.text() and not client.calls
    assert "Ficaram de fora: página 3" in card.output.toPlainText()
    assert card.focus.text() == "prazos" and card.may_forget() and not asked
    card.retry_button.click()
    until(lambda: not card.panel.preview_box.isHidden())
    shown = card.panel.preview.toPlainText()
    assert "1 pedido" in card.panel.summary.text() and not client.calls
    send(page, until)
    assert [call[1]["content"] for call in client.calls] == [shown] and card.result.complete


def test_progress_of_something_else_is_refused(
    partial, make_standalone, until, tmp_path, monkeypatch
):
    save_to(monkeypatch, tmp_path / "a.json")
    partial.digest.keep()
    (tmp_path / "ruim.json").write_text("[]", "utf-8")
    page = make_standalone(Scripted(honest))
    card = page.digest
    open_file(page, until, tmp_path / "edital.pdf")

    def refused(name):
        card.open_progress(tmp_path / name)
        until(lambda: card.panel.status.property("level") == "error")
        assert card.result is None
        return card.panel.status.text()

    assert "não pôde ser lido" in refused("ruim.json")
    assert "não pôde ser lido" in refused("nada.json")
    open_file(page, until, write(tmp_path, make_pdf(), "outro.pdf"))
    assert "outro documento" in refused("a.json")
    card.panel.mask_box.setChecked(False)
    assert "com a máscara" in refused("a.json")


def test_the_warning_window(qtbot, monkeypatch):
    """As respostas do aviso de verdade, inclusive fechar pela tecla Esc."""
    for can_cancel, label, expected in (
        (True, "Salvar andamento", SAVE),
        (True, "Descartar", DROP),
        (True, "Cancelar", CANCEL),
        (False, "Descartar", DROP),
    ):

        def press(box, label=label):
            assert "4 partes de 5" in box.text() and "sem máscara" in box.text()
            next(b for b in box.buttons() if b.text() == label).click()

        monkeypatch.setattr(QMessageBox, "exec", press)
        assert saving.ask_unsaved(None, 4, 5, can_cancel=can_cancel) == expected
    monkeypatch.setattr(QMessageBox, "exec", lambda box: box.escapeButton().click())
    assert saving.ask_unsaved(None, 4, 5, can_cancel=True) == CANCEL
